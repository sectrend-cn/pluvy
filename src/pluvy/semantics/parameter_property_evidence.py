"""Declaration-phase evidence for the constructor-property overlay."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import Symbol

if TYPE_CHECKING:
    from pluvy.semantics.parameter_properties import ParameterPropertyResolution
    from pluvy.semantics.parameter_property_replay import (
        ParameterPropertyReplay,
        _SymbolState,
    )


class ParameterPropertyDeclarationEvidence:
    """Own declaration-phase evidence seeding and later evidence completion.

    Visible declarations establish their overlay evidence from original annotations
    before imports connect. Later passes only fill missing fields, and symbols without
    overlay state never reuse the main graph's post-link inference as an initial fact.
    """

    def __init__(
        self, replay: ParameterPropertyReplay, resolution: ParameterPropertyResolution
    ) -> None:
        self._replay = replay
        self._resolution = resolution

    def seed(self) -> None:
        """Create overlay states for visible declarations carrying type evidence."""
        for index, _ in self._replay.members:
            self._seed_index(index)

    def _seed_index(self, index: SemanticIndex) -> None:
        for scope in index.scopes:
            for symbol in (*scope.symbols.values(), *scope.static_symbols.values()):
                if self._declares_evidence(symbol):
                    self.refresh(self._replay.establish_state(index, symbol))

    def _declares_evidence(self, symbol: Symbol) -> bool:
        return symbol.type_evidence() is not None and self._replay.visible(symbol)

    def refresh(self, state: _SymbolState) -> None:
        """Fill declaration evidence a state has not established yet."""
        if state.evidence is None:
            return
        if not state.type_name:
            state.type_name = self._resolution.declared_type(state.index, state.evidence)
        if state.class_scope is None:
            state.class_scope = self._resolution.annotation_scope(state.index, state.evidence)
