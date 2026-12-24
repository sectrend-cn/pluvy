"""In-file Rust module scopes and the qualified paths that reach their items."""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from tree_sitter import Node

from pluvy.languages.rust.imports import MODULES, PATHS
from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.index import SemanticIndex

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
_MODULE_OWNERS = frozenset({"mod_item", "impl_item", "trait_item"})
_ABSOLUTE = ""


class RustModuleItems:
    """Index each module container's named items once for a snapshot."""

    def __init__(self) -> None:
        self._tables: dict[int, dict[str, tuple[Node, ...]]] = {}

    def named(self, container: Node, name: str) -> tuple[Node, ...]:
        """Return every item one container declares under a name, in source order."""
        key = container.id
        table = self._tables.get(key)
        if table is None:
            table = self._build_index(container)
            self._tables[key] = table
        return table.get(name, ())

    def _build_index(self, container: Node) -> dict[str, tuple[Node, ...]]:
        grouped: dict[str, list[Node]] = {}
        for child in _members(container):
            if child.type not in _ITEMS:
                continue
            declared = field(child, "name")
            if declared is not None:
                grouped.setdefault(node_text(declared), []).append(child)
        return {name: tuple(items) for name, items in grouped.items()}


@runtime_checkable
class ModuleItemsOwner(Protocol):
    """Expose the per-snapshot module item index of one syntax adapter."""

    def module_items(self, root: Node) -> RustModuleItems: ...


def _module_items(index: SemanticIndex) -> RustModuleItems:
    """Reuse the session's module item index, or build one for a foreign syntax adapter."""
    syntax = index.syntax
    if isinstance(syntax, ModuleItemsOwner):
        return syntax.module_items(index.context.root)
    return RustModuleItems()


@dataclass(frozen=True)
class ModuleUses:
    """One snapshot's in-file module evidence, resolved once per analysis."""

    unresolved: frozenset[str]
    external: bool
    items: RustModuleItems


def _module_uses_for(cache: dict[int, ModuleUses], root: Node) -> ModuleUses:
    """Reuse or create one snapshot's module evidence in the session cache."""
    if root.id not in cache:
        cache[root.id] = _module_uses(root)
    return cache[root.id]


def _module_reachable(node: Node, uses: ModuleUses) -> bool:
    """Report whether a declaration is reached by an in-file path or an external module.

    A name no in-file path reaches stays reachable for the whole file, so an unresolved
    path keeps every same-named declaration from being reported.
    """
    if uses.external and _module_level(node):
        return True
    name = field(node, "name")
    return name is not None and node_text(name) in uses.unresolved


def _module_level(node: Node) -> bool:
    """Report a declaration owned directly by the file, a module or an impl body."""
    current = node.parent
    while current is not None:
        if current.type == "source_file":
            return True
        if current.type == "declaration_list":
            owner = current.parent
            return owner is not None and owner.type in _MODULE_OWNERS | {"source_file"}
        if current.type in {"block", "closure_expression", "function_item"}:
            return False
        current = current.parent
    return False


def _module_uses(root: Node) -> ModuleUses:
    """Keep the last name of every keyword-rooted path this file cannot confirm.

    Only a ``crate``, ``self`` or ``super`` root whose middle segments name inline modules of
    this file reaches a declaration. Every other path stays unknown, so its last segment
    keeps the same-named declarations of the file reachable. A path spelled as a macro name
    names a macro instead of a value, so it keeps no declaration reachable.
    """
    items = RustModuleItems()
    unresolved: set[str] = set()
    for node in walk(root):
        if node.type not in PATHS or _names_a_macro(node):
            continue
        segments = _segments(node)
        if len(segments) < 2 or segments[0] not in MODULES:
            continue
        if not _targets(node, segments, items):
            unresolved.add(segments[-1])
    return ModuleUses(frozenset(unresolved), _external_module(root), items)


