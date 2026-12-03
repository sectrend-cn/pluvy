"""Incremental scope identification for Rust blocks and the items they declare."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.languages.change_scopes import GrammarScopes
from pluvy.languages.rust.imports import COMMENTS
from pluvy.parsing.treesitter import field

_BODIES = frozenset({"impl_item", "trait_item", "mod_item"})
_VALUES = frozenset({"const_item", "static_item"})
_MARKERS = frozenset({"attribute_item", "inner_attribute_item"})
_NON_ITEMS = COMMENTS | _MARKERS


@dataclass(frozen=True)
class RustScopes(GrammarScopes):
    """Keep a Rust block header from speaking for the items it contains."""

    def definition(self, node: Node) -> bool:
        """Report a declaration whose whole span one edit selects.

        A constant or static owns the diagnostics its initializer anchors, and so does every
        item an ``impl``, ``trait`` or inline module body declares directly, such as a
        method, an associated constant or type, a nested item or a multi-line ``use``. An
        edit on any line of such an item therefore keeps that item and leaves its
        neighbours alone. Comments and outer attributes are no items themselves.
        """
        return node.type in _VALUES or _block_item(node) or super().definition(node)

    def header_end(self, node: Node) -> int | None:
        """Report the last header line of an impl, trait or inline module.

        Only an edit that touches the header speaks for the whole block; an edit inside the
        body belongs to the item that declares it. The header always keeps the line that
        opens the body, so a trailing comment written on that line stays part of the header
        and a comment or attribute that starts a later line stays with that line.
        """
        if node.type not in _BODIES:
            return None if _block_item(node) else super().header_end(node)
        body = field(node, "body")
        if body is None:
            return node.end_point.row + 1
        first = body.named_children[0] if body.named_children else None
        if first is None:
            return body.end_point.row + 1
        return max(body.start_point.row + 1, first.start_point.row)


def _block_item(node: Node) -> bool:
    """Report a declaration written directly in an impl, trait or inline module body."""
    body = node.parent
    owner = body.parent if body is not None else None
    return (
        body is not None
        and body.type == "declaration_list"
        and node.type not in _NON_ITEMS
        and owner is not None
        and owner.type in _BODIES
        and field(owner, "body") == body
    )
