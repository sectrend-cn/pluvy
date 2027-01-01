"""Interpret Java assertion calls and console output from language-core syntax."""

from tree_sitter import Node

from pluvy.languages.java.syntax import _qualified_name
from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.testing.contracts import TestAssertion, TestDeclaration

_ASSERTION_PREFIX = "assert"
_EQUALITY_ASSERTIONS = frozenset({"assertEquals", "assertSame"})
_IDENTITY_ASSERTIONS = frozenset({"assertSame"})
_PRINT_RECEIVER_FIELDS = frozenset({"err", "out"})
_PRINT_RECEIVER_TYPES = frozenset({"System", "java.lang.System"})
_PRINT_PREFIX = "print"
_COMMENTS = frozenset({"block_comment", "line_comment"})
_NON_MIRRORABLE_TYPES = frozenset({"method_invocation", "object_creation_expression"})
_PRIMITIVE_TYPES = frozenset({"boolean_type", "char_type", "floating_point_type", "integral_type"})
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


def _mirrored(left: Node, right: Node) -> bool:
    left = _unwrapped(left)
    right = _unwrapped(right)
    return (
        left.type not in _NON_MIRRORABLE_TYPES
        and right.type not in _NON_MIRRORABLE_TYPES
        and node_text(left) == node_text(right)
    )


def _array_dimensions(array: Node) -> int:
    total = 0
    for child in array.named_children:
        if child.type == "dimensions_expr":
            total += 1
        elif child.type == "dimensions":
            total += sum(1 for token in child.children if token.type == "[")
    return total


def _fresh_primitive_array(node: Node) -> bool:
    array = _unwrapped(node)
    if array.type != "array_creation_expression":
        return False
    array_type = field(array, "type")
    return (
        array_type is not None
        and array_type.type in _PRIMITIVE_TYPES
        and _array_dimensions(array) == 1
    )


def _identity_mirrored(left: Node, right: Node) -> bool:
    return (
        _unwrapped(left).type != "array_creation_expression"
        and _unwrapped(right).type != "array_creation_expression"
        and _mirrored(left, right)
    )


def _equality_mirrored(left: Node, right: Node) -> bool:
    return (
        not _fresh_primitive_array(left)
        and not _fresh_primitive_array(right)
        and _mirrored(left, right)
    )


def _pair_mirrored(call: Node, identity: bool) -> bool:
    arguments = _arguments(call)
    if len(arguments) != 2:
        return False
    if identity:
        return _identity_mirrored(arguments[0], arguments[1])
    return _equality_mirrored(arguments[0], arguments[1])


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
        and _identity_mirrored(left, right)
    )


def _call_mirrored(call: Node) -> bool:
    name = _call_name(call)
    arguments = _arguments(call)
    if name == "assertTrue" and len(arguments) == 1 and _unwrapped(arguments[0]).type == "true":
        return True
    return name in _EQUALITY_ASSERTIONS and _pair_mirrored(call, name in _IDENTITY_ASSERTIONS)


def _is_assertion(call: Node) -> bool:
    return _call_name(call).startswith(_ASSERTION_PREFIX)


def _named_members(node: Node) -> tuple[Node, ...]:
    return tuple(
        child for child in node.named_children if not child.is_extra and child.type not in _COMMENTS
    )


def _is_qualified_name(node: Node) -> bool:
    if node.type == "identifier":
        return True
    if node.type != "field_access":
        return False
    target = field(node, "object")
    member = field(node, "field")
    if target is None or member is None or member.type != "identifier":
        return False
    if _named_members(node) != (target, member):
        return False
    return _is_qualified_name(target)


def _is_console_receiver(receiver: Node) -> bool:
    receiver = _unwrapped(receiver)
    if receiver.type != "field_access" or not _is_qualified_name(receiver):
        return False
    target = field(receiver, "object")
    member = field(receiver, "field")
    return (
        target is not None
        and member is not None
        and node_text(member) in _PRINT_RECEIVER_FIELDS
        and _qualified_name(target) in _PRINT_RECEIVER_TYPES
    )


def _is_print(call: Node) -> bool:
    name = _call_name(call)
    receiver = field(call, "object")
    return (
        name.startswith(_PRINT_PREFIX) and receiver is not None and _is_console_receiver(receiver)
    )


class JavaTestSyntax:
    """Interpret core Java assertions and console output; external syntax owns JUnit identity."""

    def declarations(self, root: Node) -> tuple[TestDeclaration, ...]:
        _ = root
        return ()

    def assertions(self, declaration: Node) -> tuple[TestAssertion, ...]:
        body = field(declaration, "body")
        if body is None:
            return ()
        assertions: list[TestAssertion] = []
        for node in walk(body):
            if node.type == "assert_statement":
                assertions.append(
                    TestAssertion(node, "assertion", mirrored=_assert_statement_mirrored(node))
                )
            elif node.type == "method_invocation" and _is_assertion(node):
                assertions.append(TestAssertion(node, "assertion", mirrored=_call_mirrored(node)))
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
