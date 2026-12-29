"""Prove every observed use of a local carrier reaches an accepted destination."""

from dataclasses import dataclass
from typing import Literal, Protocol

from tree_sitter import Node

from pluvy.semantics.index import SemanticIndex

type Destination = Literal["permit", "reject", "follow"]


class Destinations(Protocol):
    """Classify a use without owning traversal or alias propagation."""

    def classify(self, node: Node) -> Destination: ...


@dataclass(frozen=True)
class ValueFlow:
    """Share cycle-safe container and single-assignment forwarding across policies."""

    index: SemanticIndex
    destinations: Destinations

    def permitted(self, node: Node, seen: frozenset[int] = frozenset()) -> bool:
        memo: dict[int, bool] = {}
        return self._permitted(node, seen, memo)

    def binding_permitted(self, target: Node, origin: Node) -> bool:
        """Follow a grammar-proven payload result without including sibling results."""
        symbol = self.index.resolve(target)
        memo: dict[int, bool] = {}
        return (
            symbol is not None
            and symbol.kind == "variable"
            and symbol.value is not None
            and self.index.syntax.single_value(symbol.value) == origin
            and len(symbol.writes) == 1
            and bool(symbol.reads)
            and all([self._permitted(read, frozenset({origin.id}), memo) for read in symbol.reads])
        )

    def _permitted(self, node: Node, active: frozenset[int], memo: dict[int, bool]) -> bool:
        if node.id in active:
            return False
        if node.id in memo:
            return memo[node.id]
        decision = self.destinations.classify(node)
        if decision != "follow":
            result = decision == "permit"
        else:
            next_active = active | {node.id}
            parent = node.parent
            if parent is None:
                result = False
            elif self.index.syntax.input_container(node, parent):
                result = self._permitted(parent, next_active, memo)
            else:
                result = self._forwarded(node, next_active, memo)
        memo[node.id] = result
        return result

    def _forwarded(self, node: Node, active: frozenset[int], memo: dict[int, bool]) -> bool:
        target = self.index.syntax.forwarded_assignment(node)
        symbol = self.index.resolve(target) if target is not None else None
        return (
            symbol is not None
            and symbol.kind == "variable"
            and symbol.value == node
            and len(symbol.writes) == 1
            and bool(symbol.reads)
            and all([self._permitted(read, active, memo) for read in symbol.reads])
        )
