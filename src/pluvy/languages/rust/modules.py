"""In-file Rust module scopes and the qualified paths that reach their items."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.languages.rust.attributes import _never_enabled
from pluvy.languages.rust.imports import (
    MODULES,
    PATHS,
    UseEntry,
    _expand_use,
    _extern_entries,
    _item_absolute,
)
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
_PARAMETER_OWNERS = _TYPE_ITEMS | {"impl_item", "function_item"}
_VALUE_ITEMS = frozenset({"function_item", "const_item", "static_item", "macro_definition"})
_NAMED_ROOTS = frozenset({"identifier", "type_identifier", "crate", "self", "super"})
_ABSOLUTE = ""
_GLOB_SEGMENT = "*"


@dataclass(frozen=True)
class ModuleUses:
    """One snapshot's in-file module evidence, resolved once per analysis."""

    unresolved: frozenset[str]
    external: bool
    confined: frozenset[tuple[int, str]]


@dataclass(frozen=True)
class ResolvedScope:
    """A qualified path whose container is an item list this file declares."""

    container: Node


@dataclass(frozen=True)
class StoppedScope:
    """A qualified path the file owns but no in-file declaration confirms."""


@dataclass(frozen=True)
class ExternalScope:
    """A qualified path whose first segment leaves the file."""


type PathScope = ResolvedScope | StoppedScope | ExternalScope


@dataclass(frozen=True)
class UseBinding:
    """One type-namespace binding a use declaration makes, and what it imports.

    ``crate_item`` reports a binding an ``extern crate`` declaration or an absolute alias of
    this file's own crate names, so an active glob in an inner item list may bind ahead of
    it while the file never expands the glob.
    """

    scope: PathScope
    crate_item: bool


def _module_reachable(node: Node, uses: ModuleUses) -> bool:
    """Report whether a declaration is reached by an in-file path or an external module.

    A path whose container the file does not confirm keeps its final name reachable across
    the whole file, while a path whose container this file confirms but whose terminal it
    does not confines the name to that item list, or to the glob targets that declare it
    visibly to the container when the container imports a glob, and to the whole file when
    no such target does; an explicit import of the name in that container keeps the name
    confined to the container instead.
    """
    if uses.external and _module_level(node):
        return True
    name = field(node, "name")
    if name is None:
        return False
    text = node_text(name)
    return text in uses.unresolved or _confined_name(node, text, uses)


def _confined_name(node: Node, name: str, uses: ModuleUses) -> bool:
    """Report a declaration of the item list a path confirmed before an unconfirmed terminal."""
    return node.parent is not None and (node.parent.id, name) in uses.confined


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
    """Resolve each in-file keyword-rooted path against the file's own module tree.

    A path written inside a ``cfg(any())`` item is removed from the file with it, so it
    neither reaches a declaration nor keeps a same-named live one reachable. A path whose
    container this file confirms but whose terminal it does not confines the terminal to
    that container instead of keeping every same-named declaration of the file alive; a
    container that imports a glob re-exports the declarations its target makes visible to
    it, so the terminal stays confined to the targets that declare it that way and stays
    reachable across the whole file when no target does.
    """
    unresolved: set[str] = set()
    confined: set[tuple[int, str]] = set()
    for node in walk(root):
        if node.type not in PATHS or _removed(node):
            continue
        segments = _segments(node)
        if len(segments) < 2 or segments[0] not in MODULES:
            continue
        scope = _path_container(node, segments)
        if not isinstance(scope, ResolvedScope):
            unresolved.add(segments[-1])
        elif not _items(scope.container, segments[-1]):
            _confine_terminal(scope.container, segments[-1], unresolved, confined)
    return ModuleUses(frozenset(unresolved), _external_module(root), frozenset(confined))


