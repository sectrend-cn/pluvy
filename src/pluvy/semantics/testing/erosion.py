"""Count test declarations and assertion erosion across paired snapshots."""

from collections import Counter
from dataclasses import dataclass
from typing import Self

from pluvy.analysis.context import TreeContext
from pluvy.semantics.testing.contracts import TestDeclaration
from pluvy.semantics.testing.evidence import TestEvidence

_MAX_NAMES = 5


@dataclass(frozen=True)
class _TestCounts:
    """Own one snapshot's declaration multiset and per-name assertion sites."""

    names: Counter[str]
    assertions: dict[str, tuple[frozenset[int], ...]]
    assertion_count: int

    @classmethod
    def from_declarations(
        cls,
        evidence: TestEvidence,
        context: TreeContext,
        declarations: tuple[TestDeclaration, ...],
    ) -> Self:
        """Collect declaration names and assertion sites from one parsed snapshot."""
        sites_by_name: dict[str, list[frozenset[int]]] = {}
        assertion_count = 0
        for declaration in declarations:
            assertions = evidence.assertions(context, declaration)
            assertion_count += len(assertions)
            sites = frozenset(assertion.node.id for assertion in assertions)
            sites_by_name.setdefault(declaration.name, []).append(sites)
        ordered = {name: tuple(sorted(values, key=len)) for name, values in sites_by_name.items()}
        return cls(
            names=Counter(declaration.name for declaration in declarations),
            assertions=ordered,
            assertion_count=assertion_count,
        )

    def moved_assertions(self, moved: Counter[str]) -> int:
        """Attribute moved baseline assertion sites to every collecting declaration."""
        left = frozenset(
            site
            for name, count in moved.items()
            for sites in self.assertions[name][:count]
            for site in sites
        )
        return sum(
            len(sites & left) for declarations in self.assertions.values() for sites in declarations
        )


@dataclass(frozen=True)
class _PairedErosion:
    """Own erosion facts for one baseline/current path pair."""

    before: _TestCounts
    after: _TestCounts

    def arrivals(self) -> Counter[str]:
        """Return declaration instances newly arriving at this path."""
        return self.after.names - self.before.names

    def removed(self) -> Counter[str]:
        """Return declaration instances disappearing from this path."""
        return self.before.names - self.after.names

    def resolve(
        self, moved: Counter[str], removed_assertions: int, threshold: int
    ) -> tuple[tuple[str, ...], int] | None:
        """Apply allocated moves and the configured assertion threshold."""
        removed = tuple(sorted((self.removed() - moved).elements()))
        if not removed and removed_assertions <= threshold:
            return None
        return removed, removed_assertions


@dataclass(frozen=True)
class _ChangeEvidence:
    """Hold one parse pass and the net arrivals available to the whole change."""

    paired: dict[str, _PairedErosion | None]
    arrivals: Counter[str]


def _counts(evidence: TestEvidence, context: TreeContext) -> tuple[int, int]:
    core = evidence.core.declarations(context.root)
    declarations = evidence.declarations(context, core)
    assertions = sum(len(evidence.assertions(context, declaration)) for declaration in declarations)
    return len(declarations), assertions


def _names(removed: tuple[str, ...]) -> str:
    shown = ", ".join(repr(name) for name in removed[:_MAX_NAMES])
    if len(removed) > _MAX_NAMES:
        return f"{shown} and {len(removed) - _MAX_NAMES} more"
    return shown


def _erosion_message(removed: tuple[str, ...], removed_assertions: int) -> str:
    parts: list[str] = []
    if removed:
        parts.append(f"Removed test declarations: {_names(removed)}")
    if removed_assertions > 0:
        parts.append(f"Assertion count fell by {removed_assertions}")
    elif removed_assertions == 0:
        parts.append("Assertion count was unchanged")
    else:
        parts.append(f"Assertion count rose by {-removed_assertions}")
    detail = "; ".join(parts)
    return (
        f"{detail}. Restore the removed tests or narrow test.deletion.paths if the "
        "reduction is intentional."
    )
