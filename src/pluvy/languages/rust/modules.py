"""In-file Rust module scopes and the qualified paths that reach their items."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.languages.rust.imports import MODULES, PATHS
from pluvy.parsing.treesitter import field, node_text, walk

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
_TYPE_ITEMS = frozenset({"struct_item", "enum_item", "union_item", "trait_item", "type_item"})


@dataclass(frozen=True)
class ModuleUses:
    """One snapshot's in-file module evidence, resolved once per analysis."""

    unresolved: frozenset[str]
    external: bool


def _module_reachable(node: Node, uses: ModuleUses) -> bool:
    """Report whether a declaration is reached by an in-file path or an external module."""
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
    """Resolve each in-file keyword-rooted path against the file's own module tree."""
    unresolved: set[str] = set()
    for node in walk(root):
        if node.type not in PATHS:
            continue
        segments = _segments(node)
        if len(segments) < 2 or segments[0] not in MODULES:
            continue
        if _target(node, segments) is None:
            unresolved.add(segments[-1])
    return ModuleUses(frozenset(unresolved), _external_module(root))


def _module_rooted(node: Node) -> bool:
    """Report whether a path starts at the crate, the current module or its parent."""
    root = node
    while root.type in PATHS:
        path = field(root, "path")
        if path is None:
            return False
        root = path
    return node_text(root) in MODULES


def _path_target(node: Node) -> Node | None:
    """Resolve a keyword-rooted path to the name node of the declaration it reaches."""
    segments = _segments(node)
    if len(segments) < 2 or segments[0] not in MODULES:
        return None
    return _target(node, segments)


def _type_item_target(path: Node) -> Node | None:
    """Resolve a type path to the type declaration the module it names declares."""
    scope = _type_path_scope(path)
    if scope is None:
        return None
    return next(
        (item for item in _items(scope, _segments(path)[-1]) if item.type in _TYPE_ITEMS), None
    )


def _type_path_scope(path: Node) -> Node | None:
    """Resolve the item list one type path names a declaration in.

    ``crate`` starts at the file, ``super`` at the module around the path and ``self`` at
    the module that contains it; any other first segment names a module that the current
    module declares. A path outside those inline modules reaches no in-file declaration.
    """
    segments = _segments(path)
    if len(segments) < 2:
        return None
    container = _type_container(path, segments)
    if container is None:
        return None
    return field(container, "body") or container


def _type_container(path: Node, segments: tuple[str, ...]) -> Node | None:
    """Resolve the module one type path reaches before its final segment."""
    container = _start_container(path, segments[0])
    names = segments[1:-1] if segments[0] in MODULES else segments[:-1]
    for name in names:
        container = _descend(container, name)
        if container is None:
            return None
    return container


def _target(node: Node, segments: tuple[str, ...]) -> Node | None:
    """Resolve a keyword-rooted path to the name node of the declaration it reaches."""
    targets = _targets(node, segments)
    return targets[0] if targets else None


def _targets(node: Node, segments: tuple[str, ...]) -> tuple[Node, ...]:
    """Resolve every declaration one keyword-rooted path reaches by its last name.

    The type and the value namespace keep separate declarations, so one final segment
    can name two items in the same container.
    """
    container = _path_container(node, segments)
    if container is None:
        return ()
    return tuple(
        name
        for item in _items(container, segments[-1])
        for name in (field(item, "name"),)
        if name is not None
    )


def _path_container(node: Node, segments: tuple[str, ...]) -> Node | None:
    """Resolve the container a keyword-rooted path reaches before its final segment."""
    container = _start_container(node, segments[0])
    if container is None:
        return None
    for name in segments[1:-1]:
        container = _descend(container, name)
        if container is None:
            return None
    return container


def _descend(container: Node | None, name: str) -> Node | None:
    """Descend one path segment, which only a module can continue a path through."""
    if container is None:
        return None
    if name == "super":
        return _parent_container(container)
    return next((item for item in _items(container, name) if item.type == "mod_item"), None)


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
    """Spell a path as its root-to-leaf segment texts."""
    path, name = field(node, "path"), field(node, "name")
    if name is None:
        return ()
    prefix = _segments(path) if path is not None and path.type in PATHS else ()
    if path is not None and path.type not in PATHS:
        prefix = (node_text(path),)
    return (*prefix, node_text(name))


def _items(container: Node, name: str) -> tuple[Node, ...]:
    """Collect every item one container declares under a name, in source order."""
    body = field(container, "body") if container.type == "mod_item" else None
    members = (body or container).named_children
    return tuple(child for child in members if child.type in _ITEMS and _named(child, name))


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
