"""Closed-world matching of labelled findings against real reports."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict

from pluvy.benchmark.corpus import BenchmarkCase, CaseKind, ExpectedFinding
from pluvy.diagnostics import Finding, Report

Severity = Literal["error", "warning"]


@dataclass(frozen=True)
class FindingKey:
    """The closed-world identity of one expected or observed diagnostic."""

    path: str
    line: int
    rule: str
    severity: Severity


class CaseResult(StrEnum):
    """The case-level classification of one executed case."""

    POSITIVE_HIT = "positive_hit"
    POSITIVE_MISS = "positive_miss"
    NEGATIVE_PASS = "negative_pass"
    NEGATIVE_FALSE_POSITIVE = "negative_false_positive"


@dataclass(frozen=True)
class ScoredCase:
    """One executed case with its matched, missing and unexpected findings."""

    case_id: str
    kind: CaseKind
    result: CaseResult
    matched: tuple[ExpectedFinding, ...]
    missing: tuple[ExpectedFinding, ...]
    unexpected: tuple[Finding, ...]


class DetectionMetrics(BaseModel):
    """Finding-level counts and ratios; undefined ratios stay explicit."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    true_positives: int
    false_positives: int
    false_negatives: int
    precision: float | None
    recall: float | None
    f1: float | None


class CaseMetrics(BaseModel):
    """Case-level positive hits and misses plus negative outcomes."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    positives_hit: int
    positives_missed: int
    negatives_passed: int
    negatives_flagged: int


def score_case(case: BenchmarkCase, report: Report) -> ScoredCase:
    """Match expected and observed findings as multisets on path, line, rule and severity.

    Each observed finding consumes at most one expected finding with the same key,
    while repeated expected keys remain independent entries.
    """
    remaining: dict[FindingKey, list[ExpectedFinding]] = {}
    for expected in case.expected:
        remaining.setdefault(_expected_key(expected), []).append(expected)
    matched: list[ExpectedFinding] = []
    unexpected: list[Finding] = []
    for finding in sorted(report.findings, key=_finding_order):
        candidates = remaining.get(_finding_key(finding))
        if candidates:
            matched.append(candidates.pop(0))
        else:
            unexpected.append(finding)
    leftover = (expected for candidates in remaining.values() for expected in candidates)
    missing = tuple(sorted(leftover, key=_expected_order))
    return ScoredCase(
        case_id=case.case_id,
        kind=case.kind,
        result=_result(case.kind, missing, tuple(unexpected)),
        matched=tuple(sorted(matched, key=_expected_order)),
        missing=missing,
        unexpected=tuple(unexpected),
    )


def detection_metrics(scored: tuple[ScoredCase, ...]) -> DetectionMetrics:
    """Aggregate finding-level counts over successfully executed cases only."""
    true_positives = sum(len(case.matched) for case in scored)
    false_positives = sum(len(case.unexpected) for case in scored)
    false_negatives = sum(len(case.missing) for case in scored)
    return DetectionMetrics(
        true_positives=true_positives,
        false_positives=false_positives,
        false_negatives=false_negatives,
        precision=_ratio(true_positives, true_positives + false_positives),
        recall=_ratio(true_positives, true_positives + false_negatives),
        f1=_ratio(2 * true_positives, 2 * true_positives + false_positives + false_negatives),
    )


def case_metrics(scored: tuple[ScoredCase, ...]) -> CaseMetrics:
    """Aggregate case-level outcomes over successfully executed cases only."""
    return CaseMetrics(
        positives_hit=_count(scored, CaseResult.POSITIVE_HIT),
        positives_missed=_count(scored, CaseResult.POSITIVE_MISS),
        negatives_passed=_count(scored, CaseResult.NEGATIVE_PASS),
        negatives_flagged=_count(scored, CaseResult.NEGATIVE_FALSE_POSITIVE),
    )


def _result(
    kind: CaseKind, missing: tuple[ExpectedFinding, ...], unexpected: tuple[Finding, ...]
) -> CaseResult:
    if kind is CaseKind.BAD:
        return CaseResult.POSITIVE_MISS if missing else CaseResult.POSITIVE_HIT
    return CaseResult.NEGATIVE_FALSE_POSITIVE if unexpected else CaseResult.NEGATIVE_PASS


def _count(scored: tuple[ScoredCase, ...], result: CaseResult) -> int:
    return sum(1 for case in scored if case.result is result)


def _ratio(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return numerator / denominator


def _expected_key(expected: ExpectedFinding) -> FindingKey:
    return FindingKey(expected.path, expected.line, expected.rule, expected.severity)


def _finding_key(finding: Finding) -> FindingKey:
    return FindingKey(finding.path, finding.line, finding.rule, finding.severity)


def _key_order(key: FindingKey) -> tuple[str, int, str, str]:
    return key.path, key.line, key.rule, key.severity


def _expected_order(expected: ExpectedFinding) -> tuple[str, int, str, str]:
    return _key_order(_expected_key(expected))


def _finding_order(finding: Finding) -> tuple[str, int, int, str, str]:
    return finding.path, finding.line, finding.column, finding.rule, finding.severity
