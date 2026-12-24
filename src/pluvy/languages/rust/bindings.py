"""Lexical declarations visible at one Rust syntax point without cross-file evidence."""

from tree_sitter import Node

from pluvy.languages.rust.imports import MODULES, ImportValues, UseEntry
from pluvy.languages.rust.modules import RustModuleItems, _targets
from pluvy.languages.rust.patterns import _pattern_names
from pluvy.parsing.treesitter import field, node_text

_FUNCTIONS = frozenset({"function_item", "closure_expression"})
_PATTERN_SCOPES = frozenset({"for_expression", "match_arm"})
_MEMBER_OWNERS = frozenset({"impl_item", "trait_item"})
_VALUE_SCOPES = frozenset({"for_expression"})
_GUARDED = frozenset({"if_expression", "while_expression"})
_DECLARATIONS = frozenset({"let_declaration"})
_HOISTED = frozenset(
    {
        "function_item",
        "const_item",
        "static_item",
        "use_declaration",
    }
)
_TYPE_ONLY = frozenset({"enum_item", "trait_item", "type_item", "union_item", "mod_item"})


class RustScopeNames:
    """Index each lexical scope's candidate binding names once for a session."""

    def __init__(self) -> None:
        self._tables: dict[int, dict[str, tuple[Node, ...]]] = {}

    @classmethod
    def for_root(cls, cache: dict[int, "RustScopeNames"], root: Node) -> "RustScopeNames":
        """Reuse or create one snapshot's scope index in the session cache."""
        if root.id not in cache:
            cache[root.id] = cls()
        return cache[root.id]

    def candidates(self, scope: Node, name: str, values: ImportValues) -> tuple[Node, ...]:
        """Return the scope children that may bind one name, in source order."""
        key = scope.id
        table = self._tables.get(key)
        if table is None:
            table = self._build_index(scope, values)
            self._tables[key] = table
        return table.get(name, ())

    def _build_index(self, scope: Node, values: ImportValues) -> dict[str, tuple[Node, ...]]:
        if _member_list(scope):
            return {}
        grouped: dict[str, list[Node]] = {}
        for child in scope.named_children:
            for bound_name in self._binding_names(child, values):
                grouped.setdefault(bound_name, []).append(child)
        return {name: tuple(items) for name, items in grouped.items()}

    def _binding_names(self, child: Node, values: ImportValues) -> frozenset[str]:
        if child.type in _DECLARATIONS:
            pattern = field(child, "pattern")
            if pattern is None:
                return frozenset()
            return frozenset(node_text(binding) for binding in _pattern_names(pattern))
        if child.type in _HOISTED or _constructor(child):
            declared = field(child, "name")
            names = set(values.get(child.id, ()))
            if declared is not None:
                names.add(node_text(declared))
            return frozenset(names)
        return frozenset()


def _visible_binding(
    node: Node, name: str, values: ImportValues, names: RustScopeNames
) -> Node | None:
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
        found = _scope_binding(current, point, name, values, names)
        if found is not None:
            return found
        if current.type == "mod_item":
            return None
        if current.type not in {"let_chain", "match_pattern"}:
            point = current
        current = current.parent
    return None


def _scope_binding(
    scope: Node, point: Node, name: str, values: ImportValues, names: RustScopeNames
) -> Node | None:
    if scope.type in _FUNCTIONS:
        return _parameter_binding(field(scope, "parameters"), name)
    if scope.type in _PATTERN_SCOPES:
        found = _pattern_binding(scope, field(scope, "pattern"), name, point)
        return _guard_binding(scope, name, point) or found
    if scope.type in _GUARDED:
        return _condition_binding(scope, name, point)
    return _item_binding(scope, point, name, values, names)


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
    """Collect the let conditions of one guarded condition, a chain included.

    Only the condition itself contributes bindings: a nested ``if`` expression that
    happens to carry its own let condition keeps them to its own branches.
    """
    if condition is None:
        return ()
    if condition.type == "let_condition":
        return (condition,)
    if condition.type != "let_chain":
        return ()
    return tuple(child for child in condition.named_children if child.type == "let_condition")


