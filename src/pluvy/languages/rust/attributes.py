"""Attribute paths and arguments attached to Rust items."""

from tree_sitter import Node

from pluvy.parsing.treesitter import field, node_text, walk

_ITEMS = frozenset({"attribute_item", "inner_attribute_item"})
_SKIPPED = frozenset({"attribute_item", "line_comment", "block_comment"})
_PATHS = frozenset({"identifier", "scoped_identifier"})


def _attribute_paths(node: Node) -> tuple[str, ...]:
    """Return the paths of every attribute item attached ahead of an item."""
    sibling = node.prev_named_sibling
    paths: list[str] = []
    while sibling is not None and sibling.type in _SKIPPED:
        if sibling.type == "attribute_item":
            paths.extend(_path(sibling))
        sibling = sibling.prev_named_sibling
    return tuple(paths)


def _attribute_path(item: Node) -> str:
    """Return the path naming one attribute, such as allow, derive or cfg_attr."""
    path = next((name for name in _path(item)), "")
    return path


def _attribute_arguments(item: Node) -> tuple[str, ...]:
    """Return the identifier arguments inside one attribute's token tree."""
    attribute = next((child for child in item.named_children if child.type == "attribute"), None)
    if attribute is None:
        return ()
    arguments = field(attribute, "arguments")
    if arguments is None:
        return ()
    return tuple(node_text(node) for node in walk(arguments) if node.type == "identifier")


def _attribute_items(root: Node) -> tuple[Node, ...]:
    """Return outer and inner attribute items in document order."""
    return tuple(node for node in walk(root) if node.type in _ITEMS)


def _path(item: Node) -> tuple[str, ...]:
    attribute = next((child for child in item.named_children if child.type == "attribute"), None)
    if attribute is None:
        return ()
    target = next((child for child in attribute.named_children if child.type in _PATHS), None)
    return (node_text(target),) if target is not None else ()
