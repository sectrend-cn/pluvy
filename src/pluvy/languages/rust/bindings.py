"""Lexical declarations visible at one Rust syntax point without cross-file evidence."""

from tree_sitter import Node

from pluvy.languages.rust.patterns import _pattern_names
from pluvy.parsing.treesitter import field, node_text

_FUNCTIONS = frozenset({"function_item", "closure_expression"})
_PATTERN_SCOPES = frozenset({"for_expression", "match_arm", "let_condition"})
_DECLARATIONS = frozenset({"let_declaration", "const_item", "static_item"})


def _visible_binding(node: Node, name: str) -> Node | None:
    """Locate the declaration a name resolves to at one point, innermost scope first."""
    point = node
    current = node.parent
    while current is not None:
        found = _scope_binding(current, point, name)
        if found is not None:
            return found
        point = current
        current = current.parent
    return None


def _scope_binding(scope: Node, point: Node, name: str) -> Node | None:
    if scope.type in _FUNCTIONS:
        return _parameter_binding(field(scope, "parameters"), name)
    if scope.type in _PATTERN_SCOPES:
        return _pattern_binding(scope, field(scope, "pattern"), name)
    return _preceding_binding(scope, point, name)


def _parameter_binding(parameters: Node | None, name: str) -> Node | None:
    if parameters is None:
        return None
    return next((child for child in parameters.named_children if _binds(child, name)), None)


def _pattern_binding(scope: Node, pattern: Node | None, name: str) -> Node | None:
    return scope if _binds(pattern, name) else None


def _preceding_binding(scope: Node, point: Node, name: str) -> Node | None:
    """Return the last binding declaration written before one point in its scope."""
    for child in scope.named_children:
        if child.start_byte >= point.start_byte:
            break
        if child.type in _DECLARATIONS and (
            _binds(field(child, "pattern"), name) or _named(child, name)
        ):
            return child
    return None


def _binds(pattern: Node | None, name: str) -> bool:
    return pattern is not None and any(
        node_text(binding) == name for binding in _pattern_names(pattern)
    )


def _named(node: Node, name: str) -> bool:
    declared = field(node, "name")
    return declared is not None and node_text(declared) == name
