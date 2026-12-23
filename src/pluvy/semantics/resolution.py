"""Resolve lexical references, members and value evidence for one semantic index."""

from typing import TYPE_CHECKING

from tree_sitter import Node

from pluvy.parsing.treesitter import walk
from pluvy.semantics.model import Scope, Symbol

if TYPE_CHECKING:
    from pluvy.semantics.index import SemanticIndex


class ResolutionCache:
    """Own memoized node resolutions in query scope or frozen rule-stage scope.

    A top-level query opens a transient memo, nested queries reuse it and the
    closing call discards it. Freezing keeps the memo across rule-stage reads
    until a refresh resets the index back to query-scoped resolution.
    """

    def __init__(self) -> None:
        self._entries: dict[int, Symbol | None] = {}
        self._frozen = False
        self._active = False

    def reset(self) -> None:
        """Reopen query-scoped resolution and discard all memoized nodes."""
        self._entries.clear()
        self._frozen = False
        self._active = False

    def freeze(self) -> None:
        """Keep memoized resolutions across top-level reads until a refresh resets them."""
        self._frozen = True
        self._active = False

    def clear(self) -> None:
        """Discard memoized resolutions while preserving the current resolution mode."""
        self._entries.clear()

    def begin(self) -> bool:
        """Open a top-level query scope and report whether the caller owns closing it."""
        if self._frozen or self._active:
            return False
        self._active = True
        return True

    def end(self, top_level: bool) -> None:
        """Close the top-level query scope and discard its transient memo."""
        if top_level:
            self._active = False
            self._entries.clear()

    def contains(self, node_id: int) -> bool:
        """Report whether a node already has a cached resolution."""
        return node_id in self._entries

    def get(self, node_id: int) -> Symbol | None:
        """Return a cached resolution for a node already recorded in this scope."""
        return self._entries[node_id]

    def put(self, node_id: int, symbol: Symbol | None) -> None:
        """Memoize one node's resolution, including a negative result."""
        self._entries[node_id] = symbol


class SymbolResolution:
    """Resolve references, member accesses and class scopes within one snapshot."""

    _evidence: "ValueEvidence"

    def __init__(self, index: "SemanticIndex", cache: ResolutionCache) -> None:
        self.index = index
        self.cache = cache

    def attach(self, evidence: "ValueEvidence") -> None:
        self._evidence = evidence

    def resolve(self, node: Node) -> Symbol | None:
        """Resolve a node in its owning index, reusing results within one query or frozen read."""
        owner = self.index.owner_index(node)
        if owner is not self.index:
            return owner._resolver.resolve(node)
        top_level = self.cache.begin()
        try:
            if self.cache.contains(node.id):
                return self.cache.get(node.id)
            if self.index.syntax.reference(node):
                symbol = self._resolved_reference(node)
            elif self.index.syntax.member_expression(node):
                symbol = self._member(node)
            else:
                child = self.index.syntax.wrapped_value(node)
                symbol = self.resolve(child) if child is not None else None
            self.cache.put(node.id, symbol)
            return symbol
        finally:
            self.cache.end(top_level)

    def _resolved_reference(self, node: Node) -> Symbol | None:
        """Follow local declarations and import aliases inside one snapshot."""
        symbol = self.index.lookup(
            self.index.text(node),
            self.index.locations.get(node.id, 0),
            not self.index.in_annotation(node),
        )
        seen: set[int] = set()
        while symbol is not None and symbol.target is not None and symbol.node.id not in seen:
            seen.add(symbol.node.id)
            symbol = symbol.target
        return symbol

    def _member(self, node: Node) -> Symbol | None:
        """Resolve consecutive receivers inside out, retaining each prefix for value_scope."""
        pending: list[tuple[Node, Node, Node]] = []
        current = node
        while not self.cache.contains(current.id):
            receiver, name = self.index.syntax.member_parts(current)
            if receiver is None or name is None:
                self.cache.put(current.id, None)
                break
            if self.index.syntax.base_receiver(receiver):
                symbol = self._base_member(receiver, self.index.text(name))
                self.cache.put(current.id, symbol)
                break
            pending.append((current, receiver, name))
            if self.index.syntax.reference(receiver) or not self.index.syntax.member_expression(
                receiver
            ):
                break
            current = receiver
        for current, receiver_node, member_name in reversed(pending):
            self.cache.put(current.id, self._receiver_member(receiver_node, member_name))
        return self.cache.get(node.id)

    def _receiver_member(self, receiver: Node, name: Node) -> Symbol | None:
        owner = self.resolve(receiver)
        scope = owner.class_scope if owner is not None else None
        if scope is None:
            scope = self._evidence.value_scope(receiver)
        static = owner is not None and (
            owner.kind == "class" or self.index.syntax.static_member(owner.node)
        )
        return self.member(scope, self.index.text(name), static) if scope is not None else None

    def _base_member(self, receiver: Node, name: str) -> Symbol | None:
        callee = self.index.syntax.constructor(receiver)
        if callee is not None and self.resolve(callee) is not None:
            return None
        current: int | None = self.index.locations.get(receiver.id, 0)
        static = False
        while current is not None:
            scope = self.index.scopes[current]
            if self.index.syntax.function(scope.node):
                static = self.index.syntax.static_member(scope.node)
            if scope.owner:
                return next(
                    (member for base in scope.bases if (member := self.member(base, name, static))),
                    None,
                )
            current = scope.parent
        return None

    def member(self, scope: Scope, name: str, static: bool = False) -> Symbol | None:
        pending = [scope]
        seen: set[int] = set()
        while pending:
            current = pending.pop()
            if current.node.id in seen:
                continue
            seen.add(current.node.id)
            symbol = current.static_symbols.get(name) if static else current.symbols.get(name)
            if symbol is not None:
                return symbol
            pending.extend(current.bases)
        return self.member(scope, name) if static else None

    def class_scope(self, name: str) -> Scope | None:
        local = self.index.classes.get(name)
        if local is not None:
            return self.index.scopes[local]
        package = self.index.package_class_scope(name)
        return package if package is not None else self.index.imported_classes.get(name)


