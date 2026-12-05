"""Canonical Rust use-tree expansion shared by dependency and binding evidence."""

from collections.abc import Mapping
from dataclasses import dataclass

from tree_sitter import Node

from pluvy.parsing.treesitter import field, node_text, walk

COMMENTS = frozenset({"line_comment", "block_comment"})
type ImportValues = Mapping[int, frozenset[str]]
PATHS = frozenset({"scoped_identifier", "scoped_type_identifier"})
MODULES = frozenset({"crate", "self", "super"})


@dataclass(frozen=True)
class UseEntry:
    """One module binding or glob a use declaration introduces."""

    module: str
    name: str
    node: Node
    original: str = ""
    wildcard: bool = False
    self_import: bool = False


def _expand_use(argument: Node) -> tuple[UseEntry, ...]:
    """Expand one use declaration into canonical module and binding identities."""
    return _expand(argument, "")


def _extern_entries(node: Node) -> tuple[UseEntry, ...]:
    """Expand an extern crate declaration into the binding it introduces."""
    name = field(node, "name")
    if name is None:
        return ()
    alias = field(node, "alias")
    declared = node_text(name)
    return (UseEntry(declared, node_text(alias or name), alias or name, declared),)


def _declaration_entries(root: Node) -> tuple[tuple[Node, tuple[UseEntry, ...]], ...]:
    """Expand every binding declaration once, keeping the declaration that owns it."""
    pending: list[tuple[Node, tuple[UseEntry, ...]]] = []
    for node in walk(root):
        if node.type == "use_declaration":
            argument = field(node, "argument")
            if argument is not None:
                pending.append((node, _expand_use(argument)))
        elif node.type == "extern_crate_declaration":
            pending.append((node, _extern_entries(node)))
    return tuple(pending)


def _path_text(node: Node) -> str:
    """Spell a path from its named segments, ignoring whitespace and absolute markers."""
    if node.type in PATHS:
        path, name = field(node, "path"), field(node, "name")
        segment = node_text(name) if name is not None else ""
        prefix = _path_text(path) if path is not None else ""
        return f"{prefix}::{segment}" if prefix and segment else segment
    if node.type == "use_wildcard":
        return _path_text(node.named_children[0]) if node.named_children else ""
    return node_text(node)


def _module_scope(node: Node) -> Node:
    """Return the item list of the module scope that contains the node."""
    current = node.parent
    while current is not None:
        if current.type == "mod_item":
            return field(current, "body") or current
        current = current.parent
    return _tree_root(node)


def _scope_modules(node: Node) -> frozenset[str]:
    """Return the modules declared in the same module scope as the node."""
    return _mod_item_names(_module_scope(node))


def _item_absolute(node: Node) -> bool:
    """Report one expanded use item whose full path carries a leading :: marker."""
    leftmost = _item_path(node)
    parent = node.parent
    while parent is not None and parent.type != "use_declaration":
        if parent.type == "scoped_use_list":
            path = field(parent, "path")
            if path is None:
                return _leading_marker(parent) or _leftmost_absolute(leftmost)
            leftmost = path
        parent = parent.parent
    return _leftmost_absolute(leftmost)


def _leftmost_absolute(node: Node | None) -> bool:
    """Report a use path that itself starts with a leading :: marker."""
    return node is not None and _starts_absolute(node)


def _leading_marker(node: Node) -> bool:
    """Report an unnamed use list root written with its own leading :: marker."""
    return any(child.type == "::" for child in node.children)


def _item_path(node: Node) -> Node | None:
    """Return the path node that spells one expanded use item's own segments."""
    parent = node.parent
    if parent is not None and parent.type == "use_as_clause" and field(parent, "alias") == node:
        return field(parent, "path")
    if node.type == "use_wildcard":
        return _wildcard_value(node)
    return node


def _starts_absolute(node: Node) -> bool:
    """Follow a use path to its root segment and report a leading :: marker."""
    current: Node | None = node
    while current is not None and current.type in PATHS:
        inner = field(current, "path")
        if inner is None:
            return any(child.type == "::" for child in current.children)
        current = inner
    return False


def _mod_item_names(scope: Node) -> frozenset[str]:
    return frozenset(
        node_text(name)
        for child in scope.named_children
        if child.type == "mod_item"
        for name in (field(child, "name"),)
        if name is not None
    )


def _tree_root(node: Node) -> Node:
    root = node
    while root.parent is not None:
        root = root.parent
    return root


def _qualified_root(node: Node) -> bool:
    """Report whether an identifier names the crate root of a use or qualified path."""
    parent = node.parent
    if parent is None:
        return False
    if parent.type in PATHS:
        path = field(parent, "path")
        return path is None or path.id == node.id
    if parent.type == "scoped_use_list":
        return field(parent, "path") == node
    return parent.type == "use_declaration"


def _root_node(argument: Node) -> Node | None:
    """Return the identifier that roots a use declaration's path."""
    root = _use_root(_wildcard_value(argument) or argument)
    return root if root is not None and root.type == "identifier" else None


def _wildcard_value(node: Node) -> Node | None:
    if node.type != "use_wildcard":
        return None
    children = [child for child in node.named_children if child.type not in COMMENTS]
    return children[0] if children else None


def _use_root(node: Node) -> Node | None:
    current: Node | None = node
    while current is not None and current.type == "scoped_use_list":
        current = field(current, "path")
    while current is not None and current.type in PATHS:
        inner = field(current, "path")
        current = inner if inner is not None else field(current, "name")
        if inner is None:
            return current
    return current


def _module_root(module: str) -> str:
    return module.split("::")[0]


def _expand(node: Node, prefix: str) -> tuple[UseEntry, ...]:
    """Expand one use-tree node through the production that owns its shape."""
    if node.type in COMMENTS:
        return ()
    handler = _HANDLERS.get(node.type)
    return handler(node, prefix) if handler is not None else _expand_path(node, prefix)


def _expand_list(node: Node, prefix: str) -> tuple[UseEntry, ...]:
    return tuple(entry for child in node.named_children for entry in _expand(child, prefix))


def _expand_wildcard(node: Node, prefix: str) -> tuple[UseEntry, ...]:
    module = _join(prefix, _path_text(node))
    return (UseEntry(module, "*", node, wildcard=True),) if module else ()


def _expand_self(node: Node, prefix: str) -> tuple[UseEntry, ...]:
    if not prefix:
        return ()
    return (UseEntry(prefix, prefix.rsplit("::", 1)[-1], node, self_import=True),)


def _expand_path(node: Node, prefix: str) -> tuple[UseEntry, ...]:
    text = _path_text(node)
    if not text:
        return ()
    name = text.rsplit("::", 1)[-1]
    return (UseEntry(_join(prefix, text), name, node, name),)


def _expand_scoped_list(node: Node, prefix: str) -> tuple[UseEntry, ...]:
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
    self_import = path.type == "self"
    module = prefix if self_import else _join(prefix, _path_text(path))
    original = "" if self_import else _path_text(path).rsplit("::", 1)[-1]
    return (
        (UseEntry(module, node_text(alias), alias, original, self_import=self_import),)
        if module
        else ()
    )


def _join(prefix: str, path: str) -> str:
    return f"{prefix}::{path}" if prefix and path else prefix or path


_HANDLERS = {
    "use_list": _expand_list,
    "use_wildcard": _expand_wildcard,
    "scoped_use_list": _expand_scoped_list,
    "use_as_clause": _expand_alias,
    "self": _expand_self,
}
