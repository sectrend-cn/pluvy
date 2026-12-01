"""In-file Rust module scopes and the qualified paths that reach their items."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.languages.rust.attributes import _never_enabled
from pluvy.languages.rust.imports import MODULES, PATHS, UseEntry, _expand_use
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
_METHOD_OWNERS = frozenset({"impl_item", "trait_item"})
_ABSOLUTE = ""


@dataclass(frozen=True)
class ModuleUses:
    """One snapshot's in-file module evidence, resolved once per analysis."""

    unresolved: frozenset[str]
    external: bool


@dataclass(frozen=True)
class _ItemBinding:
    """The module one item list binds under a name, and whether it binds it at all.

    A block item list or an inline module can bind a name without the file declaring a
    module for it, so binding and resolution stay separate: a bound name ends the outward
    search even when no module answers for it.
    """

    module: Node | None
    bound: bool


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


def _type_item_target(path: Node, scope: Node) -> Node | None:
    """Resolve a type path to the type declaration the item list it names declares."""
    return next(
        (item for item in _items(scope, _segments(path)[-1]) if item.type in _TYPE_ITEMS), None
    )


def _type_path_scope(path: Node) -> Node | None:
    """Resolve the item list one type path names a declaration in.

    ``crate`` starts at the file, ``super`` at the module around the path and ``self`` at
    the module that contains it; any other first segment names a module in the item lists
    visible at the path, or a module the enclosing module declares. A path outside those
    inline modules reaches no in-file declaration.
    """
    segments = _segments(path)
    if len(segments) < 2:
        return None
    container = _path_container(path, segments)
    if container is None:
        return None
    return field(container, "body") or container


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
    """Resolve the container a path reaches before its final segment."""
    container, first = _path_start(node, segments)
    for name in segments[first:-1]:
        container = _descend(container, name)
        if container is None:
            return None
    return container


def _path_start(node: Node, segments: tuple[str, ...]) -> tuple[Node | None, int]:
    """Resolve the container a path's first segment names, and the segments it accounts for.

    ``crate``, ``self`` and ``super`` keep their own meaning. A leading ``::`` can only name
    an external crate, and a type parameter visible at the use site is not a module at all,
    so neither enters the item list search. Every remaining first segment names a module in
    the item lists the use site can see, so a block-local module or a use alias answers ahead
    of the module that encloses the path.
    """
    keyword = segments[0]
    if keyword in MODULES:
        return _start_container(node, keyword), 1
    if keyword == _ABSOLUTE or _visible_type_parameter(node, keyword):
        return None, 1
    return _use_site_module(node, keyword).module, 1


def _use_site_module(node: Node, name: str) -> _ItemBinding:
    """Resolve a plain first segment to the module the path's own item lists name.

    A block item list, an inline module body and the file each bind the names their items
    use, and a module does not inherit the names of the module that declares it, so the
    innermost item list that binds the name decides it.
    """
    for scope in _module_scopes(node):
        binding = _item_module(scope, name)
        if binding.bound:
            return binding
    return _ItemBinding(None, False)


def _item_module(scope: Node, name: str) -> _ItemBinding:
    """Find the module one item list binds under a name.

    A nested module declares the name itself, while a use declaration binds it to a module
    the file declares, including the ``use path as name`` and ``use path::{self as name}``
    forms. A disabled item binds nothing, and the first active binding decides the name even
    when the file declares no module for it.
    """
    declared = next(
        (
            child
            for child in scope.named_children
            if child.type == "mod_item" and not _never_enabled(child) and _named(child, name)
        ),
        None,
    )
    if declared is not None:
        return _ItemBinding(declared, True)
    for child in scope.named_children:
        if child.type != "use_declaration" or _never_enabled(child):
            continue
        entries = _bound_entries(child, name)
        if entries:
            return _ItemBinding(_use_module(child, entries), True)
    return _ItemBinding(None, False)


def _bound_entries(declaration: Node, name: str) -> tuple[UseEntry, ...]:
    """Collect the entries of a use declaration that bind one name, excluding globs."""
    argument = field(declaration, "argument")
    if argument is None:
        return ()
    return tuple(
        entry for entry in _expand_use(argument) if not entry.wildcard and entry.name == name
    )


def _use_module(declaration: Node, entries: tuple[UseEntry, ...]) -> Node | None:
    """Resolve the in-file module one use declaration's bindings name, if any is one.

    One final segment can name a module and a value item of the same name, so every target
    is inspected and only the item a module owns answers. A bare ``crate``, ``self`` or
    ``super`` names a whole module scope instead of an item inside one.
    """
    for entry in entries:
        segments = tuple(entry.module.split("::"))
        if len(segments) == 1 and segments[0] in MODULES:
            return _start_container(declaration, segments[0])
        if segments[0] not in MODULES:
            continue
        module = _module_owner(_targets(declaration, segments))
        if module is not None:
            return module
    return None


def _module_owner(targets: tuple[Node, ...]) -> Node | None:
    """Return the module one path's target list names, if it names one at all."""
    for target in targets:
        parent = target.parent
        if parent is not None and parent.type == "mod_item":
            return parent
    return None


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


def _visible_type_parameter(node: Node, name: str) -> bool:
    """Report whether a name is a type parameter visible where the path is written.

    A function's own parameters are visible in its signature and body but a nested
    function declares its own, while a method also sees the parameters of the impl or trait
    that declares it. A struct, enum, union, type alias, impl or trait body sees only its
    own parameters, and a module boundary hides everything the enclosing item declared.
    """
    current = node.parent
    while current is not None:
        if current.type == "function_item":
            if _declares_type_parameter(current, name):
                return True
            if not _method_owner(current):
                return False
        elif current.type in _TYPE_ITEMS | {"impl_item"}:
            return _declares_type_parameter(current, name)
        elif current.type in {"mod_item", "source_file"}:
            return False
        current = current.parent
    return False


def _method_owner(node: Node) -> bool:
    """Report a function declared directly in an impl or trait body."""
    declarations = node.parent
    owner = declarations.parent if declarations is not None else None
    return (
        declarations is not None
        and declarations.type == "declaration_list"
        and owner is not None
        and owner.type in _METHOD_OWNERS
    )


def _declares_type_parameter(item: Node, name: str) -> bool:
    """Report an item whose own type parameters declare a name."""
    parameters = field(item, "type_parameters")
    if parameters is None:
        return False
    return any(
        child.type == "type_parameter" and _named(child, name)
        for child in parameters.named_children
    )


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
    """Collect every active item one container declares under a name, in source order.

    A ``cfg(any())`` item is removed from the file wherever it is written, so it neither
    continues a path nor answers for the name a path ends with.
    """
    body = field(container, "body") if container.type == "mod_item" else None
    members = (body or container).named_children
    return tuple(
        child
        for child in members
        if child.type in _ITEMS and _named(child, name) and not _never_enabled(child)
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
