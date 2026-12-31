"""JavaScript, TypeScript and TSX test declarations and assertion sites."""

from tree_sitter import Node

from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.testing.contracts import TestAssertion, TestDeclaration

_ASSERT_ROOTS = frozenset({"assert", "_assert"})
_EQUALITY_ASSERT_MEMBERS = frozenset({"equal", "strictEqual", "deepEqual", "deepStrictEqual"})
_IDENTITY_ASSERT_MEMBERS = frozenset({"equal", "strictEqual"})
_FRESH_COLLECTION_LITERALS = frozenset({"array", "object"})
_PRINT_ROOT = "console"
_CALLBACKS = frozenset({"arrow_function", "function", "function_expression"})
_ASSERTION_PREFIXES = ("assert", "_assert")
_CONTROL_STATEMENTS = frozenset(
    {
        "if_statement",
        "for_statement",
        "for_in_statement",
        "while_statement",
        "do_statement",
        "try_statement",
        "switch_statement",
        "with_statement",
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
    return tuple(child for child in arguments.named_children if child.type != "comment")


def _callee(call: Node) -> Node | None:
    return field(call, "function")


def _root_name(node: Node) -> str:
    current = node
    while current.type == "member_expression":
        owner = field(current, "object")
        if owner is None:
            return ""
        current = owner
    if current.type == "call_expression":
        callee = _callee(current)
        return node_text(callee) if callee is not None and callee.type == "identifier" else ""
    return node_text(current) if current.type == "identifier" else ""


def _mirrored(left: Node, right: Node) -> bool:
    left = _unwrapped(left)
    right = _unwrapped(right)
    return (
        left.type != "call_expression"
        and left.type != "new_expression"
        and right.type != "call_expression"
        and right.type != "new_expression"
        and node_text(left) == node_text(right)
    )


def _fresh_collection(node: Node) -> bool:
    return _unwrapped(node).type in _FRESH_COLLECTION_LITERALS


def _pair_mirrored(call: Node, identity: bool) -> bool:
    arguments = _arguments(call)
    if len(arguments) == 2:
        pair = arguments
    elif len(arguments) == 3 and _unwrapped(arguments[2]).type == "string":
        pair = arguments[:2]
    else:
        return False
    if identity and (_fresh_collection(pair[0]) or _fresh_collection(pair[1])):
        return False
    return _mirrored(pair[0], pair[1])


def _chain_has_not(function: Node) -> bool:
    current = field(function, "object")
    while current is not None and current.type == "member_expression":
        property_name = field(current, "property")
        if property_name is not None and node_text(property_name) == "not":
            return True
        current = field(current, "object")
    return False


def _negated(function: Node, name: str) -> bool:
    lowered = name.lower()
    return _chain_has_not(function) or "not" in lowered or lowered.endswith("false")


def _assertion_mirrored(call: Node, function: Node, name: str) -> bool:
    if _negated(function, name):
        return False
    arguments = _arguments(call)
    if len(arguments) == 1:
        return _unwrapped(arguments[0]).type == "true"
    return (
        function.type == "member_expression"
        and name in _EQUALITY_ASSERT_MEMBERS
        and _pair_mirrored(call, name in _IDENTITY_ASSERT_MEMBERS)
    )


def _assertion(function: Node) -> bool:
    if function.type == "identifier":
        return node_text(function).startswith(_ASSERTION_PREFIXES)
    return _root_name(function) in _ASSERT_ROOTS


def _classification(call: Node) -> TestAssertion | None:
    function = _callee(call)
    if function is None:
        return None
    if function.type == "identifier":
        return _identifier(call, function)
    if function.type != "member_expression":
        return None
    return _member(call, function)


def _identifier(call: Node, function: Node) -> TestAssertion | None:
    if not _assertion(function):
        return None
    return TestAssertion(
        call,
        "assertion",
        mirrored=_assertion_mirrored(call, function, node_text(function)),
    )


def _member(call: Node, function: Node) -> TestAssertion | None:
    property_name = field(function, "property")
    matcher = node_text(property_name) if property_name is not None else ""
    return _assert_member(call, function, matcher)


def _assert_member(call: Node, function: Node, name: str) -> TestAssertion | None:
    if not _assertion(function):
        return None
    return TestAssertion(
        call,
        "assertion",
        mirrored=_assertion_mirrored(call, function, name),
    )


def _is_print(call: Node) -> bool:
    function = _callee(call)
    return function is not None and _root_name(function) == _PRINT_ROOT


def _callback(call: Node) -> Node | None:
    for argument in reversed(_arguments(call)):
        callback = _unwrapped(argument)
        if callback.type in _CALLBACKS:
            return callback
    return None


class JavaScriptTestSyntax:
    """Interpret core Node assertions and calls in the JS grammar family."""

    def declarations(self, root: Node) -> tuple[TestDeclaration, ...]:
        _ = root
        return ()

    def assertions(self, declaration: Node) -> tuple[TestAssertion, ...]:
        callback = _callback(declaration)
        body = field(callback, "body") if callback is not None else None
        if body is None:
            return ()
        return tuple(
            assertion
            for node in walk(body)
            if node.type == "call_expression"
            for assertion in (_classification(node),)
            if assertion is not None
        )

    def unrecognized_calls(self, declaration: Node) -> tuple[Node, ...]:
        callback = _callback(declaration)
        body = field(callback, "body") if callback is not None else None
        if body is None:
            return ()
        return tuple(
            node
            for node in walk(body)
            if node.type == "new_expression"
            or (
                node.type == "call_expression"
                and _classification(node) is None
                and not _is_print(node)
            )
        )

    def control_statements(self, declaration: Node) -> tuple[Node, ...]:
        callback = _callback(declaration)
        body = field(callback, "body") if callback is not None else None
        if body is None:
            return ()
        return tuple(node for node in walk(body) if node.type in _CONTROL_STATEMENTS)