def _confine_terminal(
    container: Node, name: str, unresolved: set[str], confined: set[tuple[int, str]]
) -> None:
    """Record where a terminal its confirmed container does not declare stays reachable.

    A container that names the terminal in an explicit import answers with that import ahead
    of its globs, and a container without an active glob keeps the name itself, so both
    confine the terminal to that item list. Otherwise the container's globs re-export the
    declarations of their own targets, and the file never expands one, so the terminal
    belongs to every target that declares it visibly to the container. When no target does,
    a container whose globs all leave the file confines the name, because they import no
    in-file declaration, while an unconfirmed target keeps the name reachable across the
    whole file.
    """
    if not _imports_glob(container) or _explicit_value_binding(container, name):
        confined.add((_item_list_node(container).id, name))
        return
    targets = _glob_targets(container, name)
    if targets:
        for target in targets:
            confined.add((_item_list_node(target).id, name))
    elif _globs_leave_file(container):
        confined.add((_item_list_node(container).id, name))
    else:
        unresolved.add(name)


def _globs_leave_file(container: Node) -> bool:
    """Report a container whose every active glob imports from outside the file."""
    scopes = tuple(
        _glob_scope(declaration, entry)
        for declaration in _active_use_declarations(container)
        for entry in _use_entries(declaration)
        if entry.wildcard
    )
    return bool(scopes) and all(isinstance(scope, ExternalScope) for scope in scopes)


def _glob_targets(container: Node, name: str) -> tuple[Node, ...]:
    """Collect the item lists a container's active globs re-export a name from."""
    return tuple(
        target
        for declaration in _active_use_declarations(container)
        for entry in _use_entries(declaration)
        if entry.wildcard
        for target in (_glob_container(declaration, entry),)
        if target is not None and _glob_visible(target, container, name)
    )


def _glob_visible(target: Node, container: Node, name: str) -> bool:
    """Report a glob target that declares a name its importing container can re-export.

    A glob imports the target's items carrying a visibility modifier, and every item when
    the importing item list sits inside the target. A finer ``pub(self)`` or ``pub(in
    path)`` restriction is not read, so such an item counts as visible.
    """
    items = _items(target, name)
    if _inside_item_list(container, target):
        return bool(items)
    return any(child.type == "visibility_modifier" for item in items for child in item.children)


def _inside_item_list(container: Node, target: Node) -> bool:
    """Report an item list nested inside another one."""
    enclosing = _item_list_node(target).id
    current: Node | None = _item_list_node(container)
    while current is not None:
        if current.id == enclosing:
            return True
        current = current.parent
    return False


def _glob_scope(declaration: Node, entry: UseEntry) -> PathScope:
    """Classify where one glob import re-exports its items from.

    The expanded module identity carries no leading ``::``, so the absolute marker of the
    use item itself decides whether the first segment names an external crate.
    """
    absolute = (_ABSOLUTE,) if _item_absolute(entry.node) else ()
    return _path_container(declaration, (*absolute, *entry.module.split("::"), _GLOB_SEGMENT))


def _glob_container(declaration: Node, entry: UseEntry) -> Node | None:
    """Resolve one glob import to the in-file item list it re-exports its items from."""
    scope = _glob_scope(declaration, entry)
    return scope.container if isinstance(scope, ResolvedScope) else None


def _removed(node: Node) -> bool:
    """Report a node that a ``cfg(any())`` ancestor removes from the file."""
    current: Node | None = node
    while current is not None:
        if _never_enabled(current):
            return True
        current = current.parent
    return False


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


def _type_path_scope(path: Node) -> PathScope:
    """Resolve the item list one type path names a declaration in.

    ``crate`` starts at the file, ``super`` at the module around the path and ``self`` at
    the module that contains it; any other first segment names a module in the scopes the
    path can see, or a module the enclosing module declares. A path whose first segment is
    a type parameter, or a qualified or generic type rather than a name, is owned by the
    file without a declaration to confirm it, and a path outside those inline modules
    leaves the file.
    """
    segments = _segments(path)
    if len(segments) < 2:
        return ExternalScope()
    if not _named_root(path):
        return StoppedScope()
    scope = _path_container(path, segments)
    if isinstance(scope, ResolvedScope):
        return ResolvedScope(field(scope.container, "body") or scope.container)
    return scope


def _named_root(path: Node) -> bool:
    """Report a path whose first segment is a name rather than a qualified or generic type."""
    root = path
    while root.type in PATHS:
        inner = field(root, "path")
        if inner is None:
            return True
        root = inner
    return root.type in _NAMED_ROOTS


def _target(node: Node, segments: tuple[str, ...]) -> Node | None:
    """Resolve a keyword-rooted path to the name node of the declaration it reaches."""
    targets = _targets(node, segments)
    return targets[0] if targets else None


