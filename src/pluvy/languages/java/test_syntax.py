"""Java JUnit test declarations, assertion sites and print calls."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, Self

from tree_sitter import Node

from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.testing.contracts import TestAssertion, TestDeclaration

type _AssertionApi = Literal["jupiter", "junit4"]

_TEST_ANNOTATION = "Test"
_ASSERTION_PREFIX = "assert"
_EQUALITY_ASSERTIONS = frozenset({"assertEquals", "assertSame"})
_ASSERTION_APIS: Mapping[str, _AssertionApi] = {
    "org.junit.jupiter.api.Assertions": "jupiter",
    "org.junit.Assert": "junit4",
    "junit.framework.TestCase": "junit4",
}
_ANONYMOUS_SUPERCLASS = "<anonymous>"
_PRINT_RECEIVERS = frozenset({"System.err", "System.out"})
_PRINT_PREFIX = "print"
_ANNOTATIONS = frozenset({"annotation", "marker_annotation"})
_COMMENTS = frozenset({"block_comment", "line_comment"})
_CONTROL_STATEMENTS = frozenset(
    {
        "if_statement",
        "for_statement",
        "enhanced_for_statement",
        "while_statement",
        "do_statement",
        "try_statement",
        "try_with_resources_statement",
        "switch_expression",
        "synchronized_statement",
        "throw_statement",
    }
)


def _unwrapped(node: Node) -> Node:
    """Strip only transparent parentheses that wrap a single expression."""
    current = node
    while current.type == "parenthesized_expression":
        children = tuple(child for child in current.named_children if not child.is_extra)
        if len(children) != 1:
            break
        current = children[0]
    return current


def _arguments(call: Node) -> tuple[Node, ...]:
    arguments = field(call, "arguments")
    if arguments is None:
        return ()
    return tuple(child for child in arguments.named_children if child.type not in _COMMENTS)


def _call_name(call: Node) -> str:
    name = field(call, "name")
    return node_text(name) if name is not None else ""


def _annotation_name(annotation: Node) -> Node | None:
    name = field(annotation, "name")
    if name is not None and name.type == "scoped_identifier":
        return field(name, "name")
    return name


def _has_test_annotation(method: Node) -> bool:
    modifiers = next((child for child in method.named_children if child.type == "modifiers"), None)
    if modifiers is None:
        return False
    return any(
        node.type in _ANNOTATIONS
        and (name := _annotation_name(node)) is not None
        and node_text(name) == _TEST_ANNOTATION
        for node in modifiers.named_children
    )


def _consistent_api(fqns: tuple[str, ...]) -> _AssertionApi | None:
    apis = {_ASSERTION_APIS.get(fqn) for fqn in fqns}
    return apis.pop() if len(apis) == 1 else None


def _root(declaration: Node) -> Node:
    current = declaration
    while (parent := current.parent) is not None:
        current = parent
    return current


def _superclass_fqn(enclosing: Node, type_imports: Mapping[str, str]) -> str | None:
    superclass = field(enclosing, "superclass")
    if superclass is None:
        return None
    children = superclass.named_children
    if len(children) != 1:
        return node_text(superclass)
    parent = children[0]
    text = node_text(parent)
    if parent.type == "type_identifier":
        return type_imports.get(text, text)
    return text


def _class_chain(call: Node) -> tuple[Node | None, ...]:
    """List enclosing class declarations from nearest to outermost.

    A ``None`` entry marks an anonymous class body whose superclass is unknown.
    """
    frames: list[Node | None] = []
    current = call.parent
    while current is not None:
        if current.type == "class_declaration":
            frames.append(current)
        elif current.type == "class_body" and current.parent is not None:
            if current.parent.type == "object_creation_expression":
                frames.append(None)
        current = current.parent
    return tuple(frames)


def _record_import(
    declaration: Node,
    type_imports: dict[str, str],
    static_members: dict[str, list[str]],
    wildcard_imports: list[str],
) -> None:
    path = next(
        (child for child in declaration.named_children if child.type == "scoped_identifier"),
        None,
    )
    if path is None:
        return
    text = node_text(path)
    static = any(child.type == "static" for child in declaration.children)
    wildcard = any(child.type == "asterisk" for child in declaration.named_children)
    if wildcard:
        if static:
            wildcard_imports.append(text)
        return
    if not static:
        type_imports[text.rsplit(".", 1)[-1]] = text
        return
    owner, _, member = text.rpartition(".")
    if owner:
        static_members.setdefault(member, []).append(owner)


@dataclass(frozen=True)
class _AssertionSources:
    type_imports: Mapping[str, str]
    static_members: Mapping[str, tuple[str, ...]]
    wildcard_imports: tuple[str, ...]

    @classmethod
    def from_declaration(cls, declaration: Node) -> Self:
        root = _root(declaration)
        type_imports: dict[str, str] = {}
        static_members: dict[str, list[str]] = {}
        wildcard_imports: list[str] = []
        for node in root.named_children:
            if node.type == "import_declaration":
                _record_import(node, type_imports, static_members, wildcard_imports)
        return cls(
            type_imports=type_imports,
            static_members={name: tuple(owners) for name, owners in static_members.items()},
            wildcard_imports=tuple(wildcard_imports),
        )

    def source_for(self, call: Node, name: str) -> _AssertionApi | None:
        receiver = field(call, "object")
        if receiver is not None:
            return self._receiver_source(receiver, call)
        return self._bare_source(call, name)

    def _receiver_source(self, receiver: Node, call: Node) -> _AssertionApi | None:
        if receiver.type == "identifier":
            fqn = self.type_imports.get(node_text(receiver))
            return _ASSERTION_APIS.get(fqn) if fqn is not None else None
        if receiver.type == "field_access":
            return _ASSERTION_APIS.get(node_text(receiver))
        if receiver.type == "this":
            frame = next(iter(_class_chain(call)), None)
            if frame is None:
                return None
            superclass = _superclass_fqn(frame, self.type_imports)
            return _ASSERTION_APIS.get(superclass) if superclass is not None else None
        return None

    def _inherited_superclasses(self, call: Node) -> tuple[str, ...]:
        superclasses: list[str] = []
        for frame in _class_chain(call):
            if frame is None:
                superclasses.append(_ANONYMOUS_SUPERCLASS)
                continue
            superclass = _superclass_fqn(frame, self.type_imports)
            if superclass is not None:
                superclasses.append(superclass)
        return tuple(superclasses)

    def _bare_source(self, call: Node, name: str) -> _AssertionApi | None:
        inherited = self._inherited_superclasses(call)
        if inherited:
            return _consistent_api((*self.static_members.get(name, ()), *inherited))
        candidates = self.static_members.get(name, ())
        if candidates:
            return _consistent_api(candidates)
        return _consistent_api(self.wildcard_imports)


def _mirrored(left: Node, right: Node) -> bool:
    left = _unwrapped(left)
    right = _unwrapped(right)
    return (
        left.type != "method_invocation"
        and left.type != "object_creation_expression"
        and right.type != "method_invocation"
        and right.type != "object_creation_expression"
        and node_text(left) == node_text(right)
    )


def _pair_mirrored(call: Node, sources: _AssertionSources, name: str) -> bool:
    arguments = _arguments(call)
    if len(arguments) == 2:
        return _mirrored(arguments[0], arguments[1])
    if len(arguments) != 3:
        return False
    source = sources.source_for(call, name)
    if source == "jupiter":
        return _unwrapped(arguments[2]).type == "string_literal" and _mirrored(
            arguments[0], arguments[1]
        )
    if source == "junit4":
        return _unwrapped(arguments[0]).type == "string_literal" and _mirrored(
            arguments[1], arguments[2]
        )
    return False


def _assert_statement_mirrored(statement: Node) -> bool:
    expressions = tuple(child for child in statement.named_children if child.type not in _COMMENTS)
    if not expressions:
        return False
    expression = _unwrapped(expressions[0])
    if expression.type == "true":
        return True
    if expression.type != "binary_expression":
        return False
    operator = expression.child_by_field_name("operator")
    left = expression.child_by_field_name("left")
    right = expression.child_by_field_name("right")
    return (
        operator is not None
        and operator.type == "=="
        and left is not None
        and right is not None
        and _mirrored(left, right)
    )


def _call_mirrored(call: Node, sources: _AssertionSources) -> bool:
    name = _call_name(call)
    arguments = _arguments(call)
    if name == "assertTrue" and len(arguments) == 1 and _unwrapped(arguments[0]).type == "true":
        return True
    return name in _EQUALITY_ASSERTIONS and _pair_mirrored(call, sources, name)


def _is_assertion(call: Node) -> bool:
    return _call_name(call).startswith(_ASSERTION_PREFIX)


def _is_print(call: Node) -> bool:
    name = _call_name(call)
    receiver = field(call, "object")
    return (
        name.startswith(_PRINT_PREFIX)
        and receiver is not None
        and receiver.type == "field_access"
        and node_text(receiver) in _PRINT_RECEIVERS
    )


class JavaTestSyntax:
    """Interpret JUnit 5 annotations, assertion calls and console output."""

    def declarations(self, root: Node) -> tuple[TestDeclaration, ...]:
        return tuple(
            TestDeclaration(node, node_text(name))
            for node in walk(root)
            if node.type == "method_declaration"
            for name in (field(node, "name"),)
            if name is not None and _has_test_annotation(node)
        )

    def assertions(self, declaration: Node) -> tuple[TestAssertion, ...]:
        body = field(declaration, "body")
        if body is None:
            return ()
        sources = _AssertionSources.from_declaration(declaration)
        assertions: list[TestAssertion] = []
        for node in walk(body):
            if node.type == "assert_statement":
                assertions.append(
                    TestAssertion(node, "assertion", mirrored=_assert_statement_mirrored(node))
                )
            elif node.type == "method_invocation" and _is_assertion(node):
                assertions.append(
                    TestAssertion(node, "assertion", mirrored=_call_mirrored(node, sources))
                )
        return tuple(assertions)

    def unrecognized_calls(self, declaration: Node) -> tuple[Node, ...]:
        body = field(declaration, "body")
        if body is None:
            return ()
        return tuple(
            node
            for node in walk(body)
            if node.type == "object_creation_expression"
            or (
                node.type == "method_invocation" and not _is_assertion(node) and not _is_print(node)
            )
        )

    def control_statements(self, declaration: Node) -> tuple[Node, ...]:
        body = field(declaration, "body")
        if body is None:
            return ()
        return tuple(node for node in walk(body) if node.type in _CONTROL_STATEMENTS)
