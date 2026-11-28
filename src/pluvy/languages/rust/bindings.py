"""Lexical declarations visible at one Rust syntax point without cross-file evidence."""

from tree_sitter import Node

from pluvy.languages.rust.imports import _expand_use, _extern_entries
from pluvy.languages.rust.patterns import _pattern_names
from pluvy.parsing.treesitter import field, node_text

_FUNCTIONS = frozenset({"function_item", "closure_expression"})
_PATTERN_SCOPES = frozenset({"for_expression", "match_arm"})
_VALUE_SCOPES = frozenset({"for_expression"})
_GUARDED = frozenset({"if_expression", "while_expression"})
_DECLARATIONS = frozenset({"let_declaration"})
_HOISTED = frozenset(
    {
        "function_item",
        "const_item",
        "static_item",
        "use_declaration",
        "extern_crate_declaration",
    }
)


def _visible_binding(node: Node, name: str) -> Node | None:
    """Locate the declaration a name resolves to at one point, innermost scope first.

    A Rust module does not inherit the names of the module that declares it, so the walk
    stops once it leaves the innermost module boundary, and value bindings and use aliases
    of one scope compete at that scope before any enclosing scope answers. A let chain does
    not move the queried point, so each of its conditions answers with the operands written
    ahead of it only.
    """
    point = node
    current = node.parent
    while current is not None:
        found = _scope_binding(current, point, name)
        if found is not None:
            return found
        if current.type == "mod_item":
            return None
        if current.type != "let_chain":
            point = current
        current = current.parent
    return None


def _scope_binding(scope: Node, point: Node, name: str) -> Node | None:
    if scope.type in _FUNCTIONS:
        return _parameter_binding(field(scope, "parameters"), name)
    if scope.type in _PATTERN_SCOPES:
        return _pattern_binding(scope, field(scope, "pattern"), name, point)
    if scope.type in _GUARDED:
        return _condition_binding(scope, name, point)
    return _item_binding(scope, point, name)


def _condition_binding(scope: Node, name: str, point: Node) -> Node | None:
    """Locate a let condition that has finished binding a name before the queried point."""
    alternative = field(scope, "alternative")
    if alternative is not None and _within(alternative, point):
        return None
    return next(
        (
            candidate
            for candidate in _let_conditions(field(scope, "condition"))
            if candidate.end_byte <= point.start_byte and _binds(field(candidate, "pattern"), name)
        ),
        None,
    )


def _let_conditions(condition: Node | None) -> tuple[Node, ...]:
    """Collect the let conditions of one guarded condition, a chain included."""
    if condition is None:
        return ()
    if condition.type == "let_condition":
        return (condition,)
    return tuple(child for child in condition.named_children if child.type == "let_condition")


def _parameter_binding(parameters: Node | None, name: str) -> Node | None:
    if parameters is None:
        return None
    for child in parameters.named_children:
        if _binds(field(child, "pattern") or child, name):
            return child
    return None


def _pattern_binding(scope: Node, pattern: Node | None, name: str, point: Node) -> Node | None:
    """Bind a pattern name only where the value producing the pattern cannot see it."""
    value = field(scope, "value") if scope.type in _VALUE_SCOPES else None
    if value is not None and _within(value, point):
        return None
    return scope if _binds(pattern, name) else None


def _item_binding(scope: Node, point: Node, name: str) -> Node | None:
    """Locate the value binding or use alias one item list declares under a name.

    ``let`` declarations apply only after their own end, while functions, constants,
    statics and use aliases are hoisted across the item list. Type-namespace items
    (``type``, ``struct``, ``enum``, ``trait``, ``union``, ``mod``) never answer here.
    """
    found: Node | None = None
    for child in scope.named_children:
        if child.type in _HOISTED:
            if _named(child, name) or _imports_name(child, name):
                found = child
            continue
        if child.type in _DECLARATIONS and child.end_byte <= point.start_byte:
            if _binds(field(child, "pattern"), name):
                found = child
    return found


def _within(container: Node, node: Node) -> bool:
    return container.start_byte <= node.start_byte and node.end_byte <= container.end_byte


def _imports_name(declaration: Node, name: str) -> bool:
    """Report a use or extern crate declaration that binds the name locally."""
    if declaration.type == "extern_crate_declaration":
        return any(entry.name == name for entry in _extern_entries(declaration))
    argument = field(declaration, "argument")
    return argument is not None and any(entry.name == name for entry in _expand_use(argument))


def _binds(pattern: Node | None, name: str) -> bool:
    return pattern is not None and any(
        node_text(binding) == name for binding in _pattern_names(pattern)
    )


def _named(node: Node, name: str) -> bool:
    declared = field(node, "name")
    return declared is not None and node_text(declared) == name
