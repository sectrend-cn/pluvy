"""Attribute paths and arguments attached to Rust items."""

from tree_sitter import Node

from pluvy.languages.rust.imports import COMMENTS, MODULES, PATHS, _path_text
from pluvy.parsing.treesitter import field, node_text

_ITEMS = frozenset({"attribute_item", "inner_attribute_item"})
_SKIPPED = frozenset({"attribute_item", "line_comment", "block_comment"})
_ATTRIBUTE_PATHS = frozenset({"identifier"}) | PATHS
_COMMENTS = COMMENTS
_CONDITIONAL = "cfg_attr"


def _attribute_paths(node: Node) -> tuple[str, ...]:
    """Return the paths of every attribute item attached ahead of an item.

    Conditional attributes contribute the attributes they apply as well.
    """
    return tuple(path for item in _attribute_items_ahead(node) for path in _expanded_paths(item))


def _attribute_items_ahead(node: Node) -> tuple[Node, ...]:
    """Collect the attribute items written ahead of an item, newest first."""
    items: list[Node] = []
    sibling = node.prev_named_sibling
    while sibling is not None and sibling.type in _SKIPPED:
        if sibling.type == "attribute_item":
            items.append(sibling)
        sibling = sibling.prev_named_sibling
    return tuple(items)


def _attribute_path(item: Node) -> str:
    """Return the path naming one attribute, such as allow, derive or cfg_attr."""
    path = next((name for name in _path(item)), "")
    return path


def _conditional_attributes(item: Node) -> tuple[str, ...]:
    """Return the attribute paths a cfg_attr applies after its first predicate argument."""
    arguments = _arguments(item)
    groups = _groups(arguments) if arguments is not None else ()
    return tuple(name for group in groups[1:] for name in (_group_path(group),) if name is not None)


def _expanded_paths(item: Node) -> tuple[str, ...]:
    path = _attribute_path(item)
    if path != _CONDITIONAL:
        return (path,) if path else ()
    return _conditional_attributes(item)


def _attribute_items(nodes: tuple[Node, ...]) -> tuple[Node, ...]:
    """Return outer and inner attribute items in document order."""
    return tuple(node for node in nodes if node.type in _ITEMS)


def _path(item: Node) -> tuple[str, ...]:
    attribute = next((child for child in item.named_children if child.type == "attribute"), None)
    if attribute is None:
        return ()
    target = next(
        (child for child in attribute.named_children if child.type in _ATTRIBUTE_PATHS),
        None,
    )
    return (_path_text(target),) if target is not None else ()


def _arguments(item: Node) -> Node | None:
    attribute = next((child for child in item.named_children if child.type == "attribute"), None)
    return field(attribute, "arguments") if attribute is not None else None


def _groups(arguments: Node) -> tuple[tuple[Node, ...], ...]:
    """Group an attribute's token tree children by their top-level commas."""
    groups: list[list[Node]] = [[]]
    for child in arguments.children:
        if not child.is_named:
            if child.type == ",":
                groups.append([])
            continue
        if child.type not in _COMMENTS:
            groups[-1].append(child)
    return tuple(tuple(group) for group in groups if group)


def _group_path(group: tuple[Node, ...]) -> str | None:
    """Spell one conditional argument's attribute path, ignoring its own arguments."""
    names: list[str] = []
    for node in group:
        if node.type in _COMMENTS:
            continue
        if node.type in PATHS:
            names.append(_path_text(node))
        elif node.type == "identifier":
            names.append(node_text(node))
        elif node.type in MODULES:
            names.append(node_text(node))
    return "::".join(name for name in names if name) or None
