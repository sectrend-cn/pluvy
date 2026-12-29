"""Resolve Java serializer receiver types from explicit imported type declarations."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.languages.java.type_syntax import JavaTypeChecks
from pluvy.parsing.treesitter import field
from pluvy.semantics.aliases import QualifiedNames


@dataclass(frozen=True)
class JavaEncodingTypes:
    """Use declared receiver contracts, never method spelling alone."""

    names: QualifiedNames

    def receiver(self, node: Node) -> str:
        current = node
        while True:
            transparent = self.names.syntax.transparent(current)
            if transparent is None:
                break
            current = transparent
        if current.type == "object_creation_expression":
            return self.annotation(field(current, "type"))
        symbol = self.names.index.resolve(current)
        return self.annotation(symbol.annotation) if symbol is not None else ""

    def annotation(self, node: Node | None) -> str:
        if node is None:
            return ""
        if node.type == "generic_type":
            node = node.named_children[0]
        owner = self.names.index.owner_index(node)
        names = (
            self.names if owner is self.names.index else QualifiedNames(owner, self.names.syntax)
        )
        if node.type == "type_identifier":
            name = owner.text(node)
            symbol = owner.lookup(name, owner.locations.get(node.id, 0))
            if symbol is not None and symbol.kind == "import":
                if JavaTypeChecks.type_parameter(node, name, owner.context.source):
                    return ""
                entry = names.imports.get(symbol.node.id)
                if entry is not None:
                    return names.syntax.imported(entry)
        return names.qualified(node)
