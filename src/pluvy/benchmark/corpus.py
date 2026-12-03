"""Strict benchmark corpus manifests and case loading."""

import os
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from pluvy.diagnostics import GateError
from pluvy.engine import registry
from pluvy.plugins.builtins import builtin_analyzers
from pluvy.plugins.registry import AnalyzerRegistry
from pluvy.policy.models import Policy
from pluvy.snapshots import read_disk, selected

MANIFEST_NAME = "case.json"
POLICY_PATH = Path(".pluvy") / "pluvy.json"


class CorpusError(Exception):
    """A corpus contract violation that must fail the run instead of scoring."""


class CaseKind(StrEnum):
    """Whether a case must stay clean or must match its labelled findings."""

    GOOD = "good"
    BAD = "bad"


class ExpectedFinding(BaseModel):
    """One human-labelled diagnostic identity that a case must produce."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    path: str
    line: int = Field(ge=1)
    rule: str
    severity: Literal["error", "warning"] = "error"

    @field_validator("rule")
    @classmethod
    def _rule_required(cls, value: str) -> str:
        if not value:
            raise ValueError("expected rule must not be empty")
        return value


class CaseManifest(BaseModel):
    """The strict on-disk contract of one benchmark case."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    version: int = Field(ge=1, le=1)
    kind: CaseKind
    pair: str
    expected: tuple[ExpectedFinding, ...]

    @field_validator("pair")
    @classmethod
    def _pair_required(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("pair must not be empty")
        return value

    @model_validator(mode="after")
    def _expected_matches_kind(self) -> Self:
        if self.kind is CaseKind.GOOD and self.expected:
            raise ValueError("good cases must not declare expected findings")
        if self.kind is CaseKind.BAD and not self.expected:
            raise ValueError("bad cases must declare at least one expected finding")
        keys = [(item.path, item.line, item.rule, item.severity) for item in self.expected]
        if len(set(keys)) != len(keys):
            raise ValueError("expected findings must not repeat a match key")
        return self


@dataclass(frozen=True)
class BenchmarkCase:
    """One loaded case rooted at its manifest directory."""

    case_id: str
    root: Path
    kind: CaseKind
    pair: str
    expected: tuple[ExpectedFinding, ...]


@lru_cache(maxsize=1)
def registered_rules() -> frozenset[str]:
    """Read diagnostic identities from the real analyzer registration."""
    return frozenset(rule for analyzer in builtin_analyzers() for rule in analyzer.rule_ids)


@dataclass(frozen=True)
class CaseSources:
    """The case policy and CLI registry that decide which labelled sources are audited."""

    case_id: str
    root: Path
    policy: Policy
    analyzers: AnalyzerRegistry

    def validate(self, expected: ExpectedFinding) -> ExpectedFinding:
        """Require one label to address a selected UTF-8 source line in this case."""
        if expected.rule not in registered_rules():
            raise CorpusError(f"{self.case_id}: unknown diagnostic id {expected.rule!r}")
        _validate_path(self.case_id, self.root, expected.path)
        if not selected(expected.path, self.policy, self.analyzers):
            raise CorpusError(f"{self.case_id}: {expected.path!r} is outside the selected sources")
        _validate_line(self.case_id, self.root, expected)
        return expected


def case_sources(case_id: str, case_root: Path) -> CaseSources:
    """Read the case policy with the CLI reader and compose the same analyzer registry."""
    return CaseSources(case_id, case_root, _policy(case_id, case_root), registry())


def corpus_cases(root: Path) -> tuple[BenchmarkCase, ...]:
    """Load every manifest below ``root`` and validate its labels against the real audit."""
    corpus_root = Path(root).resolve()
    if not corpus_root.is_dir():
        raise CorpusError(f"Corpus root is not a directory: {corpus_root}")
    manifests = _manifest_paths(corpus_root)
    if not manifests:
        raise CorpusError(f"No {MANIFEST_NAME} files below corpus root: {corpus_root}")
    return tuple(_load_case(corpus_root, manifest) for manifest in manifests)


def _manifest_paths(corpus_root: Path) -> tuple[Path, ...]:
    manifests: list[Path] = []
    for directory, _, filenames in os.walk(corpus_root, onerror=_enumeration_failure):
        manifests.extend(Path(directory) / name for name in filenames if name == MANIFEST_NAME)
    return tuple(sorted(manifests))


def _enumeration_failure(error: OSError) -> None:
    raise CorpusError(f"Could not enumerate corpus directory: {error}") from error


def _load_case(corpus_root: Path, manifest_path: Path) -> BenchmarkCase:
    case_root = manifest_path.parent
    case_id = case_root.relative_to(corpus_root).as_posix()
    manifest = _manifest(case_id, manifest_path)
    if not (case_root / POLICY_PATH).is_file():
        raise CorpusError(f"{case_id}: missing {POLICY_PATH.as_posix()}")
    sources = case_sources(case_id, case_root)
    expected = tuple(sources.validate(item) for item in manifest.expected)
    return BenchmarkCase(
        case_id=case_id,
        root=case_root,
        kind=manifest.kind,
        pair=manifest.pair,
        expected=expected,
    )


def _manifest(case_id: str, manifest_path: Path) -> CaseManifest:
    try:
        text = manifest_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        raise CorpusError(f"{case_id}: cannot read manifest: {error}") from error
    try:
        return CaseManifest.model_validate_json(text)
    except ValidationError as error:
        raise CorpusError(f"{case_id}: invalid manifest: {error}") from error


def _policy(case_id: str, case_root: Path) -> Policy:
    try:
        content = read_disk(case_root, POLICY_PATH.as_posix())
    except (OSError, UnicodeError, GateError) as error:
        raise CorpusError(f"{case_id}: cannot read {POLICY_PATH.as_posix()}: {error}") from error
    try:
        return Policy.model_validate_json(content)
    except ValueError as error:
        raise CorpusError(f"{case_id}: invalid {POLICY_PATH.as_posix()}: {error}") from error


def _validate_path(case_id: str, case_root: Path, value: str) -> None:
    path = PurePosixPath(value)
    normalized = path.as_posix() == value and "\\" not in value
    parts = path.parts
    if path.is_absolute() or not normalized or any(part in ("", ".", "..") for part in parts):
        raise CorpusError(
            f"{case_id}: expected path must be a normalized relative POSIX path: {value!r}"
        )
    if not (case_root / path).is_file():
        raise CorpusError(f"{case_id}: expected path does not exist: {value!r}")


def _validate_line(case_id: str, case_root: Path, expected: ExpectedFinding) -> None:
    try:
        content = read_disk(case_root, expected.path).decode("utf-8")
    except (OSError, UnicodeError, GateError) as error:
        raise CorpusError(
            f"{case_id}: cannot read expected source {expected.path!r}: {error}"
        ) from error
    lines = content.count("\n") + int(bool(content) and not content.endswith("\n"))
    if expected.line > lines:
        raise CorpusError(
            f"{case_id}: expected line {expected.line} is outside {expected.path!r} ({lines} lines)"
        )
