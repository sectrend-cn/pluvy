"""Rust test declarations, assertion macros and print families."""

from tree_sitter import Node

from pluvy.languages.rust.attributes import _attribute_paths
from pluvy.languages.rust.captures import _angle_depth, _token_groups, _top_level_operators
from pluvy.languages.rust.imports import COMMENTS, _path_text
from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.testing.contracts import TestAssertion, TestDeclaration

_EQUALITY = frozenset({"assert_eq", "assert_ne", "debug_assert_eq", "debug_assert_ne"})
_TAUTOLOGY_EQUALITY = frozenset({"assert_eq", "debug_assert_eq"})
_TRUTH = frozenset({"assert", "debug_assert"})
_PRINTS = frozenset({"println", "print", "eprintln", "eprint", "dbg"})
_COMMENTS = COMMENTS
_PATH_IDENTIFIERS = frozenset({"identifier", "self", "super", "crate"})
_CONTROL = frozenset(
    {
        "if_expression",
        "while_expression",
        "loop_expression",
        "for_expression",
        "match_expression",
        "return_expression",
        "break_expression",
        "continue_expression",
        "try_expression",
    }
)


def _macro(node: Node) -> str:
    """Read the last segment of the macro path one invocation spells.

    A path such as ``std::assert_eq`` names the same macro as its bare form, while a local
    redefinition of that name is not distinguished from the standard macro.
    """
    macro = field(node, "macro") if node.type == "macro_invocation" else None
    if macro is None:
        return ""
    return _path_text(macro).rsplit("::", 1)[-1]


def _groups(node: Node) -> tuple[tuple[Node, ...], ...]:
    """Group one macro invocation's tokens by top-level commas."""
    tree = next((child for child in node.named_children if child.type == "token_tree"), None)
    return _token_groups(tree) if tree is not None else ()


def _bytes(node: Node, group: tuple[Node, ...]) -> bytes:
    """Read exactly the token range one grouped argument occupies."""
    offset = node.start_byte
    return (node.text or b"")[group[0].start_byte - offset : group[-1].end_byte - offset]


_PRECEDENCE = (
    frozenset({"||"}),
    frozenset({"&&"}),
    frozenset({"==", "!="}),
    frozenset({"<", ">", "<=", ">="}),
    frozenset({"|"}),
    frozenset({"^"}),
    frozenset({"&"}),
    frozenset({"<<", ">>"}),
    frozenset({"+", "-"}),
    frozenset({"*", "/", "%"}),
)


def _outer_operator(tokens: tuple[Node, ...]) -> Node | None:
    """Return the loosest-binding top-level operator of one operand."""
    operators = _top_level_operators(tokens)
    for level in _PRECEDENCE:
        found = next((token for token in operators if token.type in level), None)
        if found is not None:
            return found
    return None


def _parenthesized_expression(node: Node) -> bool:
    """Report a parenthesized token tree without a top-level comma."""
    if node.type != "token_tree":
        return False
    children = node.children
    if not children or children[0].type != "(" or children[-1].type != ")":
        return False
    inner = [child for child in children[1:-1] if child.type not in _COMMENTS]
    if inner and inner[-1].type == ",":
        return False
    return len(_token_groups(node)) == 1


def _unwrapped(group: tuple[Node, ...]) -> tuple[Node, ...]:
    """Reduce a single parenthesized expression operand to the tokens it carries."""
    tokens = group
    while len(tokens) == 1 and _parenthesized_expression(tokens[0]):
        groups = _token_groups(tokens[0])
        if len(groups) != 1 or not groups[0]:
            return tokens
        tokens = groups[0]
    return tokens


def _argument_list(token: Node) -> bool:
    """Report a token tree that opens a parenthesized argument list."""
    return token.type == "token_tree" and bool(token.children) and token.children[0].type == "("


def _path_token(token: Node, previous: Node | None, depth: int) -> bool:
    """Report one callee path token read at the angle depth before it."""
    if depth > 0:
        return True
    if token.type == "token_tree":
        return True
    if token.is_named:
        return token.type in _PATH_IDENTIFIERS or token.type == "integer_literal"
    if token.type in {".", "::"}:
        return True
    return token.type == "<" and previous is not None and previous.type == "::"


