"""Benchmark scoring, metrics aggregation and report composition contracts."""

from pathlib import Path

import pytest
from test_benchmark import (
    _CORPUS,
    _expected,
    _good_manifest,
    _write_case,
)

from pluvy.benchmark.corpus import (
    BenchmarkCase,
    CaseKind,
    ExpectedFinding,
    corpus_cases,
)
from pluvy.benchmark.execution import CaseFailure, CaseRun, execute_corpus
from pluvy.benchmark.report import build_report, render_text
from pluvy.benchmark.scoring import (
    CaseMetrics,
    CaseResult,
    DetectionMetrics,
    Severity,
    case_metrics,
    detection_metrics,
    score_case,
)
from pluvy.diagnostics import Finding, Report


def _finding(line: int = 1, severity: Severity = "error") -> Finding:
    return Finding(
        path="src/module.py",
        line=line,
        column=1,
        rule="imports.wildcard",
        message="Import explicit supported names",
        severity=severity,
    )


def _report(*findings: Finding) -> Report:
    return Report(mode="all", files=1, findings=findings)


def _case(
    kind: CaseKind, expected: tuple[ExpectedFinding, ...] = (), case_id: str = "case"
) -> BenchmarkCase:
    return BenchmarkCase(
        case_id=case_id,
        root=Path("/nonexistent"),
        kind=kind,
        pair="imports.wildcard",
        expected=expected,
    )


def test_score_case_matches_every_expected_finding() -> None:
    case = _case(CaseKind.BAD, (_expected(1), _expected(2)))

    scored = score_case(case, _report(_finding(2), _finding(1)))

    assert scored.result is CaseResult.POSITIVE_HIT
    assert [item.line for item in scored.matched] == [1, 2]
    assert scored.missing == ()
    assert scored.unexpected == ()


def test_extra_observed_finding_is_a_false_positive() -> None:
    case = _case(CaseKind.BAD, (_expected(1),))

    scored = score_case(case, _report(_finding(1), _finding(3)))
    metrics = detection_metrics((scored,))

    assert scored.result is CaseResult.POSITIVE_HIT
    assert [item.line for item in scored.unexpected] == [3]
    assert (metrics.true_positives, metrics.false_positives, metrics.false_negatives) == (1, 1, 0)
    assert metrics.precision == 0.5
    assert metrics.recall == 1.0
    assert metrics.f1 == pytest.approx(2 / 3)


def test_missing_expected_finding_is_a_positive_miss() -> None:
    case = _case(CaseKind.BAD, (_expected(1),))

    scored = score_case(case, _report())
    metrics = detection_metrics((scored,))

    assert scored.result is CaseResult.POSITIVE_MISS
    assert scored.missing == case.expected
    assert metrics.recall == 0.0
    assert metrics.precision is None
    assert metrics.f1 == 0.0


def test_severity_mismatch_scores_one_missing_and_one_unexpected() -> None:
    case = _case(CaseKind.BAD, (_expected(1, "error"),))

    scored = score_case(case, _report(_finding(1, "warning")))
    metrics = detection_metrics((scored,))

    assert len(scored.missing) == 1
    assert len(scored.unexpected) == 1
    assert scored.result is CaseResult.POSITIVE_MISS
    assert (metrics.true_positives, metrics.false_positives, metrics.false_negatives) == (0, 1, 1)


def test_good_case_outcomes_distinguish_clean_and_flagged() -> None:
    clean = score_case(_case(CaseKind.GOOD), _report())
    flagged = score_case(_case(CaseKind.GOOD), _report(_finding()))

    assert clean.result is CaseResult.NEGATIVE_PASS
    assert flagged.result is CaseResult.NEGATIVE_FALSE_POSITIVE
    assert case_metrics((clean, flagged)) == CaseMetrics(
        positives_hit=0,
        positives_missed=0,
        negatives_passed=1,
        negatives_flagged=1,
    )


def test_case_metrics_count_each_case_level_result() -> None:
    hit = score_case(_case(CaseKind.BAD, (_expected(),), "hit"), _report(_finding()))
    miss = score_case(_case(CaseKind.BAD, (_expected(),), "miss"), _report())

    assert case_metrics((hit, miss)) == CaseMetrics(
        positives_hit=1,
        positives_missed=1,
        negatives_passed=0,
        negatives_flagged=0,
    )


