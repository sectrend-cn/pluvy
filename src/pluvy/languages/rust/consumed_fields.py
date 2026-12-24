"""Struct and variant fields read by derived impls and by destructuring patterns."""

from tree_sitter import Node

from pluvy.languages.rust.attributes import _attribute_paths
from pluvy.languages.rust.imports import MODULES, PATHS, _expand_use, _module_root
from pluvy.languages.rust.modules import (
    RustModuleItems,
    _module_items,
    _module_rooted,
    _names_a_macro,
    _path_target,
    _target,
)
from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.index import SemanticIndex

_OWNERS = frozenset({"struct_item", "enum_item", "union_item"})
_DERIVE = "derive"
_MODULE_VALUES = frozenset({"const_item", "static_item"})


class RustConsumedFields:
    """Treat fields of derived items and fields bound by struct patterns as read."""

    def __init__(self, index: SemanticIndex) -> None:
        self.index = index

    def used_declarations(self) -> frozenset[int]:
        items = _module_items(self.index)
        nodes = self.index.context.nodes
        external = _external_module(nodes)
        declared = {name.id for node in nodes for name in self._read(node, external)}
        return frozenset(declared | _path_targets(nodes, items))

    def _read(self, node: Node, external: bool) -> tuple[Node, ...]:
        if node.type in _OWNERS and (external or _DERIVE in _attribute_paths(node)):
            return _declared(node, None)
        if node.type == "struct_pattern":
            return self._pattern(node)
        if node.type in _MODULE_VALUES:
            return _declared_name(node)
        return _phantom(node)

    def _pattern(self, pattern: Node) -> tuple[Node, ...]:
        owner = self._owner(field(pattern, "type"))
        if owner is None:
            return ()
        return _declared(owner, frozenset(_bound(pattern)))

    def _owner(self, type_node: Node | None) -> Node | None:
        symbol = self.index.resolve(type_node) if type_node is not None else None
        return symbol.class_scope.node if symbol is not None and symbol.class_scope else None


def _phantom(node: Node) -> tuple[Node, ...]:
    """Report a field whose declared type names the ``PhantomData`` marker.

    The marker owns a type parameter instead of a value, so rustc never reports the field
    as unused and neither does this analysis. Any other field declaration reads nothing.
    """
    if node.type != "field_declaration":
        return ()
    name = field(node, "name")
    declared = field(node, "type")
    if name is None or declared is None:
        return ()
    path = node_text(declared).split("<", 1)[0].replace(" ", "")
    return (name,) if path.rsplit("::", 1)[-1] == "PhantomData" else ()


def _bound(pattern: Node) -> tuple[str, ...]:
    """Return the field names a struct pattern reads; only a lone wildcard skips its field."""
    names: list[str] = []
    for child in pattern.named_children:
        if child.type != "field_pattern":
            continue
        name = field(child, "name")
        if name is not None and not _wildcard(field(child, "pattern")):
            names.append(node_text(name))
    return tuple(names)


def _wildcard(node: Node | None) -> bool:
    if node is None:
        return False
    return node.type == "_" or (node.type == "identifier" and node_text(node) == "_")


def _declared_name(node: Node) -> tuple[Node, ...]:
    name = field(node, "name")
    return (name,) if name is not None else ()


def _path_targets(nodes: tuple[Node, ...], items: RustModuleItems) -> set[int]:
    """Count the declarations in-file keyword paths and imports resolve to.

    A path spelled as a macro name stays out: a macro name reaches the macro namespace, so
    it counts no same-named value as read even when the macro takes arguments.
    """
    targets: set[int] = set()
    for node in nodes:
        if node.type not in PATHS or not _module_rooted(node) or _names_a_macro(node):
            continue
        target = _path_target(node, items)
        if target is not None:
            targets.add(target.id)
    return targets | _import_targets(nodes, items)


def _import_targets(nodes: tuple[Node, ...], items: RustModuleItems) -> set[int]:
    """Count the declarations keyword-rooted alias imports resolve to."""
    targets: set[int] = set()
    for node in nodes:
        if node.type != "use_declaration":
            continue
        argument = field(node, "argument")
        if argument is None:
            continue
        targets.update(_entry_targets(argument, items))
    return targets


def _entry_targets(argument: Node, items: RustModuleItems) -> set[int]:
    targets: set[int] = set()
    for entry in _expand_use(argument):
        if entry.wildcard or _module_root(entry.module) not in MODULES:
            continue
        resolved = _target(entry.node, tuple(entry.module.split("::")), items)
        if resolved is not None:
            targets.add(resolved.id)
    return targets


def _external_module(nodes: tuple[Node, ...]) -> bool:
    return any(node.type == "mod_item" and field(node, "body") is None for node in nodes)


def _declared(owner: Node, bound: frozenset[str] | None) -> tuple[Node, ...]:
    """Return declared field names, every one of them when no pattern restricts the read."""
    return tuple(
        name
        for declaration in walk(owner)
        if declaration.type == "field_declaration"
        for name in declaration.children_by_field_name("name")
        if bound is None or node_text(name) in bound
    )