def _targets(node: Node, segments: tuple[str, ...]) -> tuple[Node, ...]:
    """Resolve every declaration one keyword-rooted path reaches by its last name.

    The type and the value namespace keep separate declarations, so one final segment
    can name two items in the same container. A path that leaves the file, or that the
    file owns without a declaration to confirm it, reaches no item at all.
    """
    scope = _path_container(node, segments)
    if not isinstance(scope, ResolvedScope):
        return ()
    return tuple(
        name
        for item in _items(scope.container, segments[-1])
        for name in (field(item, "name"),)
        if name is not None
    )


def _path_container(node: Node, segments: tuple[str, ...]) -> PathScope:
    """Resolve the container a path reaches before its final segment.

    A middle segment no in-file module answers for leaves the path owned by the file but
    unconfirmed, so the caller never reads it as a declaration of its own.
    """
    scope, first = _path_start(node, segments)
    return _descend_all(scope, segments, first)


def _descend_all(scope: PathScope, segments: tuple[str, ...], first: int) -> PathScope:
    """Descend the middle segments of a path from an already classified start."""
    for name in segments[first:-1]:
        if not isinstance(scope, ResolvedScope):
            return scope
        container = _descend(scope.container, name)
        scope = ResolvedScope(container) if container is not None else StoppedScope()
    return scope


def _path_start(node: Node, segments: tuple[str, ...]) -> tuple[PathScope, int]:
    """Classify a path's first segment, and count the segments it accounts for.

    ``crate``, ``self`` and ``super`` keep their own meaning, while a leading ``::`` either
    names this same crate through the alias its root declares for it or leaves the file.
    Every remaining first segment names a module in the item lists and the type parameters
    the path can see, innermost first, so a block-local module or a use alias answers ahead
    of the module that encloses the path.
    """
    keyword = segments[0]
    if keyword in MODULES:
        return _keyword_scope(node, keyword), 1
    if keyword == _ABSOLUTE:
        return _absolute_start(node, segments)
    return _first_segment(node, keyword), 1


def _keyword_scope(node: Node, keyword: str) -> PathScope:
    """Resolve ``crate``, ``self`` or ``super`` to the module scope it names."""
    container = _start_container(node, keyword)
    return ResolvedScope(container) if container is not None else StoppedScope()


def _absolute_start(node: Node, segments: tuple[str, ...]) -> tuple[PathScope, int]:
    """Resolve a leading ``::`` through the file's own crate alias, or leave the file."""
    root = _tree_root(node)
    if len(segments) > 2 and segments[1] in _self_crate_names(root):
        return ResolvedScope(root), 2
    return ExternalScope(), 1


def _self_crate_names(root: Node) -> frozenset[str]:
    """Collect the names an active root ``extern crate self as name`` gives the crate."""
    return frozenset(
        entry.name
        for child in root.named_children
        if child.type == "extern_crate_declaration" and not _never_enabled(child)
        for entry in _extern_entries(child)
        if entry.module == "self"
    )


def _first_segment(node: Node, name: str) -> PathScope:
    """Resolve a plain first segment innermost first, across item lists and parameters.

    An explicit import that binds the name only as a value, together with an active glob
    anywhere along the same outward search, leaves the name's type source unknown because
    the file never expands a glob, so the path stops instead of naming a module of an outer
    scope. A glob alone keeps the search going, unless an outer item list binds the name
    through ``extern crate`` or through an explicitly absolute use of this file's own crate
    name: both name a crate item the glob may bind ahead of, so the path stops there too.
    An explicitly absolute use whose root is not this file's crate leaves the file, but it
    still counts as an explicit import of the name, so an active glob anywhere along the
    same outward search stops the search even without an outer binding; that stop is
    approved. An outer item list that binds the name makes the type source unknown instead,
    while a type parameter of an outer item is not a competing binding: the path keeps the
    external reading and its final-segment fallback, which stays a known limit.
    """
    values = False
    globs = False
    leaving: ExternalScope | None = None
    for scope in _segment_scopes(node):
        binding = _scope_binding(scope, name, globs)
        leaving, decision = _binding_decision(scope, name, binding, leaving)
        if decision is not None:
            return decision
        values, globs, settled = _value_glob_search(scope, name, values, globs)
        if settled:
            return StoppedScope()
    return leaving if leaving is not None else ExternalScope()


