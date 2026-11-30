"""Attribute paths and arguments attached to Rust items."""

from tree_sitter import Node

from pluvy.languages.rust.imports import COMMENTS
from pluvy.parsing.treesitter import field, node_text, walk

_ITEMS = frozenset({"attribute_item", "inner_attribute_item"})
_SKIPPED = frozenset({"attribute_item", "line_comment", "block_comment"})
_ATTRIBUTE_PATHS = frozenset({"identifier", "scoped_identifier"})
_COMMENTS = COMMENTS
_CONDITIONAL = "cfg_attr"
_CONDITION = "cfg"
_EMPTY_ANY = "any"


def _attribute_paths(node: Node) -> tuple[str, ...]:
    """Return the paths of every attribute item attached ahead of an item.

    Conditional attributes contribute the attributes they apply as well.
    """
    return tuple(path for item in _attribute_items_ahead(node) for path in _expanded_paths(item))


def _module_attribute_paths(node: Node) -> tuple[str, ...]:
    """Return the paths of every attribute that applies to one module.

    A module carries the outer attributes written ahead of it and the inner attributes its
    own item list starts with. ``cfg(any())`` with no predicate is false, so the attributes
    a ``cfg_attr(any(), ..)`` applies never take effect, while every other predicate keeps
    the expansion the remaining attribute readers use.
    """
    items = _attribute_items_ahead(node) + _inner_attribute_items(node)
    return tuple(path for item in items for path in _applied_paths(item))


def _attribute_items_ahead(node: Node) -> tuple[Node, ...]:
    """Collect the attribute items written ahead of an item, newest first."""
    items: list[Node] = []
    sibling = node.prev_named_sibling
    while sibling is not None and sibling.type in _SKIPPED:
        if sibling.type == "attribute_item":
            items.append(sibling)
        sibling = sibling.prev_named_sibling
    return tuple(items)


def _inner_attribute_items(node: Node) -> tuple[Node, ...]:
    """Collect the inner attribute items a module writes at the start of its own list."""
    body = field(node, "body")
    if body is None:
        return ()
    items: list[Node] = []
    for child in body.named_children:
        if child.type == "inner_attribute_item":
            items.append(child)
        elif child.type not in _COMMENTS:
            break
    return tuple(items)


def _applied_paths(item: Node) -> tuple[str, ...]:
    """Return the paths one attribute item applies, skipping a never-active ``cfg_attr``."""
    if _attribute_path(item) == _CONDITIONAL and _never_active(_arguments(item)):
        return ()
    return _expanded_paths(item)


def _never_enabled(node: Node) -> bool:
    """Report an item that a ``cfg(any())`` attribute removes from the file.

    ``any()`` with no predicate is the empty disjunction, which is false wherever it is
    written: an outer attribute applies to every item, while a module also carries the
    inner attributes its own item list starts with. No other predicate is evaluated.
    """
    items = _attribute_items_ahead(node)
    if node.type == "mod_item":
        items += _inner_attribute_items(node)
    return any(_removes_item(item) for item in items)


def _removes_item(item: Node) -> bool:
    """Report one ``cfg`` attribute whose predicate is the empty disjunction."""
    return _attribute_path(item) == _CONDITION and _never_active(_arguments(item))


def _never_active(arguments: Node | None) -> bool:
    """Report a ``cfg`` or ``cfg_attr`` predicate that is false without evaluating any cfg.

    ``any()`` with no predicate is the empty disjunction, which is false. Every other
    predicate stays unevaluated, so the attributes it applies still count.
    """
    groups = _groups(arguments) if arguments is not None else ()
    if not groups:
        return False
    head = groups[0]
    return (
        len(head) == 2
        and head[0].type == "identifier"
        and node_text(head[0]) == _EMPTY_ANY
        and head[1].type == "token_tree"
        and not any(child.type not in _COMMENTS for child in head[1].named_children)
    )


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


def _attribute_items(root: Node) -> tuple[Node, ...]:
    """Return outer and inner attribute items in document order."""
    return tuple(node for node in walk(root) if node.type in _ITEMS)


def _path(item: Node) -> tuple[str, ...]:
    attribute = next((child for child in item.named_children if child.type == "attribute"), None)
    if attribute is None:
        return ()
    target = next(
        (child for child in attribute.named_children if child.type in _ATTRIBUTE_PATHS),
        None,
    )
    return (node_text(target),) if target is not None else ()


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
    names = [node_text(node) for node in group if node.type == "identifier"]
    return "::".join(names) if names else None