def _names_a_macro(node: Node) -> bool:
    """Report a path spelled inside the macro name of an invocation.

    A macro name lives in the macro namespace, so a qualified spelling such as
    ``crate::work::work!()`` neither reaches nor keeps reachable a same-named item. That
    holds for every segment of the qualified name, while the arguments stay a token tree
    whose identifiers keep their reads.
    """
    outer = node
    parent = node.parent
    while parent is not None and parent.type in PATHS and field(parent, "path") == outer:
        outer, parent = parent, parent.parent
    return (
        parent is not None and parent.type == "macro_invocation" and field(parent, "macro") == outer
    )


def _module_rooted(node: Node) -> bool:
    """Report whether a path starts at the crate, the current module or its parent."""
    root = node
    while root.type in PATHS:
        path = field(root, "path")
        if path is None:
            return False
        root = path
    return node_text(root) in MODULES


def _path_target(node: Node, items: RustModuleItems) -> Node | None:
    """Resolve a keyword-rooted path to the name node of the declaration it reaches."""
    return _target(node, _segments(node), items)


def _target(node: Node, segments: tuple[str, ...], items: RustModuleItems) -> Node | None:
    """Resolve a keyword-rooted path to the name node of the declaration it reaches."""
    targets = _targets(node, segments, items)
    return targets[0] if targets else None


def _targets(node: Node, segments: tuple[str, ...], items: RustModuleItems) -> tuple[Node, ...]:
    """Resolve every declaration one keyword-rooted path reaches by its last name.

    The type and the value namespace keep separate declarations, so one final segment can
    name two items in the same container. A path this file cannot confirm through its own
    inline modules reaches no item at all.
    """
    container = _container(node, segments, items)
    if container is None:
        return ()
    return tuple(
        name
        for item in items.named(container, segments[-1])
        for name in (field(item, "name"),)
        if name is not None
    )


def _container(node: Node, segments: tuple[str, ...], items: RustModuleItems) -> Node | None:
    """Resolve the item list a keyword-rooted path reaches before its last segment.

    A missing middle segment leaves the path unknown, so no caller reads its last name as a
    declaration of the file.
    """
    if len(segments) < 2 or segments[0] not in MODULES:
        return None
    start = _start_container(node, segments[0])
    return _descend_all(start, segments[1:-1], items) if start is not None else None


def _descend_all(container: Node, names: tuple[str, ...], items: RustModuleItems) -> Node | None:
    """Descend the middle segments of a path through the inline modules this file declares."""
    for name in names:
        descended = _descend(container, name, items)
        if descended is None:
            return None
        container = descended
    return container


def _descend(container: Node, name: str, items: RustModuleItems) -> Node | None:
    """Descend one path segment, which only a module can continue a path through."""
    if name == "super":
        return _parent_container(container)
    return next((item for item in items.named(container, name) if item.type == "mod_item"), None)


def _start_container(node: Node, keyword: str) -> Node | None:
    enclosing = _enclosing_modules(node)
    if keyword == "crate":
        return _tree_root(node)
    if keyword == "super":
        if not enclosing:
            return None
        return enclosing[1] if len(enclosing) > 1 else _tree_root(node)
    return enclosing[0] if enclosing else _tree_root(node)


def _parent_container(container: Node) -> Node | None:
    """Return the enclosing module scope; the file root has no parent module."""
    if container.parent is None:
        return None
    enclosing = _enclosing_modules(container)
    return enclosing[0] if enclosing else _tree_root(container)


def _segments(node: Node) -> tuple[str, ...]:
    """Spell a path as its root-to-leaf segment texts.

    A path written with a leading ``::`` has no inner path node, so its first segment stays
    unnamed and marks the path as starting outside the file.
    """
    path, name = field(node, "path"), field(node, "name")
    if name is None:
        return ()
    if path is None and node.type in PATHS:
        return (_ABSOLUTE, node_text(name))
    prefix = _segments(path) if path is not None and path.type in PATHS else ()
    if path is not None and path.type not in PATHS:
        prefix = (node_text(path),)
    return (*prefix, node_text(name))


def _members(container: Node) -> tuple[Node, ...]:
    """Collect the children of the item list one container declares its items in."""
    return tuple(_item_list_node(container).named_children)


def _item_list_node(container: Node) -> Node:
    """Return the item list one container declares its items in."""
    body = field(container, "body") if container.type == "mod_item" else None
    return body or container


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
