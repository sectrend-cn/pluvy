"""Deterministic benchmark report contracts and text rendering."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from pluvy.benchmark.corpus import BenchmarkCase, CaseKind, ExpectedFinding
from pluvy.benchmark.execution import CaseFailure, CaseOutcome
from pluvy.benchmark.scoring import (
    CaseMetrics,
    CaseResult,
    DetectionMetrics,
    ScoredCase,
    case_metrics,
    detection_metrics,
    score_case,
)
from pluvy.diagnostics import Finding


class _Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CaseSummary(_Entry):
    """The outcome of one case, either scored or rejected before scoring."""

    case: str
    kind: CaseKind
    pair: str
    result: CaseResult | None = None
    matched: tuple[ExpectedFinding, ...] = ()
    missing: tuple[ExpectedFinding, ...] = ()
    unexpected: tuple[Finding, ...] = ()
    error: str | None = None


class MetricsSummary(_Entry):
    """Finding-level and case-level metrics over scored cases."""

    findings: DetectionMetrics
    cases: CaseMetrics


class BenchmarkReport(_Entry):
    """One complete deterministic benchmark report."""

    corpus: str
    complete: bool
    cases: tuple[CaseSummary, ...]
    metrics: MetricsSummary


def build_report(corpus_root: Path, outcomes: tuple[CaseOutcome, ...]) -> BenchmarkReport:
    """Score each executed case once and compose details with aggregate metrics."""
    scored: list[ScoredCase] = []
    summaries: list[CaseSummary] = []
    for outcome in outcomes:
        if isinstance(outcome, CaseFailure):
            summaries.append(_failure_summary(outcome))
            continue
        result = score_case(outcome.case, outcome.report)
        scored.append(result)
        summaries.append(_scored_summary(outcome.case, result))
    return BenchmarkReport(
        corpus=corpus_root.as_posix(),
        complete=bool(outcomes) and len(scored) == len(outcomes),
        cases=tuple(sorted(summaries, key=_case_order)),
        metrics=MetricsSummary(
            findings=detection_metrics(tuple(scored)),
            cases=case_metrics(tuple(scored)),
        ),
    )


def render_text(report: BenchmarkReport) -> str:
    """Render the report as deterministic human-readable lines."""
    lines = [f"Benchmark corpus: {report.corpus}"]
    for case in report.cases:
        lines.extend(_case_lines(case))
    lines.append(_findings_line(report.metrics.findings))
    lines.append(_cases_line(report.metrics.cases))
    lines.append(f"Benchmark complete: {'yes' if report.complete else 'no'}")
    return "\n".join(lines)


def _failure_summary(outcome: CaseFailure) -> CaseSummary:
    return CaseSummary(
        case=outcome.case.case_id,
        kind=outcome.case.kind,
        pair=outcome.case.pair,
        error=outcome.detail,
    )


def _scored_summary(case: BenchmarkCase, scored: ScoredCase) -> CaseSummary:
    return CaseSummary(
        case=scored.case_id,
        kind=scored.kind,
        pair=case.pair,
        result=scored.result,
        matched=scored.matched,
        missing=scored.missing,
        unexpected=scored.unexpected,
    )


def _case_order(summary: CaseSummary) -> str:
    return summary.case


def _case_lines(case: CaseSummary) -> list[str]:
    if case.error is not None:
        return [f"{case.case} [{case.kind}]: error: {case.error}"]
    lines = [f"{case.case} [{case.kind}]: {case.result}"]
    for matched in case.matched:
        lines.append(
            f"  matched: {_location(matched.path, matched.line)} "
            f"{matched.rule} [{matched.severity}]"
        )
    for missing in case.missing:
        lines.append(
            f"  missing: {_location(missing.path, missing.line)} "
            f"{missing.rule} [{missing.severity}]"
        )
    for observed in case.unexpected:
        lines.append(
            f"  unexpected: {observed.path}:{observed.line}:{observed.column} "
            f"{observed.rule} [{observed.severity}] {observed.message}"
        )
    return lines


def _location(path: str, line: int) -> str:
    return f"{path}:{line}"


def _findings_line(metrics: DetectionMetrics) -> str:
    return (
        f"Findings: TP {metrics.true_positives}, FP {metrics.false_positives}, "
        f"FN {metrics.false_negatives}; precision {_metric(metrics.precision)}, "
        f"recall {_metric(metrics.recall)}, F1 {_metric(metrics.f1)}"
    )


def _cases_line(metrics: CaseMetrics) -> str:
    return (
        f"Cases: positives hit {metrics.positives_hit}, missed {metrics.positives_missed}; "
        f"negatives passed {metrics.negatives_passed}, flagged {metrics.negatives_flagged}"
    )


def _metric(value: float | None) -> str:
    if value is None:
        return "undefined"
    return f"{value:.3f}"
