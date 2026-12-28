"""Strict benchmark corpus manifests and case loading."""

import os
import re
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from pluvy.diagnostics import GateError
from pluvy.engine import registry
from pluvy.external_semantics.declarations import ExternalProfile
from pluvy.plugins.builtins import builtin_analyzers, builtin_deletion_gate
from pluvy.plugins.registry import AnalyzerRegistry
from pluvy.policy.models import Policy
from pluvy.policy.validation import POLICY_WARNING_RULES
from pluvy.snapshots import read_disk, selected

MANIFEST_NAME = "case.json"
POLICY_PATH = Path(".pluvy") / "pluvy.json"
_EXTERNAL_SEMANTICS_RULE = "policy.external_semantics"
_EXTERNAL_SEMANTICS_DIRECTORY = PurePosixPath(
    (POLICY_PATH.parent / "external_semantics").as_posix()
)
_PROFILE_ID = re.compile(r"[a-z][a-z0-9-]*")
BASELINE_TREE = "before"
CURRENT_TREE = "after"


class CorpusError(Exception):
    """A corpus contract violation that must fail the run instead of scoring."""


class CaseKind(StrEnum):
    """Whether a case must stay clean or must match its labelled findings."""

    GOOD = "good"
    BAD = "bad"


class CaseMode(StrEnum):
    """Which Pluvy audit a case replays: a full audit or a change against a baseline."""

    ALL = "all"
    BASE = "base"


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
    mode: CaseMode = CaseMode.ALL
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
        return self


@dataclass(frozen=True)
class BenchmarkCase:
    """One loaded case whose ``root`` is the audited project tree.

    A full-audit case audits its manifest directory. A change case audits its
    ``after`` tree against the ``before`` tree held in ``baseline``.
    """

    case_id: str
    root: Path
    kind: CaseKind
    pair: str
    expected: tuple[ExpectedFinding, ...]
    baseline: Path | None = None


@lru_cache(maxsize=1)
def registered_rules() -> frozenset[str]:
    """Read diagnostic identities from the real analyzer registration."""
    return frozenset(rule for analyzer in builtin_analyzers() for rule in analyzer.rule_ids)


@lru_cache(maxsize=1)
def run_level_rules() -> frozenset[str]:
    """Read diagnostic identities that only changed audits report, outside analyzers."""
    return frozenset(builtin_deletion_gate().rule_ids)


def evaluable_rules() -> frozenset[str]:
    """Every diagnostic identity a corpus case can label in some audit mode."""
    return registered_rules() | run_level_rules() | POLICY_WARNING_RULES


@dataclass(frozen=True)
class CaseSources:
    """The case policy and CLI registry that decide which labelled sources are audited."""

    case_id: str
    root: Path
    policy: Policy
    analyzers: AnalyzerRegistry
    baseline: Path | None = None

    def validate(self, expected: ExpectedFinding) -> ExpectedFinding:
        """Require one label to address a selected UTF-8 source line in this case.

        A change case may also label run-level findings. Those follow the gate's own
        path globs instead of file selection, and a deleted file exists only in the
        baseline tree, so its line is bounded by that baseline source.
        """
        if self.baseline is not None and expected.rule in run_level_rules():
            tree = _label_tree(self.case_id, (self.root, self.baseline), expected.path)
            _validate_line(self.case_id, tree, expected)
            return expected
        if self._is_external_semantics_warning(expected):
            return self._validate_external_semantics(expected)
        if self._is_policy_warning(expected):
            return self._validate_policy_warning(expected)
        if expected.rule not in registered_rules():
            raise CorpusError(f"{self.case_id}: unknown diagnostic id {expected.rule!r}")
        _validate_path(self.case_id, self.root, expected.path)
        if not selected(expected.path, self.policy, self.analyzers):
            raise CorpusError(f"{self.case_id}: {expected.path!r} is outside the selected sources")
        _validate_line(self.case_id, self.root, expected)
        return expected

    def _is_external_semantics_warning(self, expected: ExpectedFinding) -> bool:
        return (
            self.baseline is None
            and expected.rule == _EXTERNAL_SEMANTICS_RULE
            and expected.severity == "warning"
        )

    def _validate_external_semantics(self, expected: ExpectedFinding) -> ExpectedFinding:
        profile_id = _profile_id(self.case_id, expected.path)
        _validate_path(self.case_id, self.root, expected.path)
        profile = _external_profile(self.case_id, self.root, expected.path)
        if profile.id != profile_id:
            raise CorpusError(
                f"{self.case_id}: external semantic profile {expected.path!r} "
                f"id {profile.id!r} does not match {profile_id!r}"
            )
        _validate_line(self.case_id, self.root, expected)
        return expected

    def _is_policy_warning(self, expected: ExpectedFinding) -> bool:
        return (
            self.baseline is None
            and expected.rule in POLICY_WARNING_RULES
            and expected.path == POLICY_PATH.as_posix()
            and expected.severity == "warning"
        )

    def _validate_policy_warning(self, expected: ExpectedFinding) -> ExpectedFinding:
        _validate_path(self.case_id, self.root, expected.path)
        _validate_line(self.case_id, self.root, expected)
        return expected


