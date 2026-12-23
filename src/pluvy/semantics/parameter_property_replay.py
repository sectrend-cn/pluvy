"""Replay constructor-property overlay mutations over linked main indexes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from tree_sitter import Node

from pluvy.parsing.treesitter import walk
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import Scope, SemanticSyntax, Symbol, SymbolKind
from pluvy.semantics.parameter_property_evidence import ParameterPropertyDeclarationEvidence

if TYPE_CHECKING:
    from pluvy.semantics.parameter_properties import ParameterPropertyResolution


@dataclass
class _SymbolState:
    """Overlay state mirroring parameter-property graph symbol mutations."""

    index: SemanticIndex
    writes: list[Node]
    value: Node | None
    annotation: Node | None
    evidence: Node | None
    type_name: str
    class_scope: Scope | None
    element_conflict: Node | None
    implicit_scope: Scope | None = None
    receiver_annotation: Node | None = None
    is_receiver: bool = False


class ParameterPropertyReplay:
    """Own overlay properties, visibility, extra bindings, state and stage replay."""

    _resolution: ParameterPropertyResolution
    _declarations: ParameterPropertyDeclarationEvidence

    def __init__(self, members: tuple[tuple[SemanticIndex, SemanticSyntax], ...]) -> None:
        self.members = members
        self.parameter_properties: dict[int, dict[str, Symbol]] = {}
        self.bases: dict[int, tuple[Scope, ...]] = {}
        self._syntax = {id(index): syntax for index, syntax in members}
        self._class_scopes = self._scope_classes()
        self._invisible: dict[int, Symbol] = {}
        self._extra: dict[int, dict[str, Symbol]] = {}
        self._states: dict[int, _SymbolState] = {}
        self._state_symbols: dict[int, Symbol] = {}
        self._states_by_index: dict[int, list[_SymbolState]] = {}
        for index, _ in members:
            if index.syntax.parameter_property_syntax() is not None:
                self._collect_properties(index)

    def attach(self, resolution: ParameterPropertyResolution) -> None:
        self._resolution = resolution
        self._declarations = ParameterPropertyDeclarationEvidence(self, resolution)

    def prepare(self) -> None:
        if not self.parameter_properties:
            return
        self._resolution.initialize()
        self._collect_invisible()
        self._declarations.seed()
        for index, _ in self.members:
            self._advance(index)
        self._resolution.connect()
        for _ in range(2):
            for index, _ in self.members:
                self._advance(index)

    def visible(self, symbol: Symbol) -> bool:
        return id(symbol) not in self._invisible

    def state(self, symbol: Symbol) -> _SymbolState | None:
        return self._states.get(id(symbol))

    def extra_member(self, scope: Scope, name: str) -> Symbol | None:
        extra = self._extra.get(id(scope))
        return extra.get(name) if extra is not None else None

    def parameter_property(self, scope: Scope, name: str) -> Symbol | None:
        return self.parameter_properties.get(id(scope), {}).get(name)

    def bases_of(self, scope: Scope) -> tuple[Scope, ...]:
        return self.bases.get(id(scope), ())

    def symbol_context(
        self, index: SemanticIndex, symbol: Symbol
    ) -> tuple[SemanticIndex, SemanticSyntax]:
        owner = index.owner_index(symbol.node)
        if id(owner) not in self._syntax:
            owner = index
        return owner, self._syntax[id(owner)]

    def receiver_declaration(
        self, owner: SemanticIndex, symbol: Symbol
    ) -> tuple[bool, Node | None]:
        frame = owner.scopes[symbol.scope]
        for name, annotation in self._syntax[id(owner)].receivers(frame.node):
            if name is not None and name.id == symbol.node.id:
                return True, annotation
        return False, None

    def field_declaration(self, syntax: SemanticSyntax, symbol: Symbol) -> Node | None:
        parent = symbol.node.parent
        names = syntax.field_names(parent) if parent is not None else ()
        return parent if any(name.id == symbol.node.id for name in names) else None

    def class_declaration_scope(self, symbol: Symbol) -> Scope | None:
        return self._class_scopes.get(symbol.node.id, symbol.class_scope)

    def scope_symbol(
        self, index: SemanticIndex, scope_id: int, name: str, static: bool
    ) -> Symbol | None:
        frame = index.scopes[scope_id]
        if not static:
            extra = self.extra_member(frame, name)
            if extra is not None:
                return extra
        table = frame.static_symbols if static else frame.symbols
        symbol = table.get(name)
        if symbol is not None and not self.visible(symbol):
            return None
        return symbol

    def property(self, scope: Scope, name: str) -> Symbol | None:
        pending = [scope]
        seen: set[int] = set()
        while pending:
            owner = pending.pop()
            if owner.node.id in seen:
                continue
            seen.add(owner.node.id)
            symbol = self.parameter_property(owner, name)
            if symbol is not None:
                return symbol
            visible = owner.symbols.get(name)
            if (visible is not None and self.visible(visible)) or (
                self.extra_member(owner, name) is not None
            ):
                return None
            pending.extend(self.bases_of(owner))
        return None

    def _scope_classes(self) -> dict[int, Scope]:
        scopes: dict[int, Scope] = {}
        for index, _ in self.members:
            syntax = self._syntax[id(index)]
            for scope in index.scopes:
                if not scope.owner:
                    continue
                name = syntax.class_name(scope.node)
                if name is not None:
                    scopes[name.id] = scope
        return scopes

    def _collect_properties(self, index: SemanticIndex) -> None:
        scopes = {scope.node.id: scope for scope in index.scopes}
        for function_id, function_symbol in index.functions.items():
            function_scope = scopes.get(function_id)
            if function_symbol.value is not None and function_scope is not None:
                self._collect_function_properties(index, function_symbol.value, function_scope)

    def _collect_function_properties(
        self, index: SemanticIndex, function_node: Node, function_scope: Scope
    ) -> None:
        syntax = self._syntax[id(index)]
        if function_scope.parent is None:
            return
        owner = index.scopes[function_scope.parent]
        if not owner.owner:
            return
        found: dict[str, Symbol] = {}
        for parameter in syntax.parameters(function_node):
            if not syntax.parameter_property(parameter, function_node, index.context):
                continue
            symbol = function_scope.symbols.get(index.text(parameter))
            if symbol is not None:
                found[symbol.name] = symbol
        if found:
            self.parameter_properties[id(owner)] = found

    def _collect_invisible(self) -> None:
        for index, syntax in self.members:
            for scope in index.scopes:
                self._invisible_scope_fields(syntax, scope)

    def _invisible_scope_fields(self, syntax: SemanticSyntax, scope: Scope) -> None:
        for symbol in (*scope.symbols.values(), *scope.static_symbols.values()):
            if symbol.kind == "field" and (self.field_declaration(syntax, symbol) is None):
                self._invisible[id(symbol)] = symbol

    def _advance(self, index: SemanticIndex) -> None:
        """Replay one receiver, inheritance, assignment and iteration pass in graph order."""
        self._refresh_receivers(index)
        self._update_bases(index)
        self._apply_assignments(index)
        self._apply_iterations(index)

    def _refresh_receivers(self, index: SemanticIndex) -> None:
        states = self._states_by_index.get(id(index), ())
        for state in tuple(states):
            self._refresh_receiver(state)
            self._declarations.refresh(state)

    def _refresh_receiver(self, state: _SymbolState) -> None:
        if state.implicit_scope is not None:
            state.type_name = state.implicit_scope.owner
            state.class_scope = state.implicit_scope
            return
        if state.is_receiver:
            state.annotation = state.receiver_annotation
            state.evidence = state.receiver_annotation

    def _update_bases(self, index: SemanticIndex) -> None:
        for scope in index.scopes:
            if not scope.owner:
                continue
            self.bases[id(scope)] = ()
            self.bases[id(scope)] = self._scope_bases(index, scope)

    def _scope_bases(self, index: SemanticIndex, scope: Scope) -> tuple[Scope, ...]:
        syntax = self._syntax[id(index)]
        resolved: list[Scope] = []
        for node in syntax.inherited_types(scope.node):
            symbol = self._resolution.resolve(index, node)
            parent = self._resolution.class_scope(index, symbol) if symbol is not None else None
            if parent is not None and self._accept_base(scope, resolved, parent):
                resolved.append(parent)
        return tuple(resolved)

    def _accept_base(self, scope: Scope, resolved: list[Scope], parent: Scope) -> bool:
        return parent.node.id != scope.node.id and all(
            base.node.id != parent.node.id for base in resolved
        )

    def _apply_assignments(self, index: SemanticIndex) -> None:
        syntax = self._syntax[id(index)]
        for node in walk(index.context.root):
            left, right = syntax.assignment(node)
            if left is not None:
                self._apply_assignment(index, left, right, syntax.annotation(node))

    def _apply_iterations(self, index: SemanticIndex) -> None:
        syntax = self._syntax[id(index)]
        for node in walk(index.context.root):
            targets, iterable = syntax.iteration(node)
            if iterable is None:
                continue
            owner = self._resolution.value_scope(index, iterable)
            for name in targets:
                symbol = self._assignment_symbol(index, name)
                if symbol is not None:
                    self._state_for(index, symbol).class_scope = owner
        self._resolution.invalidate(index)

    def _apply_assignment(
        self, index: SemanticIndex, target: Node, value: Node | None, annotation: Node | None
    ) -> None:
        syntax = self._syntax[id(index)]
        targets = syntax.assignment_targets(target)
        if targets != (target,):
            for child in targets:
                self._apply_assignment(index, child, value, annotation)
            return
        symbol = self._assignment_symbol(index, target)
        if symbol is None:
            return
        state = self._state_for(index, symbol)
        if target not in state.writes:
            state.writes.append(target)
        if syntax.element_target(target):
            self._element_write(index, state, value)
            self._resolution.invalidate(index)
            return
        if symbol.kind != "function":
            state.value = value
            state.annotation = annotation or state.annotation
            state.evidence = state.annotation
        evidence = state.evidence
        state.type_name = self._resolution.declared_type(
            index, evidence
        ) or self._resolution.value_type(index, value)
        state.class_scope = self._resolution.annotation_scope(
            index, evidence
        ) or self._resolution.value_scope(index, value)
        self._kept_element_conflict(index, state, value)
        self._resolution.invalidate(index)

    def _element_write(self, index: SemanticIndex, state: _SymbolState, value: Node | None) -> None:
        syntax = self._syntax[id(index)]
        record = state.value
        if record is None or state.annotation is not None:
            return
        if not syntax.element_inferred(syntax.single_value(record)):
            return
        written = self._resolution.value_type(index, value)
        if written and written == state.type_name:
            return
        state.type_name = ""
        state.class_scope = None
        state.element_conflict = self._element_record(index, state, record)

    def _element_record(self, index: SemanticIndex, state: _SymbolState, record: Node) -> Node:
        conflict = state.element_conflict
        if conflict is None or conflict.id == record.id:
            return record
        if not self._same_tree(index, conflict) or not self._same_tree(index, record):
            return conflict
        return conflict if conflict.start_byte > record.start_byte else record

    def _kept_element_conflict(
        self, index: SemanticIndex, state: _SymbolState, value: Node | None
    ) -> None:
        conflict = state.element_conflict
        if conflict is None:
            return
        if state.annotation is not None:
            state.element_conflict = None
            return
        if value is None:
            return
        if value.id == conflict.id:
            state.type_name = ""
            state.class_scope = None
            return
        if not self._same_tree(index, conflict):
            state.type_name = ""
            state.class_scope = None
            return
        if value.start_byte <= conflict.start_byte:
            return
        state.element_conflict = None

    def _same_tree(self, index: SemanticIndex, node: Node) -> bool:
        return index.owner_index(node) is index

    def _state_for(self, index: SemanticIndex, symbol: Symbol) -> _SymbolState:
        key = id(symbol)
        state = self._states.get(key)
        if state is not None:
            return state
        owner, syntax = self.symbol_context(index, symbol)
        state = self._initial_state(owner, syntax, symbol)
        self._states[key] = state
        self._state_symbols[key] = symbol
        self._states_by_index.setdefault(id(owner), []).append(state)
        self._declarations.refresh(state)
        return state

    def establish_state(self, index: SemanticIndex, symbol: Symbol) -> _SymbolState:
        """Create the overlay state a visible declaration carries."""
        return self._state_for(index, symbol)

    def _initial_state(
        self, owner: SemanticIndex, syntax: SemanticSyntax, symbol: Symbol
    ) -> _SymbolState:
        if symbol.kind == "class":
            scope = self.class_declaration_scope(symbol)
            return _SymbolState(owner, [], None, None, None, symbol.name, scope, None)
        if symbol.kind == "import":
            return _SymbolState(owner, [], None, None, None, "", None, None)
        if symbol.kind == "variable":
            return self._variable_state(owner, symbol)
        if symbol.kind in {"parameter", "field"}:
            return self._value_state(owner, syntax, symbol)
        return self._function_state(owner, symbol)

    def _variable_state(self, owner: SemanticIndex, symbol: Symbol) -> _SymbolState:
        implicit = self._resolution.implicit_receiver_scope(owner, symbol)
        if implicit is not None:
            return _SymbolState(
                owner,
                [],
                None,
                symbol.annotation,
                symbol.annotation,
                implicit.owner,
                implicit,
                None,
                implicit,
            )
        is_receiver, annotation = self.receiver_declaration(owner, symbol)
        if not is_receiver:
            return _SymbolState(owner, [], None, None, None, "", None, None)
        return _SymbolState(
            owner,
            [],
            None,
            annotation,
            annotation,
            "",
            None,
            None,
            None,
            annotation,
            True,
        )

    def _value_state(
        self, owner: SemanticIndex, syntax: SemanticSyntax, symbol: Symbol
    ) -> _SymbolState:
        implicit = self._resolution.implicit_receiver_scope(owner, symbol)
        if implicit is not None:
            return _SymbolState(
                owner,
                [],
                None,
                symbol.annotation,
                symbol.annotation,
                implicit.owner,
                implicit,
                None,
                implicit,
            )
        annotation = symbol.annotation
        value: Node | None = None
        if symbol.kind == "field":
            declaration = self.field_declaration(syntax, symbol)
            if declaration is not None:
                annotation = syntax.annotation(declaration)
                value = syntax.value(declaration)
        return _SymbolState(owner, [], value, annotation, annotation, "", None, None)

    def _function_state(self, owner: SemanticIndex, symbol: Symbol) -> _SymbolState:
        return _SymbolState(
            owner,
            [],
            symbol.value,
            symbol.annotation,
            symbol.result_type,
            "",
            None,
            None,
        )

    def _assignment_symbol(self, index: SemanticIndex, target: Node) -> Symbol | None:
        syntax = self._syntax[id(index)]
        scope_id = index.locations.get(target.id, 0)
        symbol = self._resolution.resolve(index, target)
        if syntax.identifier(target) and self._declares(index, target, symbol, scope_id):
            kind: SymbolKind = "field" if index.scopes[scope_id].owner else "variable"
            return self._bind_symbol(index, target, kind, scope_id)
        if syntax.member_expression(target) and symbol is None:
            return self._new_member(index, target)
        return symbol

    def _declares(
        self, index: SemanticIndex, target: Node, symbol: Symbol | None, scope_id: int
    ) -> bool:
        if symbol is None:
            return True
        local = self.scope_symbol(index, scope_id, index.text(target), False)
        if local is not None:
            return local.kind == "import" and local.node != target
        return self._syntax[id(index)].declares_local(target)

    def _bind_symbol(
        self, index: SemanticIndex, target: Node, kind: SymbolKind, scope_id: int
    ) -> Symbol:
        frame = index.scopes[scope_id]
        name = index.text(target)
        existing = self.extra_member(frame, name)
        if existing is None:
            existing = frame.symbols.get(name)
        if existing is not None and existing.node.id == target.id:
            self._invisible.pop(id(existing), None)
            return existing
        symbol = Symbol(name, target, kind, scope_id)
        self._extra.setdefault(id(frame), {})[name] = symbol
        self._resolution.invalidate(index)
        return symbol

    def _new_member(self, index: SemanticIndex, node: Node) -> Symbol | None:
        syntax = self._syntax[id(index)]
        receiver, name = syntax.member_parts(node)
        owner_symbol = self._resolution.resolve(index, receiver) if receiver is not None else None
        owner_scope = (
            self._resolution.class_scope(index, owner_symbol) if owner_symbol is not None else None
        )
        if owner_scope is None or name is None:
            return None
        for scope_id, scope in enumerate(index.scopes):
            if scope is owner_scope:
                parameter = self.parameter_property(scope, index.text(name))
                return parameter or self._bind_symbol(index, name, "field", scope_id)
        return None
