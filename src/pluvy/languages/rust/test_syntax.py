"""Rust test declarations, assertion macros and print families."""

from tree_sitter import Node

from pluvy.languages.rust.attributes import _attribute_paths
from pluvy.languages.rust.imports import COMMENTS
from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.testing.contracts import TestAssertion, TestDeclaration

_EQUALITY = frozenset({"assert_eq", "assert_ne", "debug_assert_eq", "debug_assert_ne"})
_TAUTOLOGY_EQUALITY = frozenset({"assert_eq", "debug_assert_eq"})
_TRUTH = frozenset({"assert", "debug_assert"})
_PRINTS = frozenset({"println", "print", "eprintln", "eprint", "dbg"})
_COMMENTS = COMMENTS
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
    macro = field(node, "macro") if node.type == "macro_invocation" else None
    return node_text(macro) if macro is not None else ""


_DELIMITERS = frozenset({"(", ")", "[", "]", "{", "}"})


def _tokens(tree: Node) -> tuple[Node, ...]:
    """Return the tokens between a token tree's outer delimiters."""
    return tuple(tree.children[1:-1] if len(tree.children) > 1 else ())


def _groups(node: Node) -> tuple[tuple[Node, ...], ...]:
    """Group one macro invocation's tokens by top-level commas.

    Anonymous operators stay part of their argument, and a comma inside turbofish
    angle brackets does not start a new argument.
    """
    tree = next((child for child in node.named_children if child.type == "token_tree"), None)
    if tree is None:
        return ()
    return _grouped(_tokens(tree))


def _grouped(tokens: tuple[Node, ...]) -> tuple[tuple[Node, ...], ...]:
    """Split tokens into arguments, keeping operators and turbofish commas inside one."""
    groups: list[list[Node]] = [[]]
    depth = 0
    previous: Node | None = None
    for child in tokens:
        if _separator(child, depth):
            groups.append([])
            previous = child
            continue
        depth = _angle_depth(child, previous, depth)
        if _counted(child):
            groups[-1].append(child)
        previous = child
    return tuple(tuple(group) for group in groups if group)


def _separator(node: Node, depth: int) -> bool:
    return not node.is_named and node.type == "," and depth == 0


def _angle_depth(node: Node, previous: Node | None, depth: int) -> int:
    """Track turbofish angle brackets so their commas stay inside one argument."""
    if node.is_named:
        return depth
    if node.type == "<" and previous is not None and previous.type == "::":
        return depth + 1
    return max(depth - 1, 0) if node.type == ">" else depth


def _counted(node: Node) -> bool:
    if node.is_named:
        return node.type not in _COMMENTS
    return node.type not in _DELIMITERS


def _bytes(node: Node, group: tuple[Node, ...]) -> bytes:
    """Read exactly the token range one grouped argument occupies."""
    offset = node.start_byte
    return (node.text or b"")[group[0].start_byte - offset : group[-1].end_byte - offset]


def _equality_mirrored(node: Node, group: tuple[Node, ...]) -> bool:
    """Report a mirrored positive comparison such as `a == a` inside a truth assertion."""
    for index, token in enumerate(group):
        if token.is_named or token.type != "==" or index == 0 or index + 1 == len(group):
            continue
        left = _bytes(node, group[:index])
        right = _bytes(node, group[index + 1 :])
        return left == right
    return False


def _mirrored(node: Node) -> bool:
    name, groups = _macro(node), _groups(node)
    if not groups:
        return False
    if name in _TRUTH:
        return _bytes(node, groups[0]) == b"true" or _equality_mirrored(node, groups[0])
    if name in _TAUTOLOGY_EQUALITY:
        return len(groups) >= 2 and _bytes(node, groups[0]) == _bytes(node, groups[1])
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
