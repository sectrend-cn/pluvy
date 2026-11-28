"""Canonical Rust use-tree expansion shared by dependency and binding evidence."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.parsing.treesitter import field, node_text

_COMMENTS = frozenset({"line_comment", "block_comment"})
_PATHS = frozenset({"scoped_identifier", "scoped_type_identifier"})


@dataclass(frozen=True)
class UseEntry:
    """One module binding or glob a use declaration introduces."""

    module: str
    name: str
    node: Node
    wildcard: bool = False


def _expand_use(argument: Node) -> tuple[UseEntry, ...]:
    """Expand one use declaration into canonical module and binding identities."""
    return _expand(argument, "")


def _path_text(node: Node) -> str:
    """Spell a path from its named segments, ignoring whitespace and absolute markers."""
    if node.type in _PATHS:
        path, name = field(node, "path"), field(node, "name")
        segment = node_text(name) if name is not None else ""
        prefix = _path_text(path) if path is not None else ""
        return f"{prefix}::{segment}" if prefix and segment else segment
    if node.type == "use_wildcard":
        return _path_text(node.named_children[0]) if node.named_children else ""
    return node_text(node)


def _expand(node: Node, prefix: str) -> tuple[UseEntry, ...]:
    if node.type in _COMMENTS:
        return ()
    if node.type == "use_wildcard":
        module = _join(prefix, _path_text(node))
        return (UseEntry(module, "*", node, True),) if module else ()
    if node.type == "scoped_use_list":
        return _expand_list(node, prefix)
    if node.type == "use_as_clause":
        return _expand_alias(node, prefix)
    if node.type == "self":
        return (UseEntry(prefix, prefix.rsplit("::", 1)[-1], node),) if prefix else ()
    text = _path_text(node)
    if not text:
        return ()
    return (UseEntry(_join(prefix, text), text.rsplit("::", 1)[-1], node),)


def _expand_list(node: Node, prefix: str) -> tuple[UseEntry, ...]:
    path, entries = field(node, "path"), field(node, "list")
    if entries is None:
        return ()
    base = _join(prefix, _path_text(path) if path is not None else "")
    return tuple(entry for child in entries.named_children for entry in _expand(child, base))


def _expand_alias(node: Node, prefix: str) -> tuple[UseEntry, ...]:
    """Keep the aliased module identity so ``self as alias`` stays the enclosing module."""
    alias, path = field(node, "alias"), field(node, "path")
    if alias is None or path is None:
        return ()
    module = prefix if path.type == "self" else _join(prefix, _path_text(path))
    return (UseEntry(module, node_text(alias), alias),) if module else ()


def _join(prefix: str, path: str) -> str:
    return f"{prefix}::{path}" if prefix and path else prefix or path
