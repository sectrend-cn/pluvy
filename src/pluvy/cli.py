"""Read-only command-line gate; 0 means pass, 1 findings, 2 input/tool failure."""

import argparse
import sys
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from pluvy.analysis.timings import RunTimings
from pluvy.diagnostics import (
    AnalysisError,
    Finding,
    GateError,
    Report,
    TimingReport,
)
from pluvy.engine import registry
from pluvy.plugins.builtins import builtin_deletion_gate
from pluvy.plugins.registry import AnalyzerRegistry
from pluvy.policy.models import Policy
from pluvy.policy.selection import CheckerSelection
from pluvy.semantics.usage import USAGE_RULES
from pluvy.snapshots import (
    Selection,
    baseline_sources,
    changed_paths,
    deleted_sources,
    git,
    read_disk,
    read_index,
    sources,
    usage_sources,
)
from pluvy.source import Source


class _Arguments(argparse.Namespace):
    root: str
    config: str
    all_files: bool
    staged: bool
    base: str | None
    format: str
    timings: bool


def _arguments(arguments: list[str] | None) -> _Arguments:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="Source root (repository root for Git modes)")
    parser.add_argument(
        "--config",
        default=".pluvy/pluvy.json",
        help="Policy path relative to root (default: .pluvy/pluvy.json)",
    )
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument(
        "--timings",
        action="store_true",
        help="Report stage durations on stderr and in JSON reports",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--all", dest="all_files", action="store_true", help="Audit all selected files"
    )
    mode.add_argument(
        "--staged",
        action="store_true",
        help="Audit affected definitions/statements in index blobs with index policy",
    )
    mode.add_argument(
        "--base", help="Audit affected definitions/statements plus complete untracked sources"
    )
    options = _Arguments()
    parser.parse_args(arguments, namespace=options)
    return options


def _policy(selection: Selection, path: str) -> tuple[Policy, str | None]:
    """Load the reviewed policy, allowing a read-only absolute file only for --all."""
    candidate = Path(path)
    if ".." in candidate.parts:
        raise GateError("Policy must be a path inside --root")
    if candidate.is_absolute():
        if selection.mode != "all":
            raise GateError("Policy must be a path inside --root")
        return Policy.model_validate_json(_external_policy(candidate)), str(candidate)
    if selection.mode == "staged":
        policy = read_index(selection.root, path)
        changes = git(selection.root, ("diff", "--cached", "--name-only", "-z", "--", path))
        if changes:
            raise GateError("Policy changed in index; review it and run --all before adoption")
    else:
        policy = read_disk(selection.root, path)
    return Policy.model_validate_json(policy), None


def _external_policy(path: Path) -> bytes:
    """Read a policy supplied from outside the audited root without writing it."""
    if not path.is_file():
        raise GateError(f"Policy file not found: {path}")
    try:
        return path.read_bytes()
    except OSError as error:
        raise GateError(f"Policy file is unreadable: {path}") from error


def _sort_key(finding: Finding) -> tuple[str, int, int, str, str]:
    return finding.path, finding.line, finding.column, finding.rule, finding.message


def _report(report: Report, output: str) -> None:
    if output == "json":
        print(report.model_dump_json(indent=2, exclude_none=True))
        return
    for finding in report.findings:
        label = "warning: " if finding.severity == "warning" else ""
        print(
            f"{finding.path}:{finding.line}:{finding.column}: "
            f"{label}{finding.rule}: {finding.message}"
        )
    print(f"Diagnostic scope: {report.scope}.")
    if report.usage_files:
        print(f"Usage reference scope: {report.usage_files} files.")
    if report.disabled_checkers:
        print(f"Disabled checkers: {', '.join(report.disabled_checkers)}")
    if report.external_policy is not None:
        print(f"Policy: {report.external_policy} (read-only input).")
    print(f"Architecture {report.mode}: {report.files} files; {len(report.findings)} findings.")
    if report.timings is not None:
        _report_timings(report.timings)