def case_sources(case_id: str, case_root: Path, baseline: Path | None = None) -> CaseSources:
    """Read the case policy with the CLI reader and compose the same analyzer registry."""
    return CaseSources(case_id, case_root, _policy(case_id, case_root), registry(), baseline)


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
    current, baseline = _trees(case_id, case_root, manifest.mode)
    if not (current / POLICY_PATH).is_file():
        policy = (current / POLICY_PATH).relative_to(case_root).as_posix()
        raise CorpusError(f"{case_id}: missing {policy}")
    sources = case_sources(case_id, current, baseline)
    expected = tuple(sources.validate(item) for item in manifest.expected)
    return BenchmarkCase(
        case_id=case_id,
        root=current,
        kind=manifest.kind,
        pair=manifest.pair,
        expected=expected,
        baseline=baseline,
    )


def _trees(case_id: str, case_root: Path, mode: CaseMode) -> tuple[Path, Path | None]:
    """Return the audited tree and, for a change case, its committed baseline tree."""
    if mode is not CaseMode.BASE:
        return case_root, None
    current = case_root / CURRENT_TREE
    baseline = case_root / BASELINE_TREE
    for tree in (baseline, current):
        if not tree.is_dir():
            raise CorpusError(f"{case_id}: change cases require a {tree.name}/ directory")
    return current, baseline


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
    _validate_syntax(case_id, value)
    if not (case_root / value).is_file():
        raise CorpusError(f"{case_id}: expected path does not exist: {value!r}")


def _label_tree(case_id: str, trees: tuple[Path, Path], value: str) -> Path:
    """Return the first tree, current before baseline, that holds the labelled file."""
    _validate_syntax(case_id, value)
    for tree in trees:
        if (tree / value).is_file():
            return tree
    raise CorpusError(f"{case_id}: expected path does not exist in either tree: {value!r}")


def _validate_syntax(case_id: str, value: str) -> None:
    path = PurePosixPath(value)
    normalized = path.as_posix() == value and "\\" not in value
    parts = path.parts
    if path.is_absolute() or not normalized or any(part in ("", ".", "..") for part in parts):
        raise CorpusError(
            f"{case_id}: expected path must be a normalized relative POSIX path: {value!r}"
        )


def _profile_id(case_id: str, value: str) -> str:
    _validate_syntax(case_id, value)
    path = PurePosixPath(value)
    profile_id = path.name[:-5] if path.name.endswith(".json") else ""
    if path.parent != _EXTERNAL_SEMANTICS_DIRECTORY or _PROFILE_ID.fullmatch(profile_id) is None:
        raise CorpusError(
            f"{case_id}: policy.external_semantics must target "
            f"{_EXTERNAL_SEMANTICS_DIRECTORY.as_posix()}/<id>.json: {value!r}"
        )
    return profile_id


def _external_profile(case_id: str, case_root: Path, path: str) -> ExternalProfile:
    try:
        content = read_disk(case_root, path)
    except (OSError, UnicodeError, GateError) as error:
        raise CorpusError(f"{case_id}: cannot read expected source {path!r}: {error}") from error
    try:
        return ExternalProfile.model_validate_json(content)
    except ValidationError as error:
        raise CorpusError(
            f"{case_id}: invalid external semantic profile {path!r}: {error}"
        ) from error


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
