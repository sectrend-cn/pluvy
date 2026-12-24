"""Read-only command-line gate; 0 means pass, 1 findings, 2 input/tool failure."""

import argparse
import importlib.metadata
import sys
from pathlib import Path

from pydantic import ValidationError

from pluvy.analysis.session import AnalysisSession
from pluvy.diagnostics import AnalysisError, Finding, GateError, Report
from pluvy.engine import registry
from pluvy.plugins.registry import AnalyzerRegistry
from pluvy.policy.models import Policy
from pluvy.policy.validation import configured_module_warnings, pattern_warnings
from pluvy.semantics.testing.gate import TestDeletionGate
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


def _arguments(arguments: list[str] | None) -> _Arguments:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--root", default=".", help="Source root (repository root for Git modes)")
    parser.add_argument(
        "--config",
        default=".pluvy/pluvy.json",
        help="Policy path relative to root (default: .pluvy/pluvy.json)",
    )
    parser.add_argument("--format", choices=("text", "json"), default="text")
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
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"pluvy {importlib.metadata.version('pluvy')}",
        help="Show the installed pluvy version and exit",
    )
    options = _Arguments()
    parser.parse_args(arguments, namespace=options)
    return options


def _policy(selection: Selection, path: str) -> Policy:
    if Path(path).is_absolute() or ".." in Path(path).parts:
        raise GateError("Policy must be a path inside --root")
    path = Path(path).as_posix()
    if selection.mode == "staged":
        policy = read_index(selection.root, path)
        changes = git(selection.root, ("diff", "--cached", "--name-only", "--no-renames", "-z"))
        if path.encode("utf-8") in changes.split(b"\0"):
            raise GateError("Policy changed in index; review it and run --all before adoption")
    else:
        policy = read_disk(selection.root, path)
    return Policy.model_validate_json(policy)


def _sort_key(finding: Finding) -> tuple[str, int, int, str, str]:
    return finding.path, finding.line, finding.column, finding.rule, finding.message


_CONTROL_ESCAPES: dict[int, str] = {code: repr(chr(code))[1:-1] for code in (*range(0x20), 0x7F)}


def _printable(value: str) -> str:
    return value.translate(_CONTROL_ESCAPES)


def _report(report: Report, output: str) -> None:
    if output == "json":
        print(report.model_dump_json(indent=2))
        return
    for finding in report.findings:
        label = "warning: " if finding.severity == "warning" else ""
        print(
            f"{_printable(finding.path)}:{finding.line}:{finding.column}: "
            f"{label}{finding.rule}: {_printable(finding.message)}"
        )
    print(f"Diagnostic scope: {report.scope}.")
    if report.usage_files:
        print(f"Usage reference scope: {report.usage_files} files.")
    if report.disabled_checkers:
        print(f"Disabled checkers: {', '.join(report.disabled_checkers)}")
    print(f"Architecture {report.mode}: {report.files} files; {len(report.findings)} findings.")


def main(arguments: list[str] | None = None, analyzers: AnalyzerRegistry | None = None) -> int:
    """Require an explicit policy and report empty full audits as configuration errors."""
    options = _arguments(arguments)
    mode = "staged" if options.staged else "all" if options.all_files else "base"
    selection = Selection(Path(options.root).resolve(), mode, options.base)
    try:
        analyzers = analyzers if analyzers is not None else registry()
        policy = _policy(selection, options.config)
        inputs = sources(selection, policy, analyzers)
        if not inputs and mode == "all":
            raise GateError("No supported source files selected; check root and policy scope")
        evidence = _usage_evidence(selection, inputs, policy, analyzers)
        validation = _validation_findings(selection, inputs, policy, options.config)
        session = AnalysisSession(policy)
        analyzed = analyzers.analyze_sources(inputs, policy, evidence, session)
        module_validation = _configured_module_findings(selection, policy, options.config, session)
        findings = tuple(
            sorted(
                (
                    *validation,
                    *analyzed,
                    *module_validation,
                    *_deletion_findings(selection, inputs, policy, analyzers, session),
                ),
                key=_sort_key,
            )
        )
        report = Report(
            mode=mode,
            scope="full_files" if mode == "all" else "affected_definitions_and_statements",
            files=len(inputs),
            usage_files=len(evidence),
            findings=findings,
            disabled_checkers=tuple(sorted(policy.checkers.disabled_checkers())),
        )
        _report(report, options.format)
    except (AnalysisError, GateError, OSError, UnicodeError, ValidationError, ValueError) as error:
        print(f"Architecture gate error: {error}", file=sys.stderr)
        return 2
    return int(any(finding.severity == "error" for finding in report.findings))


def _validation_findings(
    selection: Selection,
    inputs: tuple[Source, ...],
    policy: Policy,
    config_path: str,
) -> tuple[Finding, ...]:
    if selection.mode != "all":
        return ()
    return pattern_warnings(
        policy,
        config_path,
        tuple(source.path for source in inputs),
    )


def _configured_module_findings(
    selection: Selection,
    policy: Policy,
    config_path: str,
    session: AnalysisSession,
) -> tuple[Finding, ...]:
    if selection.mode != "all":
        return ()
    return configured_module_warnings(
        policy,
        config_path,
        session.configured_module_usage.matched_modules(),
    )


def _usage_evidence(
    selection: Selection, inputs: tuple[Source, ...], policy: Policy, analyzers: AnalyzerRegistry
) -> tuple[Source, ...]:
    if not inputs or not analyzers.needs_usage(inputs, policy):
        return ()
    return inputs if selection.mode == "all" else usage_sources(selection, policy, analyzers)


def _deletion_findings(
    selection: Selection,
    inputs: tuple[Source, ...],
    policy: Policy,
    analyzers: AnalyzerRegistry,
    session: AnalysisSession,
) -> tuple[Finding, ...]:
    if selection.mode == "all":
        return ()
    gate = TestDeletionGate(analyzers, session=session)
    if all(rule in policy.checkers.disabled_rules() for rule in gate.rule_ids):
        return ()
    changed = changed_paths(selection)
    candidates = gate.candidates(inputs, changed, policy)
    baselines = baseline_sources(selection, tuple(source.path for source in candidates), analyzers)
    deleted = deleted_sources(selection, policy, analyzers)
    return gate.evaluate(deleted, baselines, inputs, changed, policy)
