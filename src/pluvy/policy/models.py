"""Explicit typed composition of checker-owned policy fragments."""

from pydantic import Field

from pluvy.architecture.options import ArchitectureCheckers
from pluvy.architecture.options import Boundary as Boundary
from pluvy.architecture.options import DispatchOptions as DispatchOptions
from pluvy.architecture.options import ImportOptions as ImportOptions
from pluvy.architecture.options import ObjectModelOptions as ObjectModelOptions
from pluvy.architecture.options import Owner as Owner
from pluvy.architecture.options import OwnershipOptions as OwnershipOptions
from pluvy.architecture.options import SourcePlacement as SourcePlacement
from pluvy.architecture.options import StructureOptions as StructureOptions
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    ExternalSemanticsDocument,
    ExternalSemanticsOptions,
)
from pluvy.metrics.options import FunctionSizeOptions as FunctionSizeOptions
from pluvy.metrics.options import MetricCheckers
from pluvy.policy.contracts import CheckerOptions as CheckerOptions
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


class _PolicySettings(Contract):
    """Share policy settings between disk documents and compiled runtime policies."""

    version: int = Field(default=2, ge=2, le=2)
    include: tuple[str, ...] = ("**",)
    exclude: tuple[str, ...] = ()
    third_party_modules: tuple[str, ...] = ()
    checkers: Checkers = Checkers()


class Policy(_PolicySettings):
    """Select source files globally and configure each checker independently."""

    external_semantics: ExternalSemanticsOptions = ExternalSemanticsOptions()


class PolicyDocument(_PolicySettings):
    """Validate the disk policy document whose profiles live in sibling JSON files."""

    external_semantics: ExternalSemanticsDocument = ExternalSemanticsDocument()

    def with_profiles(self, profiles: tuple[ConfiguredExternalProfile, ...]) -> Policy:
        """Assemble the runtime policy from validated settings and profile values."""
        options = ExternalSemanticsOptions(
            disable_builtin_profiles=self.external_semantics.disable_builtin_profiles,
            profiles=profiles,
        )
        return Policy(
            version=self.version,
            include=self.include,
            exclude=self.exclude,
            third_party_modules=self.third_party_modules,
            checkers=self.checkers,
            external_semantics=options,
        )