def _binding_decision(
    scope: Node, name: str, binding: PathScope | None, leaving: ExternalScope | None
) -> tuple[ExternalScope | None, PathScope | None]:
    """Decide what one scope's binding does to an outward search for a first segment.

    An explicitly absolute external use leaves the file but keeps the search going, because
    an outer item list may bind the name as well. A binding an outer item list adds then
    makes the type source unknown, while a type parameter of an outer item is not a
    competing binding, so the path keeps the external reading. Any binding found with no such
    use ahead of it answers for the name.
    """
    if isinstance(binding, ExternalScope) and _absolute_external(scope, name):
        return binding, None
    if binding is not None and leaving is None:
        return leaving, binding
    if binding is not None and _item_list(scope):
        return leaving, StoppedScope()
    return leaving, None


def _value_glob_search(
    scope: Node, name: str, values: bool, globs: bool
) -> tuple[bool, bool, bool]:
    """Report the value-only import and the active glob one scope adds, and whether it stops.

    An explicit import that binds the name only as a value leaves the type namespace to an
    active glob the path can see, and the file never expands a glob.
    """
    if not _item_list(scope):
        return values, globs, False
    values = values or _explicit_value_binding(scope, name)
    globs = globs or _imports_glob(scope)
    return values, globs, values and globs


def _absolute_external(scope: Node, name: str) -> bool:
    """Report a name an item list binds only through an explicitly absolute external use.

    ``use ::vendor::item as name`` leaves the file, but the namespace the imported item
    occupies stays unknown: a module answers the type path, while a function, constant or
    static of that name leaves the path to an outer binding. An absolute use of one of this
    file's own crate names is not external, because the file then confirms the item.
    """
    roots = _self_crate_names(_tree_root(scope))
    return any(
        not entry.wildcard
        and entry.name == name
        and _item_absolute(entry.node)
        and entry.module.split("::")[0] not in roots
        for declaration in _active_use_declarations(scope)
        for entry in _use_entries(declaration)
    )


def _explicit_value_binding(scope: Node, name: str) -> bool:
    """Report an item list whose explicit imports name a name.

    Such an import may bind the value namespace alone, so a type path cannot take it as a
    type source, while it still answers ahead of a glob of the same item list. An
    explicitly absolute external use counts too, because the file cannot tell which
    namespace the imported item occupies.
    """
    return any(
        not entry.wildcard and entry.name == name
        for declaration in _active_use_declarations(scope)
        for entry in _use_entries(declaration)
    )


def _imports_glob(scope: Node) -> bool:
    """Report an item list whose active glob imports may bind any name."""
    return any(
        entry.wildcard
        for declaration in _active_use_declarations(scope)
        for entry in _use_entries(declaration)
    )


def _scope_binding(scope: Node, name: str, shadowed: bool) -> PathScope | None:
    """Decide what one scope says about a name, or ``None`` to keep searching outward.

    ``shadowed`` reports an active glob in an inner item list the path already met.
    """
    if scope.type not in _PARAMETER_OWNERS:
        return _item_binding(scope, name, shadowed)
    return StoppedScope() if _declares_type_parameter(scope, name) else None


def _segment_scopes(node: Node) -> tuple[Node, ...]:
    """Collect the scopes a plain first segment is looked up in, innermost first.

    A block item list is the anonymous module of that block, and a block sits inside the
    type parameters of the item that owns it, so a block binding answers before those
    parameters. A function's own parameters are visible in its signature and body but a
    nested function declares its own, while a method also sees the parameters of the impl
    or trait that declares it. A struct, enum, union, type alias, impl or trait body sees
    only its own parameters, and a module boundary hides everything the enclosing item
    declared.
    """
    scopes: list[Node] = []
    parameters = True
    current = node.parent
    while current is not None:
        if _module_body_list(current):
            return (*scopes, current)
        if _item_list(current):
            scopes.append(current)
        elif parameters and current.type in _PARAMETER_OWNERS:
            scopes.append(current)
            parameters = _keeps_parameters(current)
        current = current.parent
    return tuple(scopes)