def _guard_binding(scope: Node, name: str, point: Node) -> Node | None:
    """Locate a let binding a match guard puts in scope for the rest of its arm.

    The guard's let bindings stay visible to the following guard operands and to the
    arm body, while a binding inside a plain block of the guard stays nested.
    """
    if scope.type != "match_arm":
        return None
    pattern = field(scope, "pattern")
    guard = field(pattern, "condition") if pattern is not None else None
    if guard is None:
        return None
    body = field(scope, "value")
    in_body = body is not None and _within(body, point)
    return next(
        (
            candidate
            for candidate in _let_conditions(guard)
            if (in_body or candidate.end_byte <= point.start_byte)
            and _binds(field(candidate, "pattern"), name)
        ),
        None,
    )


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


def _item_binding(
    scope: Node, point: Node, name: str, values: ImportValues, names: RustScopeNames
) -> Node | None:
    """Locate the value binding or item one item list declares under a name.

    ``let`` declarations apply only after their own end, while functions, constants,
    statics, use aliases and tuple or unit struct constructors are hoisted across the
    item list. A visible ``let`` outranks those hoisted entries. Type-namespace items
    (``type``, a struct with fields, ``enum``, ``trait``, ``union``, ``mod``) and an
    ``extern crate`` alias never answer here.
    """
    item: Node | None = None
    local: Node | None = None
    for child in names.candidates(scope, name, values):
        if child.type in _DECLARATIONS:
            local = _visible_local(child, point, name) or local
            continue
        item = _visible_item(child, name, values) or item
    return local or item


def _visible_local(child: Node, point: Node, name: str) -> Node | None:
    """Report a let declaration that has finished binding the name at this point."""
    if child.end_byte > point.start_byte:
        return None
    return child if _binds(field(child, "pattern"), name) else None


def _visible_item(child: Node, name: str, values: ImportValues) -> Node | None:
    """Report a hoisted item that declares the value name in this item list."""
    if child.type not in _HOISTED and not _constructor(child):
        return None
    if _named(child, name) or _imports_name(child, name, values):
        return child
    return None


def _within(container: Node, node: Node) -> bool:
    return container.start_byte <= node.start_byte and node.end_byte <= container.end_byte


def _imports_name(declaration: Node, name: str, values: ImportValues) -> bool:
    """Report a use declaration whose imported target binds this value name."""
    return name in values.get(declaration.id, frozenset())


def _value_entry(declaration: Node, entry: UseEntry, items: RustModuleItems) -> bool:
    """Report an imported entry whose in-file target also binds a value.

    A scope may declare one name in both namespaces, so the imported name binds a
    value as soon as any same-named declaration in its target scope does. A ``self``
    import names the parent item itself, which stays in the type namespace.
    """
    if entry.self_import:
        return False
    segments = tuple(entry.module.split("::"))
    if not segments or segments[0] not in MODULES:
        return True
    targets = _targets(declaration, segments, items)
    if not targets:
        return True
    return any(target.parent is None or not _type_only(target.parent) for target in targets)


def _member_list(scope: Node) -> bool:
    """Report a type's member list, whose items only its own type can reach by name."""
    owner = scope.parent
    return scope.type == "declaration_list" and owner is not None and owner.type in _MEMBER_OWNERS


def _constructor(node: Node) -> bool:
    """Report a tuple or unit struct, whose name also binds a value constructor."""
    return node.type == "struct_item" and not _braced(node)


def _braced(node: Node) -> bool:
    """Report a struct that declares named fields instead of a value constructor."""
    body = field(node, "body")
    return body is not None and body.type == "field_declaration_list"


def _type_only(item: Node) -> bool:
    """Report an item that declares this name in the type namespace only."""
    return item.type in _TYPE_ONLY or (item.type == "struct_item" and _braced(item))


def _binds(pattern: Node | None, name: str) -> bool:
    return pattern is not None and any(
        node_text(binding) == name for binding in _pattern_names(pattern)
    )


def _named(node: Node, name: str) -> bool:
    declared = field(node, "name")
    return declared is not None and node_text(declared) == name
