"""In-file Rust module scopes and the qualified paths that reach their items."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.parsing.treesitter import field, node_text, walk

_KEYWORDS = frozenset({"crate", "self", "super"})
_PATHS = frozenset({"scoped_identifier", "scoped_type_identifier"})
_ITEMS = frozenset(
    {
        "function_item",
        "struct_item",
        "enum_item",
        "trait_item",
        "union_item",
        "type_item",
        "const_item",
        "static_item",
        "mod_item",
    }
)


@dataclass(frozen=True)
class ModuleUses:
    """One snapshot's in-file module evidence, resolved once per analysis."""

    reached: frozenset[int]
    unresolved: frozenset[str]
    external: bool


def _module_reachable(node: Node, uses: ModuleUses) -> bool:
    """Report whether a declaration is reached by an in-file module path or an external module."""
    if uses.external:
        return True
    name = field(node, "name")
    if name is None:
        return False
    return name.id in uses.reached or node_text(name) in uses.unresolved


def _qualified_root(node: Node) -> bool:
    """Report whether an identifier names the crate root of a use or qualified path."""
    parent = node.parent
    if parent is None:
        return False
    if parent.type in _PATHS:
        path = field(parent, "path")
        return path is None or path.id == node.id
    if parent.type == "scoped_use_list":
        return field(parent, "path") == node
    return parent.type == "use_declaration"


def _module_uses(root: Node) -> ModuleUses:
    """Resolve each crate, self or super rooted path against the file's own module tree."""
    reached: set[int] = set()
    unresolved: set[str] = set()
    for node in walk(root):
        if node.type not in _PATHS:
            continue
        segments = _segments(node)
        if len(segments) < 2 or segments[0] not in _KEYWORDS:
            continue
        target = _target(node, segments)
        if target is None:
            unresolved.add(segments[-1])
        else:
            reached.add(target.id)
    return ModuleUses(frozenset(reached), frozenset(unresolved), _external_module(root))


def _target(node: Node, segments: tuple[str, ...]) -> Node | None:
    container = _start_container(node, segments[0])
    for offset, name in enumerate(segments[1:]):
        item = _item(container, name)
        if item is None:
            return None
        if offset == len(segments) - 2:
            return field(item, "name")
        if item.type != "mod_item":
            return None
        container = item
    return None


def _start_container(node: Node, keyword: str) -> Node:
    enclosing = _enclosing_modules(node)
    root = _tree_root(node)
    if keyword == "crate":
        return root
    if keyword == "super":
        return enclosing[1] if len(enclosing) > 1 else root
    return enclosing[0] if enclosing else root


def _segments(node: Node) -> tuple[str, ...]:
    """Spell a path as its root-to-leaf segment texts."""
    path, name = field(node, "path"), field(node, "name")
    if name is None:
        return ()
    prefix = _segments(path) if path is not None and path.type in _PATHS else ()
    if path is not None and path.type not in _PATHS:
        prefix = (node_text(path),)
    return (*prefix, node_text(name))


def _item(container: Node, name: str) -> Node | None:
    return next(
        (
            child
            for child in container.named_children
            if child.type in _ITEMS and _named(child, name)
        ),
        None,
    )


def _named(item: Node, name: str) -> bool:
    declared = field(item, "name")
    return declared is not None and node_text(declared) == name


def _enclosing_modules(node: Node) -> tuple[Node, ...]:
    modules: list[Node] = []
    current = node.parent
    while current is not None:
        if current.type == "mod_item":
            modules.append(current)
        current = current.parent
    return tuple(modules)


def _tree_root(node: Node) -> Node:
    root = node
    while root.parent is not None:
        root = root.parent
    return root


def _external_module(root: Node) -> bool:
    return any(node.type == "mod_item" and field(node, "body") is None for node in walk(root))