def _item_list(node: Node) -> bool:
    """Report a node whose named children are items of a scope a name can be declared in."""
    return node.type in {"block", "source_file"} or _module_body_list(node)


def _module_body_list(node: Node) -> bool:
    """Report the item list of a module, which is also where an outward search ends."""
    return node.type == "source_file" or (node.type == "declaration_list" and _module_body(node))


def _keeps_parameters(item: Node) -> bool:
    """Report an item whose enclosing type parameters stay visible inside it."""
    return item.type == "function_item" and _method_owner(item)


def _item_binding(scope: Node, name: str, shadowed: bool) -> PathScope | None:
    """Decide what one item list binds a name to in the type namespace, if it binds it.

    A module the list declares answers first, then an active ``extern crate self as name``
    declaration of the same item list, a block's included, names the crate root. A use
    declaration decides the name when it reaches the type namespace. ``shadowed`` reports
    an active glob in an inner item list, which may bind ahead of either crate-root source
    while the file never expands it, so the name stops without a confirmed type source.
    """
    declared = _declared_module(scope, name)
    if declared is not None:
        return ResolvedScope(declared)
    if _binds_crate_root(scope, name):
        return StoppedScope() if shadowed else ResolvedScope(_tree_root(scope))
    return _strongest(_use_bindings(scope, name), shadowed)


def _binds_crate_root(scope: Node, name: str) -> bool:
    """Report an item list whose active ``extern crate self as name`` names the crate root."""
    return any(
        child.type == "extern_crate_declaration"
        and not _never_enabled(child)
        and _self_crate_binding(child, name)
        for child in _members(scope)
    )


def _self_crate_binding(item: Node, name: str) -> bool:
    """Report one extern crate declaration that binds a name to this same crate."""
    return any(entry.module == "self" and entry.name == name for entry in _extern_entries(item))


def _declared_module(scope: Node, name: str) -> Node | None:
    """Return the module one item list declares under a name."""
    return next(
        (
            child
            for child in scope.named_children
            if child.type == "mod_item" and not _never_enabled(child) and _named(child, name)
        ),
        None,
    )


def _use_bindings(scope: Node, name: str) -> tuple[UseBinding, ...]:
    """Classify every active use binding of a name; value-only bindings drop out."""
    bindings: list[UseBinding] = []
    for child in scope.named_children:
        if child.type != "use_declaration" or _never_enabled(child):
            continue
        for entry in _bound_entries(child, name):
            binding = _use_binding(child, entry)
            if binding is not None:
                bindings.append(binding)
    return tuple(bindings)


def _strongest(bindings: tuple[UseBinding, ...], shadowed: bool) -> PathScope | None:
    """Pick the type-namespace binding one item list makes.

    Rust allows one type-namespace binding per name and item list, so a confirmed module
    decides; otherwise an unconfirmed in-file binding stops ahead of an external one. An
    active glob in an inner item list may bind ahead of a use that imports a crate item,
    and the file never expands a glob, so ``shadowed`` stops such a name without a
    confirmed type source.
    """
    for kind in (ResolvedScope, StoppedScope, ExternalScope):
        found = next((binding for binding in bindings if isinstance(binding.scope, kind)), None)
        if found is not None:
            return StoppedScope() if shadowed and found.crate_item else found.scope
    return None


def _use_binding(declaration: Node, entry: UseEntry) -> UseBinding | None:
    """Classify one use binding, keeping a value-only binding out of the type namespace.

    A ``use`` written with a leading ``::`` leaves the file unless the file's root declares
    that name for its own crate, where the alias names the crate root. A relative path
    names a module only through the scope that writes it, so it is owned by the file
    without an in-file module the file confirms; the file never resolves it. A
    keyword-rooted path follows the same item lists the type path itself would. A binding
    that imports a crate item is marked, because an inner glob may bind ahead of it.
    """
    segments = tuple(entry.module.split("::"))
    if _item_absolute(entry.node):
        return _absolute_binding(declaration, segments)
    if segments[0] not in MODULES:
        bound = StoppedScope() if _relative_module(declaration, segments[0]) else ExternalScope()
        return UseBinding(bound, False)
    if len(segments) == 1:
        return UseBinding(_keyword_scope(declaration, segments[0]), False)
    scope = _path_container(declaration, segments)
    if not isinstance(scope, ResolvedScope):
        return UseBinding(StoppedScope(), False)
    return _target_binding(scope.container, segments[-1])


