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
_ABSOLUTE = ""


@dataclass(frozen=True)
class ModuleUses:
    """One snapshot's in-file module evidence, resolved once per analysis."""

    unresolved: frozenset[str]
    external: bool


@dataclass(frozen=True)
class ResolvedScope:
    """A qualified path whose container is an item list this file declares."""

    container: Node


@dataclass(frozen=True)
class StoppedScope:
    """A type path this file cannot confirm through its own inline modules."""


type PathScope = ResolvedScope | StoppedScope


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
    keeps the same-named declarations of the file reachable.
    """
    unresolved: set[str] = set()
    for node in walk(root):
        if node.type not in PATHS:
            continue
        segments = _segments(node)
        if len(segments) < 2 or segments[0] not in MODULES:
            continue
        if not _targets(node, segments):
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
    return _target(node, _segments(node))


def _target(node: Node, segments: tuple[str, ...]) -> Node | None:
    """Resolve a keyword-rooted path to the name node of the declaration it reaches."""
    targets = _targets(node, segments)
    return targets[0] if targets else None


def _targets(node: Node, segments: tuple[str, ...]) -> tuple[Node, ...]:
    """Resolve every declaration one keyword-rooted path reaches by its last name.

    The type and the value namespace keep separate declarations, so one final segment can
    name two items in the same container. A path this file cannot confirm through its own
    inline modules reaches no item at all.
    """
    container = _container(node, segments)
    if container is None:
        return ()
    return tuple(
        name
        for item in _items(container, segments[-1])
        for name in (field(item, "name"),)
        if name is not None
    )


def _type_path_scope(path: Node) -> PathScope:
    """Resolve the item list one keyword-rooted type path names a declaration in.

    ``crate`` starts at the file, ``super`` at the module around the path and ``self`` at
    the module that contains it. Every middle segment must name an inline module this file
    declares; any other path stays unknown, so no container confirms it.
    """
    container = _container(path, _segments(path))
    return ResolvedScope(container) if container is not None else StoppedScope()


def _type_item_target(path: Node, scope: Node) -> Node | None:
    """Resolve a type path to the type declaration the item list it names declares."""
    return next(
        (item for item in _items(scope, _segments(path)[-1]) if item.type in _TYPE_ITEMS), None
    )


def _container(node: Node, segments: tuple[str, ...]) -> Node | None:
    """Resolve the item list a keyword-rooted path reaches before its last segment.

    A missing middle segment leaves the path unknown, so no caller reads its last name as a
    declaration of the file.
    """
    if len(segments) < 2 or segments[0] not in MODULES:
        return None
    start = _start_container(node, segments[0])
    return _descend_all(start, segments[1:-1]) if start is not None else None


def _descend_all(container: Node, names: tuple[str, ...]) -> Node | None:
    """Descend the middle segments of a path through the inline modules this file declares."""
    for name in names:
        descended = _descend(container, name)
        if descended is None:
            return None
        container = descended
    return container


def _descend(container: Node, name: str) -> Node | None:
    """Descend one path segment, which only a module can continue a path through."""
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


def _items(container: Node, name: str) -> tuple[Node, ...]:
    """Collect every item one container declares under a name, in source order."""
    return tuple(
        child for child in _members(container) if child.type in _ITEMS and _named(child, name)
    )


def _named(item: Node, name: str) -> bool:
    declared = field(item, "name")
    return declared is not None and node_text(declared) == name


def _members(container: Node) -> tuple[Node, ...]:
    """Collect the children of the item list one container declares its items in."""
    return tuple(_item_list_node(container).named_children)


def _item_list_node(container: Node) -> Node:
    """Return the item list one container declares its items in."""
    body = field(container, "body") if container.type == "mod_item" else None
    return body or container


def _module_scopes(node: Node) -> tuple[Node, ...]:
    """Collect the item lists that can declare a visible name, innermost first.

    A Rust module does not inherit the names of the module that declares it, so the walk
    ends at the innermost module boundary. A block keeps looking outward.
    """
    scopes: list[Node] = []
    current: Node | None = node
    while current is not None:
        if current.type in {"block", "source_file"}:
            scopes.append(current)
        elif current.type == "declaration_list" and _module_body(current):
            scopes.append(current)
            return tuple(scopes)
        current = current.parent
    return tuple(scopes)


def _module_body(node: Node) -> bool:
    """Report the item list an inline module declares its own scope with."""
    return node.parent is not None and node.parent.type == "mod_item"


def _declares_type_parameter(item: Node, name: str) -> bool:
    """Report an item whose own type parameters declare a name."""
    parameters = field(item, "type_parameters")
    if parameters is None:
        return False
    return any(
        child.type == "type_parameter" and _named(child, name)
        for child in parameters.named_children
    )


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
