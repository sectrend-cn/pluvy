"""Explicit typed composition of checker-owned policy fragments."""

from typing import Literal, Self

from pydantic import Field, model_validator

from pluvy.architecture.options import ArchitectureCheckers
from pluvy.architecture.options import Boundary as Boundary
from pluvy.architecture.options import DispatchOptions as DispatchOptions
from pluvy.architecture.options import ImportOptions as ImportOptions
from pluvy.architecture.options import ObjectModelOptions as ObjectModelOptions
from pluvy.architecture.options import Owner as Owner
from pluvy.architecture.options import OwnershipOptions as OwnershipOptions
from pluvy.architecture.options import SourcePlacement as SourcePlacement
from pluvy.architecture.options import StructureOptions as StructureOptions
from pluvy.metrics.options import FunctionSizeOptions as FunctionSizeOptions
from pluvy.metrics.options import MetricCheckers
from pluvy.policy.contracts import CheckerOptions as CheckerOptions
from pluvy.policy.contracts import CheckerOverride as CheckerOverride
from pluvy.policy.contracts import Contract as Contract
from pluvy.policy.type_options import TypeCheckers
from pluvy.semantics.encoding_options import BroadTypeOptions as BroadTypeOptions
from pluvy.semantics.encoding_options import EncodingCheckers
from pluvy.semantics.encoding_options import EncodingOptions as EncodingOptions
from pluvy.semantics.encoding_options import OutputApi as OutputApi
from pluvy.semantics.failure_options import FailureCheckers
from pluvy.semantics.options import SemanticCheckers
from pluvy.semantics.projection.options import ProjectionCheckers
from pluvy.semantics.testing.options import TestingCheckers


class Checkers(
    MetricCheckers,
    ArchitectureCheckers,
    EncodingCheckers,
    SemanticCheckers,
    TypeCheckers,
    ProjectionCheckers,
    TestingCheckers,
    FailureCheckers,
):
    """Compose supported checker schemas without redeclaring their options or identities."""


class Policy(Contract):
    """Select source files globally and configure each checker independently.

    ``preset`` chooses the starting switch set, ``checkers`` may declare a
    switch explicitly, and ``overrides`` re-apply switches last for the paths
    or languages they name.
    """

    version: int = Field(default=2, ge=2, le=2)
    preset: Literal["all", "minimal"] = "all"
    include: tuple[str, ...] = ("**",)
    exclude: tuple[str, ...] = ()
    overrides: tuple[CheckerOverride, ...] = ()
    third_party_modules: tuple[str, ...] = ()
    checkers: Checkers = Checkers()

    @model_validator(mode="after")
    def validate_override_checkers(self) -> Self:
        """Reject overrides that name no registered checker, including extensions."""
        registered = {state.definition.name for state in self.checkers.checker_states()}
        named = {
            name for override in self.overrides for name in (*override.enable, *override.disable)
        }
        unknown = sorted(named.difference(registered))
        if unknown:
            raise ValueError(f"Unknown checkers in overrides: {', '.join(unknown)}")
        return self