class ValueEvidence:
    """Evaluate declared and inferred value types and their class scopes."""

    def __init__(self, index: "SemanticIndex", resolver: SymbolResolution) -> None:
        self.index = index
        self._resolver = resolver

    def value_scope(self, value: Node | None) -> Scope | None:
        if value is not None and (owner := self.index.owner_index(value)) is not self.index:
            return owner._evidence.value_scope(value)
        if value is None:
            return None
        value = self.index.syntax.single_value(value)
        node = self._spelled_value_type(value)
        if node is not None:
            return self.annotation_scope(node)
        callee = self.index.syntax.constructor(value)
        if callee is not None:
            return self._call_scope(callee)
        symbol = self._resolver.resolve(value)
        return symbol.class_scope if symbol is not None else None

    def annotation_scope(self, node: Node | None) -> Scope | None:
        if node is not None and (owner := self.index.owner_index(node)) is not self.index:
            return owner._evidence.annotation_scope(node)
        if node is None:
            return None
        node = self.index.syntax.element_type(node) or node
        for child in walk(node):
            symbol = self._resolver.resolve(child)
            if symbol is not None and symbol.kind == "class":
                return symbol.class_scope
        return self.index.class_scope(self.declared_type(node))

    def declared_type(self, node: Node | None) -> str:
        if node is not None and (owner := self.index.owner_index(node)) is not self.index:
            return owner._evidence.declared_type(node)
        if node is None:
            return ""
        return next(
            (
                self.index.text(n)
                for n in walk(node)
                if self.index.class_scope(self.index.text(n)) is not None
            ),
            "",
        )

    def value_type(self, value: Node | None) -> str:
        if value is not None and (owner := self.index.owner_index(value)) is not self.index:
            return owner._evidence.value_type(value)
        if value is None:
            return ""
        value = self.index.syntax.single_value(value)
        node = self._spelled_value_type(value)
        if node is not None:
            element = self.index.syntax.element_type(node) or node
            return self.declared_type(element)
        callee = self.index.syntax.constructor(value)
        if callee is not None:
            return self.declared_type(callee)
        symbol = self._resolver.resolve(value)
        return symbol.type_name if symbol is not None else ""

    def _spelled_value_type(self, value: Node) -> Node | None:
        """Accept a spelled value type only where no declared binding stands behind it."""
        node = self.index.syntax.value_type_node(value)
        if node is None or self._shadowed_call(value) or self._shadowed_name(node):
            return None
        return node

    def _shadowed_name(self, node: Node) -> bool:
        """Report whether a declared non-class binding owns a spelled type name."""
        symbol = self._resolver.resolve(node)
        return symbol is not None and symbol.kind != "class"

    def _shadowed_call(self, value: Node) -> bool:
        """Report whether a real call target already owns this value's type."""
        current: Node | None = value
        while current is not None:
            callee = (
                self.index.syntax.constructor(current)
                if self.index.syntax.is_call(current)
                else None
            )
            if callee is not None:
                return self._declared_call_target(callee)
            current = self.index.syntax.wrapped_value(current)
        return False

    def _declared_call_target(self, callee: Node) -> bool:
        """Outrank spelling whenever the call target resolves to a declared symbol."""
        return self._resolver.resolve(callee) is not None or self._call_scope(callee) is not None

    def _call_scope(self, callee: Node) -> Scope | None:
        symbol = self._resolver.resolve(callee)
        if symbol is not None:
            return symbol.class_scope
        receiver, name = self.index.syntax.member_parts(callee)
        if (
            receiver is not None
            and name is not None
            and self.index.syntax.collection_values(self.index.text(name))
        ):
            return self.value_scope(receiver)
        return None
