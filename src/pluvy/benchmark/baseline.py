"""Semantic baseline snapshots and strict report, finding, exit-code and stderr comparison."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from pluvy.benchmark.workloads import AuditMode
from pluvy.diagnostics import Finding, Report


class BaselineError(Exception):
    """A semantic baseline file or comparison selection that cannot be used."""


class _Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class SemanticCapture(_Entry):
    """Exact findings, exit status and stderr of one audited workload scale."""

    workload: str
    scale: int
    audit: AuditMode
    report: Report
    exit_code: int
    stderr: str

    @property
    def key(self) -> tuple[str, int, str]:
        return self.workload, self.scale, self.audit.value


class SemanticBaseline(_Entry):
    """A saved semantic capture set keyed uniquely by workload, scale and audit."""

    captures: tuple[SemanticCapture, ...]

    @model_validator(mode="after")
    def _unique_captures(self) -> Self:
        keys = [capture.key for capture in self.captures]
        if len(keys) != len(set(keys)):
            raise ValueError("semantic baseline captures must be unique by workload, scale, audit")
        return self

    @classmethod
    def from_captures(cls, captures: tuple[SemanticCapture, ...]) -> SemanticBaseline:
        """Sort captures deterministically before validating uniqueness."""
        ordered = tuple(sorted(captures, key=_capture_order))
        return cls(captures=ordered)

    @classmethod
    def load(cls, path: Path) -> SemanticBaseline:
        """Read and strictly validate one external semantic baseline file."""
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            raise BaselineError(f"cannot read semantic baseline {path}: {error}") from error
        try:
            return cls.model_validate_json(text)
        except ValidationError as error:
            raise BaselineError(f"invalid semantic baseline {path}: {error}") from error

    def save(self, path: Path) -> None:
        """Write the baseline as pretty JSON to a caller-selected path."""
        target = Path(path)
        try:
            target.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        except OSError as error:
            raise BaselineError(f"cannot write semantic baseline {path}: {error}") from error

    def compare(self, current: SemanticBaseline) -> SemanticComparison:
        """Compare every capture against the saved baseline using canonical findings and reports."""
        baseline_by_key = {capture.key: capture for capture in self.captures}
        current_by_key = {capture.key: capture for capture in current.captures}
        if baseline_by_key.keys() != current_by_key.keys():
            missing = sorted(baseline_by_key.keys() - current_by_key.keys())
            added = sorted(current_by_key.keys() - baseline_by_key.keys())
            raise BaselineError(
                f"semantic baseline selection differs: missing={missing}, added={added}"
            )
        differences = tuple(
            _compare_capture(baseline_by_key[key], current_by_key[key])
            for key in sorted(baseline_by_key)
        )
        return SemanticComparison(
            equal=all(difference.equal for difference in differences),
            differences=differences,
        )


class SemanticDifference(_Entry):
    """Differences between one baseline capture and the current capture."""

    workload: str
    scale: int
    audit: AuditMode
    equal: bool
    report_changed: bool
    baseline_mode: str
    current_mode: str
    baseline_scope: Literal["full_files", "affected_definitions_and_statements"]
    current_scope: Literal["full_files", "affected_definitions_and_statements"]
    baseline_files: int
    current_files: int
    baseline_usage_files: int
    current_usage_files: int
    baseline_disabled_checkers: tuple[str, ...]
    current_disabled_checkers: tuple[str, ...]
    added_findings: tuple[Finding, ...]
    missing_findings: tuple[Finding, ...]
    exit_code_changed: bool
    baseline_exit_code: int
    current_exit_code: int
    stderr_changed: bool
    baseline_stderr: str
    current_stderr: str


class SemanticComparison(_Entry):
    """Aggregate strict semantic comparison over every selected workload capture."""

    equal: bool
    differences: tuple[SemanticDifference, ...]


def render_comparison_text(comparison: SemanticComparison) -> str:
    """Render semantic comparison findings, exit-code and stderr changes clearly."""
    lines = [f"Semantic comparison: {'equal' if comparison.equal else 'differences found'}"]
    for difference in comparison.differences:
        label = f"{difference.workload} scale={difference.scale} audit={difference.audit.value}"
        if difference.equal:
            lines.append(f"{label}: identical")
            continue
        lines.append(f"{label}: differences")
        if difference.report_changed:
            lines.extend(_report_change_lines(difference))
        if difference.exit_code_changed:
            lines.append(
                f"  exit code changed: {difference.baseline_exit_code} -> "
                f"{difference.current_exit_code}"
            )
        if difference.stderr_changed:
            lines.append("  stderr changed:")
            lines.append(f"    baseline: {difference.baseline_stderr!r}")
            lines.append(f"    current: {difference.current_stderr!r}")
        for missing in difference.missing_findings:
            lines.append(f"  missing finding: {_finding_text(missing)}")
        for added in difference.added_findings:
            lines.append(f"  added finding: {_finding_text(added)}")
    return "\n".join(lines)


def _report_change_lines(difference: SemanticDifference) -> list[str]:
    lines = ["  report changed:"]
    if difference.baseline_mode != difference.current_mode:
        lines.append(f"    mode: {difference.baseline_mode!r} -> {difference.current_mode!r}")
    if difference.baseline_scope != difference.current_scope:
        lines.append(f"    scope: {difference.baseline_scope!r} -> {difference.current_scope!r}")
    if difference.baseline_files != difference.current_files:
        lines.append(f"    files: {difference.baseline_files} -> {difference.current_files}")
    if difference.baseline_usage_files != difference.current_usage_files:
        lines.append(
            f"    usage_files: {difference.baseline_usage_files} -> "
            f"{difference.current_usage_files}"
        )
    if difference.baseline_disabled_checkers != difference.current_disabled_checkers:
        lines.append(
            f"    disabled_checkers: {difference.baseline_disabled_checkers!r} -> "
            f"{difference.current_disabled_checkers!r}"
        )
    return lines


def _capture_order(capture: SemanticCapture) -> tuple[str, int, str]:
    return capture.key


def _compare_capture(baseline: SemanticCapture, current: SemanticCapture) -> SemanticDifference:
    missing, added = _findings_difference(baseline.report.findings, current.report.findings)
    report_changed = _report_changed(baseline.report, current.report)
    exit_changed = baseline.exit_code != current.exit_code
    stderr_changed = baseline.stderr != current.stderr
    equal = (
        not missing and not added and not report_changed and not exit_changed and not stderr_changed
    )
    return SemanticDifference(
        workload=baseline.workload,
        scale=baseline.scale,
        audit=baseline.audit,
        equal=equal,
        report_changed=report_changed,
        baseline_mode=baseline.report.mode,
        current_mode=current.report.mode,
        baseline_scope=baseline.report.scope,
        current_scope=current.report.scope,
        baseline_files=baseline.report.files,
        current_files=current.report.files,
        baseline_usage_files=baseline.report.usage_files,
        current_usage_files=current.report.usage_files,
        baseline_disabled_checkers=baseline.report.disabled_checkers,
        current_disabled_checkers=current.report.disabled_checkers,
        added_findings=added,
        missing_findings=missing,
        exit_code_changed=exit_changed,
        baseline_exit_code=baseline.exit_code,
        current_exit_code=current.exit_code,
        stderr_changed=stderr_changed,
        baseline_stderr=baseline.stderr,
        current_stderr=current.stderr,
    )


def _report_changed(baseline: Report, current: Report) -> bool:
    return (
        baseline.mode != current.mode
        or baseline.scope != current.scope
        or baseline.files != current.files
        or baseline.usage_files != current.usage_files
        or baseline.disabled_checkers != current.disabled_checkers
    )


def _finding_identity(finding: Finding) -> tuple[str, int, int, str, str, str, str]:
    return (
        finding.path,
        finding.line,
        finding.column,
        finding.rule,
        finding.message,
        finding.severity,
        finding.scope,
    )


def _findings_difference(
    baseline: tuple[Finding, ...], current: tuple[Finding, ...]
) -> tuple[tuple[Finding, ...], tuple[Finding, ...]]:
    old = tuple(sorted(baseline, key=_finding_identity))
    new = tuple(sorted(current, key=_finding_identity))
    missing: list[Finding] = []
    added: list[Finding] = []
    old_index = 0
    new_index = 0
    while old_index < len(old) and new_index < len(new):
        old_key = _finding_identity(old[old_index])
        new_key = _finding_identity(new[new_index])
        if old_key == new_key:
            old_index += 1
            new_index += 1
        elif new_key < old_key:
            added.append(new[new_index])
            new_index += 1
        else:
            missing.append(old[old_index])
            old_index += 1
    missing.extend(old[old_index:])
    added.extend(new[new_index:])
    return tuple(missing), tuple(added)


def _finding_text(finding: Finding) -> str:
    return (
        f"{finding.path}:{finding.line}:{finding.column} {finding.rule} "
        f"[{finding.severity}] scope={finding.scope} {finding.message}"
    )
