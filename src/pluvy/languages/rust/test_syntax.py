"""Rust test declarations, assertion macros and print families."""

from tree_sitter import Node

from pluvy.languages.rust.attributes import _attribute_paths
from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.testing.contracts import TestAssertion, TestDeclaration

_EQUALITY = frozenset({"assert_eq", "assert_ne", "debug_assert_eq", "debug_assert_ne"})
_TAUTOLOGY_EQUALITY = frozenset({"assert_eq", "debug_assert_eq"})
_TRUTH = frozenset({"assert", "debug_assert"})
_PRINTS = frozenset({"println", "print", "eprintln", "eprint", "dbg"})
_COMMENTS = frozenset({"line_comment", "block_comment"})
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


def _arguments(node: Node) -> tuple[tuple[int, int], ...]:
    """Group the top-level comma-separated arguments of one macro invocation."""
    tree = next((child for child in node.named_children if child.type == "token_tree"), None)
    if tree is None:
        return ()
    offset = node.start_byte
    groups: list[list[Node]] = [[]]
    for child in tree.children:
        if not child.is_named:
            if child.type == ",":
                groups.append([])
            continue
        if child.type not in _COMMENTS:
            groups[-1].append(child)
    return tuple(
        (group[0].start_byte - offset, group[-1].end_byte - offset) for group in groups if group
    )


def _bytes(node: Node, span: tuple[int, int]) -> bytes:
    """Read exactly the bytes one grouped argument occupies in the macro invocation."""
    return (node.text or b"")[span[0] : span[1]]


def _mirrored(node: Node) -> bool:
    name, spans = _macro(node), _arguments(node)
    if name in _TRUTH:
        return bool(spans) and _bytes(node, spans[0]) == b"true"
    if name in _TAUTOLOGY_EQUALITY:
        return len(spans) >= 2 and _bytes(node, spans[0]) == _bytes(node, spans[1])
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
