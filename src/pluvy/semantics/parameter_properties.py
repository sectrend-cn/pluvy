"""Resolve constructor-property reads through an overlay over linked main indexes."""

from tree_sitter import Node

from pluvy.parsing.treesitter import walk
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import Scope, SemanticSyntax, Symbol
from pluvy.semantics.parameter_property_replay import ParameterPropertyReplay
from pluvy.semantics.resolution import ResolutionCache


class _PendingScope(Exception):
    def __init__(self, index: SemanticIndex, symbol: Symbol) -> None:
        self.index = index
        self.symbol = symbol


class ParameterPropertyEvidence:
    """Find constructor-property reads without mutating the linked main graph.

    Replay records symbol mutations and resolution answers member, value and type queries.
    """

    def __init__(self, members: tuple[tuple[SemanticIndex, SemanticSyntax], ...]) -> None:
        self.members = members
        self.replay = ParameterPropertyReplay(members)
        self.resolution = ParameterPropertyResolution(members)
        self.resolution.attach(self.replay)
        self.replay.attach(self.resolution)
        self.replay.prepare()

    def used_declarations(self) -> frozenset[int]:
        """Collect parameter-property declaration identities read by member receivers."""
        if not self.replay.parameter_properties:
            return frozenset()
        opened = self.resolution.open_queries()
        try:
            used: set[int] = set()
            for index, syntax in self.members:
                self._collect_used(index, syntax, used)
            return frozenset(used)
        finally:
            self.resolution.close_queries(opened)

    def _collect_used(self, index: SemanticIndex, syntax: SemanticSyntax, used: set[int]) -> None:
        for node in walk(index.context.root):
            if not syntax.member_expression(node) or not syntax.read(node):
                continue
            receiver, name = syntax.member_parts(node)
            if receiver is None or name is None:
                continue
            owner = self.resolution.receiver_scope(index, receiver, frozenset())
            symbol = self.replay.property(owner, index.text(name)) if owner is not None else None
            if symbol is not None:
                used.add(symbol.node.id)