def _report_timings(timings: TimingReport) -> None:
    """Keep the timing table off stdout so findings stay machine-readable."""
    print("Stage timings:", file=sys.stderr)
    for stage in timings.stages:
        print(f"  {stage.stage} [{stage.language}]: {stage.seconds:.6f}s", file=sys.stderr)


def main(arguments: list[str] | None = None, analyzers: AnalyzerRegistry | None = None) -> int:
    """Require an explicit policy and report empty full audits as configuration errors."""
    options = _arguments(arguments)
    selection = Selection(Path(options.root).resolve(), _mode(options), options.base)
    timings = RunTimings() if options.timings else None
    try:
        report = _audit(selection, options, timings, analyzers)
    except (AnalysisError, GateError, OSError, UnicodeError, ValidationError, ValueError) as error:
        print(f"Architecture gate error: {error}", file=sys.stderr)
        return 2
    _report(report, options.format)
    return int(any(finding.severity == "error" for finding in report.findings))


def _mode(options: _Arguments) -> str:
    """Name the selected Git comparison or full audit."""
    if options.staged:
        return "staged"
    if options.all_files:
        return "all"
    return "base"


def _scope(mode: str) -> Literal["full_files", "affected_definitions_and_statements"]:
    """Report whether the run audited complete files or affected definitions."""
    return "full_files" if mode == "all" else "affected_definitions_and_statements"


def _timing_report(timings: RunTimings | None) -> TimingReport | None:
    """Project accumulated durations only when the caller enabled timing."""
    if timings is None:
        return None
    return timings.report()


def _audit(
    selection: Selection,
    options: _Arguments,
    timings: RunTimings | None,
    analyzers: AnalyzerRegistry | None,
) -> Report:
    """Load the reviewed policy, read sources and evaluate them once."""
    analyzers = analyzers if analyzers is not None else registry()
    policy, external = _policy(selection, options.config)
    analyzers.validate_policy_languages(policy)
    checkers = CheckerSelection(policy)
    inputs = sources(selection, policy, analyzers)
    if not inputs and selection.mode == "all":
        raise GateError("No supported source files selected; check root and policy scope")
    evidence = _usage_evidence(selection, inputs, policy, analyzers, checkers)
    findings = tuple(
        sorted(
            (
                *analyzers.analyze_sources(inputs, policy, evidence, timings),
                *_deletion_findings(selection, inputs, policy, analyzers, checkers),
            ),
            key=_sort_key,
        )
    )
    return Report(
        mode=selection.mode,
        scope=_scope(selection.mode),
        files=len(inputs),
        usage_files=len(evidence),
        findings=findings,
        disabled_checkers=tuple(
            sorted(
                checkers.disabled_checkers(inputs, frozenset(finding.rule for finding in findings))
            )
        ),
        timings=_timing_report(timings),
        external_policy=external,
    )


def _usage_evidence(
    selection: Selection,
    inputs: tuple[Source, ...],
    policy: Policy,
    analyzers: AnalyzerRegistry,
    checkers: CheckerSelection,
) -> tuple[Source, ...]:
    if all(rule in checkers.disabled_for(source) for source in inputs for rule in USAGE_RULES):
        return ()
    return inputs if selection.mode == "all" else usage_sources(selection, policy, analyzers)


def _deletion_findings(
    selection: Selection,
    inputs: tuple[Source, ...],
    policy: Policy,
    analyzers: AnalyzerRegistry,
    checkers: CheckerSelection,
) -> tuple[Finding, ...]:
    if selection.mode == "all":
        return ()
    gate = builtin_deletion_gate()
    if all(rule in checkers.optimistic_disabled() for rule in gate.rule_ids):
        return ()
    changed = changed_paths(selection)
    candidates = gate.candidates(inputs, changed, policy)
    baselines = baseline_sources(selection, tuple(source.path for source in candidates), analyzers)
    deleted = deleted_sources(selection, policy, analyzers)
    return gate.evaluate(deleted, baselines, inputs, changed, checkers)
