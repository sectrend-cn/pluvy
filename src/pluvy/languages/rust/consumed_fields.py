"""Struct and variant fields read by derived impls and by destructuring patterns."""

from tree_sitter import Node

from pluvy.languages.rust.attributes import _attribute_paths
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
        external = _external_module(self.index.context.root)
        return frozenset(
            name.id for node in walk(self.index.context.root) for name in self._read(node, external)
        )

    def _read(self, node: Node, external: bool) -> tuple[Node, ...]:
        if node.type in _OWNERS and (external or _DERIVE in _attribute_paths(node)):
            return _declared(node, None)
        if node.type == "struct_pattern":
            return self._pattern(node)
        if node.type in _MODULE_VALUES:
            return _declared_name(node)
        return ()

    def _pattern(self, pattern: Node) -> tuple[Node, ...]:
        owner = self._owner(field(pattern, "type"))
        if owner is None:
            return ()
        return _declared(owner, frozenset(_bound(pattern)))

    def _owner(self, type_node: Node | None) -> Node | None:
        symbol = self.index.resolve(type_node) if type_node is not None else None
        return symbol.class_scope.node if symbol is not None and symbol.class_scope else None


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


def _external_module(root: Node) -> bool:
    return any(node.type == "mod_item" and field(node, "body") is None for node in walk(root))


def _declared(owner: Node, bound: frozenset[str] | None) -> tuple[Node, ...]:
    """Return declared field names, every one of them when no pattern restricts the read."""
    return tuple(
        name
        for declaration in walk(owner)
        if declaration.type == "field_declaration"
        for name in declaration.children_by_field_name("name")
        if bound is None or node_text(name) in bound
    )
