"""Lexical declarations visible at one Rust syntax point without cross-file evidence."""

from tree_sitter import Node

from pluvy.languages.rust.patterns import _pattern_names
from pluvy.parsing.treesitter import field, node_text

_FUNCTIONS = frozenset({"function_item", "closure_expression"})
_PATTERN_SCOPES = frozenset({"for_expression", "match_arm", "let_condition"})
_GUARDED = frozenset({"if_expression", "while_expression"})
_DECLARATIONS = frozenset({"let_declaration", "const_item", "static_item"})
_ITEMS = frozenset(
    {
        "function_item",
        "struct_item",
        "enum_item",
        "union_item",
        "trait_item",
        "type_item",
        "mod_item",
    }
)
_BINDING_OWNERS = _DECLARATIONS | _ITEMS


def _visible_binding(node: Node, name: str) -> Node | None:
    """Locate the declaration a name resolves to at one point, innermost scope first.

    A Rust module does not inherit the names of the module that declares it, so the walk
    stops once it leaves the innermost module boundary.
    """
    point = node
    current = node.parent
    while current is not None:
        found = _scope_binding(current, point, name)
        if found is not None:
            return found
        if current.type == "mod_item":
            return None
        point = current
        current = current.parent
    return None


def _scope_binding(scope: Node, point: Node, name: str) -> Node | None:
    if scope.type in _FUNCTIONS:
        return _parameter_binding(field(scope, "parameters"), name)
    if scope.type in _PATTERN_SCOPES:
        return _pattern_binding(scope, field(scope, "pattern"), name)
    if scope.type in _GUARDED:
        return _condition_binding(field(scope, "condition"), name)
    return _preceding_binding(scope, point, name)


def _condition_binding(condition: Node | None, name: str) -> Node | None:
    """Locate a let condition whose pattern binds a name inside the guarded branch."""
    if condition is None:
        return None
    conditions = (condition,) if condition.type == "let_condition" else condition.named_children
    for candidate in conditions:
        if candidate.type == "let_condition" and _binds(field(candidate, "pattern"), name):
            return candidate
    return None


def _parameter_binding(parameters: Node | None, name: str) -> Node | None:
    if parameters is None:
        return None
    for child in parameters.named_children:
        if _binds(field(child, "pattern") or child, name):
            return child
    return None


def _pattern_binding(scope: Node, pattern: Node | None, name: str) -> Node | None:
    return scope if _binds(pattern, name) else None


def _preceding_binding(scope: Node, point: Node, name: str) -> Node | None:
    """Return the last binding declaration written before one point in its scope."""
    found: Node | None = None
    for child in scope.named_children:
        if child.start_byte >= point.start_byte:
            break
        if child.type in _BINDING_OWNERS and (
            _binds(field(child, "pattern"), name) or _named(child, name)
        ):
            found = child
    return found


def _binds(pattern: Node | None, name: str) -> bool:
    return pattern is not None and any(
        node_text(binding) == name for binding in _pattern_names(pattern)
    )


def _named(node: Node, name: str) -> bool:
    declared = field(node, "name")
    return declared is not None and node_text(declared) == name