def test_empty_metrics_record_undefined_ratios() -> None:
    metrics = detection_metrics(())

    assert metrics == DetectionMetrics(
        true_positives=0,
        false_positives=0,
        false_negatives=0,
        precision=None,
        recall=None,
        f1=None,
    )


def test_policy_include_warning_case_scores_as_match() -> None:
    case = next(case for case in corpus_cases(_CORPUS) if case.case_id == "policy.include/bad")
    outcomes = execute_corpus((case,))
    outcome = outcomes[0]
    if not isinstance(outcome, CaseRun):
        pytest.fail(outcome.detail)

    scored = score_case(case, outcome.report)

    assert scored.result is CaseResult.POSITIVE_HIT
    assert [(item.path, item.line, item.rule, item.severity) for item in scored.matched] == [
        (".pluvy/pluvy.json", 1, "policy.include", "warning")
    ]


def test_report_reuses_the_canonical_finding_contracts(tmp_path: Path) -> None:
    expected = _expected()
    bad = _case(CaseKind.BAD, (expected,))
    observed = Finding(
        path="src/module.py",
        line=1,
        column=1,
        rule="imports.wildcard",
        message="Import explicit supported names",
        severity="error",
        scope="file",
    )
    good = _case(CaseKind.GOOD)

    matched_report = build_report(tmp_path, (CaseRun(bad, _report(_finding())),))
    unexpected_report = build_report(tmp_path, (CaseRun(good, _report(observed)),))

    assert matched_report.cases[0].matched == (expected,)
    assert isinstance(matched_report.cases[0].matched[0], ExpectedFinding)
    assert unexpected_report.cases[0].unexpected == (observed,)
    assert isinstance(unexpected_report.cases[0].unexpected[0], Finding)
    assert unexpected_report.cases[0].unexpected[0].scope == "file"


def test_report_orders_case_ids_independently_of_directory_discovery(tmp_path: Path) -> None:
    _write_case(tmp_path, "basic/good", _good_manifest())
    _write_case(tmp_path, "basic-extra/good", _good_manifest())
    cases = corpus_cases(tmp_path)
    discovered = [case.case_id for case in cases]

    report = build_report(tmp_path, execute_corpus(cases, 60))

    assert discovered == ["basic/good", "basic-extra/good"]
    assert discovered != sorted(discovered)
    assert report.complete
    assert [case.case for case in report.cases] == ["basic-extra/good", "basic/good"]
    assert [case.case for case in report.cases] == sorted(discovered)
    assert [case.result for case in report.cases] == [
        CaseResult.NEGATIVE_PASS,
        CaseResult.NEGATIVE_PASS,
    ]


def test_repository_corpus_report_matches_scored_details() -> None:
    cases = corpus_cases(_CORPUS)
    outcomes = execute_corpus(cases)
    report = build_report(_CORPUS, outcomes)
    summaries = {case.case: case for case in report.cases}

    assert report.complete
    for outcome in outcomes:
        if not isinstance(outcome, CaseRun):
            pytest.fail(outcome.detail)
        scored = score_case(outcome.case, outcome.report)
        summary = summaries[scored.case_id]
        assert (summary.result, summary.matched, summary.missing, summary.unexpected) == (
            scored.result,
            scored.matched,
            scored.missing,
            scored.unexpected,
        )
    assert sum(len(case.matched) for case in report.cases) == (
        report.metrics.findings.true_positives
    )
    assert sum(len(case.missing) for case in report.cases) == (
        report.metrics.findings.false_negatives
    )
    assert sum(len(case.unexpected) for case in report.cases) == (
        report.metrics.findings.false_positives
    )


def test_report_sorts_cases_and_preserves_failure_details(tmp_path: Path) -> None:
    failure = CaseFailure(_case(CaseKind.GOOD, case_id="b-failed"), "boom")
    run = CaseRun(_case(CaseKind.BAD, (_expected(),), "a-hit"), _report(_finding()))

    report = build_report(tmp_path, (failure, run))
    text = render_text(report)

    assert [case.case for case in report.cases] == ["a-hit", "b-failed"]
    assert not report.complete
    assert report.metrics.findings.precision == 1.0
    assert "a-hit [bad]: positive_hit" in text
    assert "b-failed [good]: error: boom" in text
    assert "Benchmark complete: no" in text


def test_text_report_marks_zero_denominator_metrics_undefined(tmp_path: Path) -> None:
    text = render_text(build_report(tmp_path, ()))

    assert "Findings: TP 0, FP 0, FN 0; precision undefined" in text
    assert "recall undefined, F1 undefined" in text
