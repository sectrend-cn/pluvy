"""Incremental scope identification for Rust block headers and value items."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.languages.change_scopes import GrammarScopes
from pluvy.languages.rust.imports import COMMENTS
from pluvy.parsing.treesitter import field

_HEADED = frozenset({"impl_item", "trait_item", "mod_item"})
_VALUES = frozenset({"const_item", "static_item"})


@dataclass(frozen=True)
class RustScopes(GrammarScopes):
    """Keep a Rust block header from speaking for the items it contains."""

    def definition(self, node: Node) -> bool:
        """Report a constant or static whose initializer forms one diagnosable unit.

        A diagnostic inside a multi-line initializer is anchored on the line that declares
        it, so an edit on the last line of that initializer keeps the whole item selected
        while the items around it stay independent.
        """
        return node.type in _VALUES or super().definition(node)

    def header_end(self, node: Node) -> int | None:
        """Report the last header line of an impl, trait or inline module.

        Only an edit that touches the header speaks for the whole block; an edit inside the
        body belongs to the item that declares it. The header keeps the line that opens the
        body even when a trailing comment or a wrapped header moves the next item down.
        """
        if node.type not in _HEADED:
            return super().header_end(node)
        body = field(node, "body")
        if body is None:
            return node.end_point.row + 1
        first = next((child for child in body.named_children if child.type not in COMMENTS), None)
        if first is None:
            return body.end_point.row + 1
        return max(body.start_point.row + 1, first.start_point.row)