class ParameterPropertyResolution:
    """Own per-index resolution caches, connection state and overlay queries.

    A symbol without overlay state never reuses the main graph's post-link inference
    as an initial fact; declaration-phase evidence comes from the overlay's own
    pre-connection resolution.
    """

    _replay: ParameterPropertyReplay

    def __init__(self, members: tuple[tuple[SemanticIndex, SemanticSyntax], ...]) -> None:
        self.members = members
        self._syntax = {id(index): syntax for index, syntax in members}
        self._caches: dict[int, ResolutionCache] = {}
        self._connected = False
        self._evaluating: set[int] = set()
        self._scope_results: dict[int, Scope | None] | None = None

    def attach(self, replay: ParameterPropertyReplay) -> None:
        self._replay = replay

    def initialize(self) -> None:
        self._caches = {id(index): ResolutionCache() for index, _ in self.members}

    def connect(self) -> None:
        self._connected = True

    def open_queries(self) -> tuple[ResolutionCache, ...]:
        return tuple(cache for cache in self._caches.values() if cache.begin())

    def close_queries(self, opened: tuple[ResolutionCache, ...]) -> None:
        for cache in opened:
            cache.end(True)

    def invalidate(self, index: SemanticIndex) -> None:
        cache = self._caches.get(id(index))
        if cache is not None:
            cache.clear()

    def implicit_receiver_scope(self, owner: SemanticIndex, symbol: Symbol) -> Scope | None:
        frame = owner.scopes[symbol.scope]
        parent = owner.scopes[frame.parent] if frame.parent is not None else None
        if parent is None or not parent.owner:
            return None
        if symbol.name in self._syntax[id(owner)].implicit_receivers():
            return parent
        return None

    def resolve(self, index: SemanticIndex, node: Node) -> Symbol | None:
        owner = index.owner_index(node)
        if owner is not index:
            if id(owner) in self._syntax:
                return self.resolve(owner, node)
            return index.resolve(node)
        cache = self._caches[id(index)]
        top_level = cache.begin()
        try:
            if cache.contains(node.id):
                return cache.get(node.id)
            symbol = self._resolve_node(index, node)
            cache.put(node.id, symbol)
            return symbol
        finally:
            cache.end(top_level)

    def _resolve_node(self, index: SemanticIndex, node: Node) -> Symbol | None:
        syntax = self._syntax[id(index)]
        if syntax.reference(node):
            return self._resolved_reference(index, node)
        if syntax.member_expression(node):
            return self._resolve_member(index, node)
        child = syntax.wrapped_value(node)
        return self.resolve(index, child) if child is not None else None

    def _resolved_reference(self, index: SemanticIndex, node: Node) -> Symbol | None:
        name, scope_id = index.text(node), index.locations.get(node.id, 0)
        symbol = self.lookup(index, name, scope_id, not index.in_annotation(node))
        if not self._connected:
            return symbol
        seen: set[int] = set()
        while symbol is not None and symbol.target is not None and symbol.node.id not in seen:
            seen.add(symbol.node.id)
            symbol = symbol.target
        return symbol

    def _resolve_member(self, index: SemanticIndex, node: Node) -> Symbol | None:
        syntax = self._syntax[id(index)]
        cache = self._caches[id(index)]
        pending: list[tuple[Node, Node, str]] = []
        current = node
        while not cache.contains(current.id):
            receiver, name = syntax.member_parts(current)
            if receiver is None or name is None:
                cache.put(current.id, None)
                break
            if syntax.base_receiver(receiver):
                cache.put(current.id, self._base_member(index, receiver, index.text(name)))
                break
            pending.append((current, receiver, index.text(name)))
            if syntax.reference(receiver) or not syntax.member_expression(receiver):
                break
            current = receiver
        for current, receiver_node, member_name in reversed(pending):
            cache.put(current.id, self._receiver_member(index, receiver_node, member_name))
        return cache.get(node.id)

    def lookup(self, index: SemanticIndex, name: str, scope_id: int, value: bool) -> Symbol | None:
        current: int | None = scope_id
        while current is not None:
            symbol = self._replay.scope_symbol(index, current, name, False)
            if symbol is None:
                symbol = self._replay.scope_symbol(index, current, name, True)
            if symbol is not None and not (value and not symbol.binds_value):
                return symbol
            current = index.scopes[current].parent
        return index.package_symbol(name) if self._connected else None

    def _receiver_member(self, index: SemanticIndex, receiver: Node, name: str) -> Symbol | None:
        syntax = self._syntax[id(index)]
        owner = self.resolve(index, receiver)
        scope = self.class_scope(index, owner) if owner is not None else None
        if scope is None:
            scope = self.value_scope(index, receiver)
        static = owner is not None and (owner.kind == "class" or syntax.static_member(owner.node))
        return self._member(scope, name, static) if scope is not None else None

    def _base_member(self, index: SemanticIndex, receiver: Node, name: str) -> Symbol | None:
        syntax = self._syntax[id(index)]
        callee = syntax.constructor(receiver)
        if callee is not None and self.resolve(index, callee) is not None:
            return None
        current: int | None = index.locations.get(receiver.id, 0)
        static = False
        while current is not None:
            scope = index.scopes[current]
            if syntax.function(scope.node):
                static = syntax.static_member(scope.node)
            if scope.owner:
                return self._base_from(scope, name, static)
            current = scope.parent
        return None

    def _base_from(self, scope: Scope, name: str, static: bool) -> Symbol | None:
        for base in self._replay.bases_of(scope):
            member = self._member(base, name, static)
            if member is not None:
                return member
        return None

    def _member(self, scope: Scope, name: str, static: bool = False) -> Symbol | None:
        for want_static in (True, False) if static else (False,):
            symbol = self._member_from(scope, name, want_static)
            if symbol is not None:
                return symbol
        return None

    def _member_from(self, scope: Scope, name: str, static: bool) -> Symbol | None:
        pending = [scope]
        seen: set[int] = set()
        while pending:
            current = pending.pop()
            if current.node.id in seen:
                continue
            seen.add(current.node.id)
            symbol = self._member_symbol(current, name, static)
            if symbol is not None:
                return symbol
            pending.extend(self._replay.bases_of(current))
        return None

    def _member_symbol(self, scope: Scope, name: str, static: bool) -> Symbol | None:
        if static:
            symbol = scope.static_symbols.get(name)
            return symbol if symbol is not None and self._replay.visible(symbol) else None
        extra = self._replay.extra_member(scope, name)
        if extra is not None:
            return extra
        symbol = scope.symbols.get(name)
        if symbol is not None and not self._replay.visible(symbol):
            return None
        return symbol

    def _class_scope_name(self, index: SemanticIndex, name: str) -> Scope | None:
        if not self._connected:
            local = index.classes.get(name)
            return index.scopes[local] if local is not None else None
        return index.class_scope(name)

    def class_scope(self, index: SemanticIndex, symbol: Symbol | None) -> Scope | None:
        if symbol is None:
            return None
        state = self._replay.state(symbol)
        if state is not None:
            if symbol.kind == "import" and state.class_scope is None and self._connected:
                return symbol.class_scope
            return state.class_scope
        if symbol.kind == "class":
            return self._replay.class_declaration_scope(symbol)
        if symbol.kind == "import":
            return symbol.class_scope if self._connected else None
        return self._evaluate_class_scope(index, symbol)

    def _evaluate_class_scope(self, index: SemanticIndex, symbol: Symbol) -> Scope | None:
        key = id(symbol)
        if self._scope_results is not None:
            if key in self._scope_results:
                return self._scope_results[key]
            if key in self._evaluating:
                return None
            raise _PendingScope(index, symbol)
        if key in self._evaluating:
            return None
        results: dict[int, Scope | None] = {}
        self._scope_results = results
        self._evaluating.add(key)
        try:
            try:
                return self._direct_class_scope(index, symbol)
            except _PendingScope as request:
                return self._continue_class_scopes(index, symbol, request, results)
        finally:
            self._evaluating.discard(key)
            self._scope_results = None

    def _continue_class_scopes(
        self,
        index: SemanticIndex,
        symbol: Symbol,
        request: _PendingScope,
        results: dict[int, Scope | None],
    ) -> Scope | None:
        pending: list[tuple[SemanticIndex, Symbol]] = [
            (index, symbol),
            (request.index, request.symbol),
        ]
        self._evaluating.add(id(request.symbol))
        try:
            self._drain_class_scopes(pending, results)
            return results[id(symbol)]
        finally:
            for _, active in pending:
                self._evaluating.discard(id(active))

    def _drain_class_scopes(
        self,
        pending: list[tuple[SemanticIndex, Symbol]],
        results: dict[int, Scope | None],
    ) -> None:
        while pending:
            current_index, current = pending[-1]
            try:
                results[id(current)] = self._direct_class_scope(current_index, current)
            except _PendingScope as request:
                self._evaluating.add(id(request.symbol))
                pending.append((request.index, request.symbol))
                continue
            self._evaluating.discard(id(current))
            pending.pop()

    def _direct_class_scope(self, index: SemanticIndex, symbol: Symbol) -> Scope | None:
        owner, _ = self._replay.symbol_context(index, symbol)
        if symbol.kind in {"variable", "parameter"}:
            implicit = self.implicit_receiver_scope(owner, symbol)
            if implicit is not None:
                return implicit
        if symbol.kind == "variable":
            is_receiver, annotation = self._replay.receiver_declaration(owner, symbol)
            return self.annotation_scope(owner, annotation) if is_receiver else None
        return self.annotation_scope(owner, symbol.type_evidence())

    def type_name(self, index: SemanticIndex, symbol: Symbol | None) -> str:
        if symbol is None:
            return ""
        state = self._replay.state(symbol)
        if state is not None:
            return state.type_name
        if symbol.kind == "class":
            return symbol.name
        if symbol.kind == "import":
            return ""
        return self._direct_type_name(index, symbol)

    def _direct_type_name(self, index: SemanticIndex, symbol: Symbol) -> str:
        key = id(symbol)
        if key in self._evaluating:
            return ""
        self._evaluating.add(key)
        try:
            owner, _ = self._replay.symbol_context(index, symbol)
            if symbol.kind in {"variable", "parameter"}:
                implicit = self.implicit_receiver_scope(owner, symbol)
                if implicit is not None:
                    return implicit.owner
            if symbol.kind == "variable":
                is_receiver, annotation = self._replay.receiver_declaration(owner, symbol)
                return self.declared_type(owner, annotation) if is_receiver else ""
            return self.declared_type(owner, symbol.type_evidence())
        finally:
            self._evaluating.remove(key)

    def value_scope(self, index: SemanticIndex, value: Node | None) -> Scope | None:
        if value is not None and (owner := index.owner_index(value)) is not index:
            if id(owner) in self._syntax:
                return self.value_scope(owner, value)
            return index.value_scope(value)
        if value is None:
            return None
        syntax = self._syntax[id(index)]
        value = syntax.single_value(value)
        if (node := self._spelled_value_type(index, value)) is not None:
            return self.annotation_scope(index, node)
        if (callee := syntax.constructor(value)) is not None:
            return self._call_scope(index, callee)
        return self.class_scope(index, self.resolve(index, value))

    def _spelled_value_type(self, index: SemanticIndex, value: Node) -> Node | None:
        node = self._syntax[id(index)].value_type_node(value)
        if node is None or self._shadowed_call(index, value):
            return None
        symbol = self.resolve(index, node)
        return None if symbol is not None and symbol.kind != "class" else node

    def _shadowed_call(self, index: SemanticIndex, value: Node) -> bool:
        syntax = self._syntax[id(index)]
        current: Node | None = value
        while current is not None:
            callee = syntax.constructor(current) if syntax.is_call(current) else None
            if callee is not None:
                return (
                    self.resolve(index, callee) is not None
                    or self._call_scope(index, callee) is not None
                )
            current = syntax.wrapped_value(current)
        return False

    def _call_scope(self, index: SemanticIndex, callee: Node) -> Scope | None:
        syntax = self._syntax[id(index)]
        symbol = self.resolve(index, callee)
        if symbol is not None:
            return self.class_scope(index, symbol)
        receiver, name = syntax.member_parts(callee)
        if receiver is None or name is None or not syntax.collection_values(index.text(name)):
            return None
        return self.value_scope(index, receiver)

    def annotation_scope(self, index: SemanticIndex, node: Node | None) -> Scope | None:
        if node is None:
            return None
        owner = index.owner_index(node)
        if owner is not index:
            if id(owner) in self._syntax:
                return self.annotation_scope(owner, node)
            return index.value_scope(node)
        syntax = self._syntax[id(index)]
        node = syntax.element_type(node) or node
        for child in walk(node):
            symbol = self.resolve(index, child)
            if symbol is not None and symbol.kind == "class":
                return self.class_scope(index, symbol)
        return self._class_scope_name(index, self.declared_type(index, node))

    def declared_type(self, index: SemanticIndex, node: Node | None) -> str:
        if node is None:
            return ""
        owner = index.owner_index(node)
        if owner is not index:
            return self.declared_type(owner, node) if id(owner) in self._syntax else ""
        return next(
            (
                index.text(n)
                for n in walk(node)
                if self._class_scope_name(index, index.text(n)) is not None
            ),
            "",
        )

    def value_type(self, index: SemanticIndex, value: Node | None) -> str:
        if value is None:
            return ""
        owner = index.owner_index(value)
        if owner is not index:
            return self.value_type(owner, value) if id(owner) in self._syntax else ""
        syntax = self._syntax[id(index)]
        value = syntax.single_value(value)
        if (node := self._spelled_value_type(index, value)) is not None:
            return self.declared_type(index, syntax.element_type(node) or node)
        if (callee := syntax.constructor(value)) is not None:
            return self.declared_type(index, callee)
        symbol = self.resolve(index, value)
        return self.type_name(index, symbol) if symbol is not None else ""

    def receiver_scope(
        self, index: SemanticIndex, node: Node, seen: frozenset[int]
    ) -> Scope | None:
        while True:
            if node.id in seen:
                return None
            seen = seen | {node.id}
            scope = self._narrowed_scope(index, node) or self.value_scope(index, node)
            if scope is not None:
                return scope
            branches = self._syntax[id(index)].conditional_branches(node)
            if branches:
                return self._conditional_scope(index, branches, seen)
            symbol = self.resolve(index, node)
            if symbol is None:
                return None
            state = self._replay.state(symbol)
            if state is None or state.value is None or len(state.writes) != 1:
                return None
            node = state.value

    def _conditional_scope(
        self, index: SemanticIndex, branches: tuple[Node, ...], seen: frozenset[int]
    ) -> Scope | None:
        owners = tuple(self.receiver_scope(index, branch, seen) for branch in branches)
        first = owners[0]
        return first if first is not None and all(owner is first for owner in owners) else None

    def _narrowed_scope(self, index: SemanticIndex, node: Node) -> Scope | None:
        symbol = self.resolve(index, node)
        if symbol is None:
            return None
        state = self._replay.state(symbol)
        writes = state.writes if state is not None else ()
        for binding, declared in self._syntax[id(index)].narrowed_instances(node):
            if self.resolve(index, binding) is not symbol:
                continue
            if any(binding.end_byte < write.start_byte < node.start_byte for write in writes):
                continue
            target = self.resolve(index, declared)
            if target is not None and target.kind == "class":
                return self.class_scope(index, target)
        return None
