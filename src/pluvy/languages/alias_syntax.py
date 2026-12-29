"""Grammar interpretation for qualified imports and transparent alias expressions."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.semantics.model import ImportedName


@dataclass(frozen=True)
class GrammarNames:
    """Parentheses preserve identity; other transformations need explicit interpretation."""

    builtins: frozenset[str] = frozenset()

    def transparent(self, node: Node) -> Node | None:
        if node.type != "parenthesized_expression":
            return None
        children = tuple(
            child
            for child in node.named_children
            if child.type not in {"comment", "line_comment", "block_comment"}
        )
        return children[0] if len(children) == 1 else None

    def imported(self, entry: ImportedName) -> str:
        if not entry.original or entry.original == entry.module:
            return entry.module
        return f"{entry.module}.{entry.original}"

    def builtin(self, name: str) -> bool:
        return name in self.builtins
