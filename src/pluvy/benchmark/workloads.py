"""Controlled workload contracts, deterministic policies and artifact workspaces."""

from __future__ import annotations

import tempfile
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import ClassVar

from pluvy.architecture.options import (
    Boundary,
    ImportOptions,
    ObjectModelOptions,
    Owner,
    OwnershipOptions,
    SourcePlacement,
    StructureOptions,
)
from pluvy.benchmark.execution import CHANGE_AUDIT, FULL_AUDIT
from pluvy.policy.models import Checkers, Policy
from pluvy.semantics.testing.options import TestDeletionOptions, TestIntegrityOptions


class AuditMode(StrEnum):
    """The real Pluvy CLI audit mode a prepared workload runs."""

    ALL = "all"
    STAGED = "staged"
    BASE = "base"


AUDIT_ARGUMENTS: dict[AuditMode, tuple[str, ...]] = {
    AuditMode.ALL: FULL_AUDIT,
    AuditMode.STAGED: ("--staged",),
    AuditMode.BASE: CHANGE_AUDIT,
}


class WorkloadError(Exception):
    """A workload selection, scale or generated artifact that cannot be prepared."""


class WriteBoundary:
    """Reject tool writes whose resolved final target lies inside a protected root."""

    def __init__(self, protected_root: Path) -> None:
        self._root = protected_root.resolve()

    @property
    def root(self) -> Path:
        """The resolved protected root that generated targets must stay outside."""
        return self._root

    def require_outside(self, target: Path, description: str) -> Path:
        """Return the resolved target or fail when it is inside the protected root."""
        resolved = target.resolve()
        if resolved == self._root or resolved.is_relative_to(self._root):
            raise WorkloadError(
                f"{description} must be outside the protected repository root "
                f"{self._root}: {resolved}"
            )
        return resolved

    def write_file(self, target: Path, content: str) -> None:
        """Write one generated UTF-8 file after its resolved target passes the boundary."""
        resolved = self.require_outside(target, "workload file")
        try:
            resolved.parent.mkdir(parents=True, exist_ok=True)
            resolved.write_text(content, encoding="utf-8")
        except OSError as error:
            raise WorkloadError(f"cannot write workload file {target}: {error}") from error


