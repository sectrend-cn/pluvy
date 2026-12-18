"""Policy path patterns validated against the selected source set."""

from dataclasses import dataclass

from pluvy.diagnostics import PolicyWarning
from pluvy.policy.models import Policy
from pluvy.policy.paths import matches


@dataclass(frozen=True)
class DeadPathAudit:
    """Report policy path patterns that select no files in a full audit."""

    policy: Policy
    selected_paths: tuple[str, ...]

    def warnings(self) -> tuple[PolicyWarning, ...]:
        """Return unmatched path patterns in configured field order."""
        return (
            *self._unmatched("include", self.policy.include),
            *self._import_boundary_sources(),
            *self._structure_placement_paths(),
            *self._object_model_paths(),
            *self._owner_paths(),
        )

    def _unmatched(self, field: str, patterns: tuple[str, ...]) -> tuple[PolicyWarning, ...]:
        """Return one warning for each pattern matching no selected source path."""
        return tuple(
            PolicyWarning(field=field, pattern=pattern)
            for pattern in patterns
            if not any(matches(path, (pattern,)) for path in self.selected_paths)
        )

    def _import_boundary_sources(self) -> tuple[PolicyWarning, ...]:
        """Return unmatched architecture.import boundary source patterns."""
        options = self.policy.checkers.architecture_import
        if not options.enabled:
            return ()
        return tuple(
            warning
            for boundary in options.boundaries
            for warning in self._unmatched(
                "architecture.import.boundaries[].sources", boundary.sources
            )
        )

    def _structure_placement_paths(self) -> tuple[PolicyWarning, ...]:
        """Return unmatched architecture.structure placement path patterns."""
        options = self.policy.checkers.architecture_structure
        if not options.enabled:
            return ()
        return tuple(
            warning
            for placement in options.placements
            for warning in self._unmatched(
                "architecture.structure.placements[].paths", placement.paths
            )
        )

    def _object_model_paths(self) -> tuple[PolicyWarning, ...]:
        """Return unmatched architecture.object_model path patterns."""
        options = self.policy.checkers.architecture_object_model
        if not options.enabled:
            return ()
        return self._unmatched("architecture.object_model.paths", options.paths)

    def _owner_paths(self) -> tuple[PolicyWarning, ...]:
        """Return unmatched architecture.owner path patterns."""
        options = self.policy.checkers.architecture_owner
        if not options.enabled:
            return ()
        return tuple(
            warning
            for owner in options.owners
            for warning in self._unmatched("architecture.owner.owners[].paths", owner.paths)
        )