def _callee_depth(tokens: tuple[Node, ...]) -> int | None:
    """Track turbofish angle depth across a callee path, or None if it is not one."""
    depth = 0
    previous: Node | None = None
    for token in tokens:
        if not _path_token(token, previous, depth):
            return None
        depth = _angle_depth(token, previous, depth)
        previous = token
    return depth


def _callee_end(token: Node, depth: int) -> bool:
    """Report whether a token can end the callee before its argument list."""
    if token.type == "token_tree":
        return bool(token.children) and token.children[-1].type in {")", "]"}
    if token.is_named:
        return token.type in _PATH_IDENTIFIERS
    return token.type in {">", ">>"} and depth > 0


def _call_operand(tokens: tuple[Node, ...]) -> bool:
    """Report whether an operand is exactly one call applied to an argument list."""
    unwrapped = _unwrapped(tokens)
    if len(unwrapped) < 2 or not _argument_list(unwrapped[-1]):
        return False
    depth = _callee_depth(unwrapped[:-2])
    if depth is None:
        return False
    return _callee_end(unwrapped[-2], depth)


def _equality_mirrored(node: Node, group: tuple[Node, ...]) -> bool:
    """Report a mirrored positive comparison whose outermost operator is ==."""
    tokens = _unwrapped(group)
    operator = _outer_operator(tokens)
    if operator is None or operator.type != "==":
        return False
    index = next(position for position, token in enumerate(tokens) if token.id == operator.id)
    if index == 0 or index + 1 == len(tokens):
        return False
    left = tokens[:index]
    right = tokens[index + 1 :]
    if _call_operand(left) or _call_operand(right):
        return False
    return _bytes(node, _unwrapped(left)) == _bytes(node, _unwrapped(right))


def _mirrored(node: Node) -> bool:
    name, groups = _macro(node), _groups(node)
    if not groups:
        return False
    if name in _TRUTH:
        return _bytes(node, _unwrapped(groups[0])) == b"true" or _equality_mirrored(node, groups[0])
    if name in _TAUTOLOGY_EQUALITY:
        if len(groups) < 2:
            return False
        left, right = groups[0], groups[1]
        if _call_operand(left) or _call_operand(right):
            return False
        return _bytes(node, _unwrapped(left)) == _bytes(node, _unwrapped(right))
    return False


def _is_test(node: Node) -> bool:
    return node.type == "function_item" and any(
        path == "test" or path.endswith("::test") for path in _attribute_paths(node)
    )


class RustTestSyntax:
    """Interpret test attributes, assertion macros and console output."""

    def declarations(self, root: Node) -> tuple[TestDeclaration, ...]:
        return tuple(
            TestDeclaration(node, node_text(name))
            for node in walk(root)
            if _is_test(node)
            for name in (field(node, "name"),)
            if name is not None
        )

    def assertions(self, declaration: Node) -> tuple[TestAssertion, ...]:
        sites = tuple(
            TestAssertion(node, "assertion", mirrored=_mirrored(node))
            for node in self._body(declaration)
            if _macro(node) in _EQUALITY | _TRUTH
        )
        if "should_panic" in _attribute_paths(declaration):
            return (TestAssertion(declaration, "raises"), *sites)
        return sites

    def unrecognized_calls(self, declaration: Node) -> tuple[Node, ...]:
        return tuple(
            node
            for node in self._body(declaration)
            if node.type == "call_expression"
            or node.type == "macro_invocation"
            and _macro(node) not in _EQUALITY | _TRUTH | _PRINTS
        )

    def control_statements(self, declaration: Node) -> tuple[Node, ...]:
        return tuple(node for node in self._body(declaration) if node.type in _CONTROL)

    def _body(self, declaration: Node) -> tuple[Node, ...]:
        body = field(declaration, "body")
        return tuple(walk(body)) if body is not None else ()
