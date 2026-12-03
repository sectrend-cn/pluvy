"""Incremental scope identification for Rust block headers."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.languages.change_scopes import GrammarScopes
from pluvy.parsing.treesitter import field

_HEADED = frozenset({"impl_item", "trait_item", "mod_item"})


@dataclass(frozen=True)
class RustScopes(GrammarScopes):
    """Keep a Rust block header from speaking for the items it contains."""

    def header_end(self, node: Node) -> int | None:
        """Report the last header line of an impl, trait or inline module.

        Only an edit that touches the header speaks for the whole block; an edit inside the
        body belongs to the item that declares it.
        """
        if node.type not in _HEADED:
            return super().header_end(node)
        body = field(node, "body")
        if body is None:
            return node.end_point.row + 1
        first = next((child for child in body.named_children if child.type != "comment"), None)
        return first.start_point.row if first is not None else body.end_point.row + 1