def create_workload_directory(directory: Path) -> None:
    """Create one workload directory, translating filesystem failures to WorkloadError."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise WorkloadError(f"cannot create workload directory {directory}: {error}") from error


@dataclass(frozen=True)
class WorkloadFile:
    """One deterministic UTF-8 file emitted by a synthetic workload generator."""

    relative_path: str
    content: str


class WorkloadContext:
    """Shared artifact directory, protected write boundary and repository root."""

    def __init__(self, artifacts: Path, root: Path) -> None:
        self._artifacts = artifacts
        self._boundary = WriteBoundary(root)

    @property
    def artifacts(self) -> Path:
        return self._artifacts

    @property
    def root(self) -> Path:
        return self._boundary.root

    @property
    def boundary(self) -> WriteBoundary:
        return self._boundary

    def require_outside_root(self, target: Path, description: str) -> Path:
        """Reject a generated write target located inside the protected root."""
        return self._boundary.require_outside(target, description)


@dataclass(frozen=True)
class PreparedWorkload:
    """One concrete workload root, scale and real CLI audit mode."""

    name: str
    scale: int
    scale_unit: str
    audit: AuditMode
    root: Path

    @property
    def audit_arguments(self) -> tuple[str, ...]:
        return AUDIT_ARGUMENTS[self.audit]


@dataclass(frozen=True)
class WorkloadPolicy:
    """Canonical policy fields written into every synthetic workload root."""

    include: tuple[str, ...]
    owners: tuple[Owner, ...]
    boundaries: tuple[Boundary, ...]
    placements: tuple[SourcePlacement, ...]
    object_model: tuple[str, ...]
    third_party_modules: tuple[str, ...]
    test_paths: tuple[str, ...]
    exclude: tuple[str, ...] = ("vendor/*",)

    @classmethod
    def for_sources(
        cls, include: tuple[str, ...], third_party_modules: tuple[str, ...]
    ) -> WorkloadPolicy:
        """Build a policy covering synthetic source trees with isolated third-party roots."""
        return cls(
            include=include,
            owners=(Owner(name="workload sources", paths=include),),
            boundaries=(
                Boundary(
                    name="workload boundary",
                    sources=include,
                    forbidden_imports=("pluvy", "ast"),
                ),
            ),
            placements=(
                SourcePlacement(
                    name="workload placement",
                    paths=include,
                    allowed_paths=include,
                ),
            ),
            object_model=(),
            third_party_modules=third_party_modules,
            test_paths=("tests/*",),
        )

    @classmethod
    def for_tests(cls, third_party_modules: tuple[str, ...]) -> WorkloadPolicy:
        """Build a policy for temporary test-file change workloads."""
        tests = ("tests/*",)
        return cls(
            include=tests,
            owners=(Owner(name="workload tests", paths=tests),),
            boundaries=(
                Boundary(
                    name="workload test boundary",
                    sources=tests,
                    forbidden_imports=("pluvy", "ast"),
                ),
            ),
            placements=(
                SourcePlacement(
                    name="workload test placement",
                    paths=tests,
                    allowed_paths=tests,
                ),
            ),
            object_model=(),
            third_party_modules=third_party_modules,
            test_paths=tests,
        )

    def write(self, root: Path, boundary: WriteBoundary) -> None:
        """Write the validated canonical policy JSON outside the protected boundary."""
        policy = Policy(
            version=2,
            include=self.include,
            exclude=self.exclude,
            third_party_modules=self.third_party_modules,
            checkers=Checkers(
                architecture_owner=OwnershipOptions(owners=self.owners),
                architecture_structure=StructureOptions(placements=self.placements),
                architecture_import=ImportOptions(boundaries=self.boundaries),
                architecture_object_model=ObjectModelOptions(paths=self.object_model),
                test_integrity=TestIntegrityOptions(paths=self.test_paths),
                test_deletion=TestDeletionOptions(paths=self.test_paths),
            ),
        )
        target = Path(
            boundary.require_outside(Path(root / ".pluvy" / "pluvy.json"), "workload file")
        )
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                policy.model_dump_json(by_alias=True, exclude_defaults=True, indent=2),
                encoding="utf-8",
            )
        except OSError as error:
            raise WorkloadError(f"cannot write workload file {target}: {error}") from error


class WorkloadGenerator(ABC):
    """Generate deterministic workload roots for one workload family."""

    identifier: ClassVar[str]
    default_sizes: ClassVar[tuple[int, ...]]
    scale_unit: ClassVar[str]

    def supports(self, audit: AuditMode) -> bool:
        """Report whether this workload family can run in the requested audit mode."""
        return audit is AuditMode.ALL

    @abstractmethod
    def prepare(self, context: WorkloadContext, size: int, audit: AuditMode) -> PreparedWorkload:
        """Generate or locate one workload root for the requested scale and audit."""


class SyntheticWorkload(WorkloadGenerator, ABC):
    """Base for deterministic generated source trees with canonical policies."""

    include: ClassVar[tuple[str, ...]] = ("src/*",)
    third_party_modules: ClassVar[tuple[str, ...]] = ()

    def prepare(self, context: WorkloadContext, size: int, audit: AuditMode) -> PreparedWorkload:
        if audit is not AuditMode.ALL:
            raise WorkloadError(f"{self.identifier} workload supports only --audit all")
        root = context.require_outside_root(
            context.artifacts / self.identifier / str(size),
            f"{self.identifier} workload output",
        )
        files = self.artifacts(size)
        actual_scale = self._measure_scale(files)
        if actual_scale != size:
            raise WorkloadError(
                f"{self.identifier} workload cannot generate requested scale {size}: "
                f"minimum generatable scale is {actual_scale} {self.scale_unit}"
            )
        for artifact in files:
            context.boundary.write_file(root / artifact.relative_path, artifact.content)
        WorkloadPolicy.for_sources(self.include, self.third_party_modules).write(
            root, context.boundary
        )
        return PreparedWorkload(
            name=self.identifier,
            scale=actual_scale,
            scale_unit=self.scale_unit,
            audit=audit,
            root=root,
        )

    def _measure_scale(self, files: tuple[WorkloadFile, ...]) -> int:
        return len(files)

    @abstractmethod
    def artifacts(self, size: int) -> tuple[WorkloadFile, ...]:
        """Return every deterministic file for one requested workload scale."""


class RepositoryWorkload(WorkloadGenerator):
    """Audit an existing repository directory without writing into it."""

    identifier = "repository"
    default_sizes = (1,)
    scale_unit = "repositories"

    def supports(self, audit: AuditMode) -> bool:
        return True

    def prepare(self, context: WorkloadContext, size: int, audit: AuditMode) -> PreparedWorkload:
        if size != 1:
            raise WorkloadError("repository workload only supports size 1")
        if not context.root.is_dir():
            raise WorkloadError(f"repository root is not a directory: {context.root}")
        return PreparedWorkload(
            name=self.identifier,
            scale=1,
            scale_unit=self.scale_unit,
            audit=audit,
            root=context.root,
        )


class WorkloadWorkspace:
    """Own the temporary or caller-selected directory holding generated workloads."""

    def __init__(self, output_dir: Path | None = None) -> None:
        self._output_dir = output_dir

    @contextmanager
    def directory(self) -> Iterator[Path]:
        """Yield the artifacts directory and clean a temporary one on context exit."""
        if self._output_dir is None:
            try:
                temporary = tempfile.TemporaryDirectory(prefix="pluvy-performance-")
            except OSError as error:
                raise WorkloadError(
                    f"cannot create temporary workload directory: {error}"
                ) from error
            with temporary as directory:
                yield Path(directory)
            return
        create_workload_directory(self._output_dir)
        yield self._output_dir.resolve()