def _absolute_binding(declaration: Node, segments: tuple[str, ...]) -> UseBinding | None:
    """Resolve an explicitly absolute use binding through the crate alias its root declares.

    ``::X`` names the external crate ``X`` unless the file's root binds ``X`` to this same
    crate, and only then does the binding stay inside the file at the crate root. The
    whole-root alias of this file's own crate imports a crate item, and so does a path that
    ends at an ``extern crate`` declaration; a path that descends to a module names that
    module without importing an item, and an external path binds nothing the file confirms.
    """
    root = _tree_root(declaration)
    if not segments or segments[0] not in _self_crate_names(root):
        return UseBinding(ExternalScope(), False)
    if len(segments) == 1:
        return UseBinding(ResolvedScope(root), True)
    scope = _descend_all(ResolvedScope(root), segments, 1)
    if not isinstance(scope, ResolvedScope):
        return UseBinding(StoppedScope(), True)
    return _target_binding(scope.container, segments[-1])


def _target_binding(container: Node, name: str) -> UseBinding | None:
    """Classify what a confirmed container binds under a name in the type namespace.

    A module continues a path and an ``extern crate`` declaration binds a type of its own,
    which a use imports as a crate item. Items of the value namespace alone bind no type
    name, so the search keeps moving outward unless the same container also imports or
    globs the name. Every other outcome binds the type name without confirming a module
    for it.
    """
    items = _live_items(container, name)
    module = next((item for item in items if item.type == "mod_item"), None)
    if module is not None:
        return UseBinding(ResolvedScope(module), False)
    extern = _extern_binding(container, name)
    if extern is not None:
        return UseBinding(extern, True)
    if items and all(item.type in _VALUE_ITEMS for item in items):
        return None if not _imports_name(container, name) else UseBinding(StoppedScope(), False)
    return UseBinding(StoppedScope(), False)


def _extern_binding(container: Node, name: str) -> PathScope | None:
    """Classify an active ``extern crate`` declaration a container binds a name with.

    An ``extern crate`` declaration binds the type namespace beside the value namespace,
    so a use that names it imports a type: the same crate through ``extern crate self``
    stays at the crate root, and any other crate leaves the file.
    """
    for child in _members(container):
        if child.type != "extern_crate_declaration" or _never_enabled(child):
            continue
        for entry in _extern_entries(child):
            if entry.name == name:
                return (
                    ResolvedScope(_tree_root(container))
                    if entry.module == "self"
                    else ExternalScope()
                )
    return None


def _relative_module(declaration: Node, name: str) -> bool:
    """Report a relative use path rooted at a module the use declaration can see."""
    return any(_declared_module(scope, name) is not None for scope in _module_scopes(declaration))


def _live_items(container: Node, name: str) -> tuple[Node, ...]:
    """Collect every active item and macro one container declares under a name."""
    return tuple(
        child
        for child in _members(container)
        if child.type in _ITEMS | {"macro_definition"}
        and _named(child, name)
        and not _never_enabled(child)
    )


def _imports_name(container: Node, name: str) -> bool:
    """Report a container whose active use declarations may bind a name, globs included."""
    return any(
        entry.wildcard or entry.name == name
        for declaration in _active_use_declarations(container)
        for entry in _use_entries(declaration)
    )


def _active_use_declarations(container: Node) -> tuple[Node, ...]:
    """Collect the use declarations one container keeps, in source order."""
    return tuple(
        child
        for child in _members(container)
        if child.type == "use_declaration" and not _never_enabled(child)
    )


def _use_entries(declaration: Node) -> tuple[UseEntry, ...]:
    """Expand the use tree one declaration owns into its bindings."""
    argument = field(declaration, "argument")
    return _expand_use(argument) if argument is not None else ()


def _bound_entries(declaration: Node, name: str) -> tuple[UseEntry, ...]:
    """Collect the entries of a use declaration that bind one name, excluding globs."""
    argument = field(declaration, "argument")
    if argument is None:
        return ()
    return tuple(
        entry for entry in _expand_use(argument) if not entry.wildcard and entry.name == name
    )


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
    return tuple(
        child
        for child in _members(container)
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
