"""Independent verification of benchmark execution, scoring and report evidence."""

from pathlib import Path

import pytest

from pluvy.benchmark.__main__ import main
from pluvy.benchmark.corpus import BenchmarkCase, CaseKind, ExpectedFinding, corpus_cases
from pluvy.benchmark.execution import (
    CaseFailure,
    CaseRun,
    ExecutionError,
    ProcessOutcome,
    execute_case,
    review_process,
)
from pluvy.benchmark.report import BenchmarkReport, build_report, render_text
from pluvy.benchmark.scoring import CaseResult, Severity, detection_metrics, score_case
from pluvy.diagnostics import Finding, Report

_CORPUS = Path(__file__).resolve().parents[1] / "benchmarks" / "corpus"
_POLICY = '{"version": 2, "include": ["src/*"]}'
_WILDCARD_MANIFEST = (
    '{"version": 1, "kind": "bad", "pair": "imports.wildcard", "expected": ['
    '{"path": "src/module.py", "line": 1, "rule": "imports.wildcard", "severity": "warning"}]}'
)


def _expected(line: int = 1, severity: Severity = "error") -> ExpectedFinding:
    return ExpectedFinding(
        path="src/module.py", line=line, rule="imports.wildcard", severity=severity
    )


def _finding(line: int = 1, column: int = 1, severity: Severity = "error") -> Finding:
    return Finding(
        path="src/module.py",
        line=line,
        column=column,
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


def _write_case(root: Path, case_id: str, manifest: str, source: str) -> None:
    case_root = root / case_id
    (case_root / "src").mkdir(parents=True)
    (case_root / ".pluvy").mkdir()
    (case_root / "case.json").write_text(manifest, encoding="utf-8")
    (case_root / ".pluvy" / "pluvy.json").write_text(_POLICY, encoding="utf-8")
    (case_root / "src" / "module.py").write_text(source, encoding="utf-8")


def test_execute_case_reports_an_unstartable_interpreter_as_a_failure(tmp_path: Path) -> None:
    _write_case(
        tmp_path,
        "unstartable",
        '{"version": 1, "kind": "good", "pair": "p", "expected": []}',
        "CURRENT = 1\n",
    )
    case = corpus_cases(tmp_path)[0]
    assert case.root.is_dir()

    outcome = execute_case(case, interpreter=str(tmp_path / "missing-python"))

    if not isinstance(outcome, CaseFailure):
        pytest.fail(f"an unstartable interpreter must fail instead of scoring: {outcome!r}")
    assert "could not start pluvy" in outcome.detail
    assert outcome.case.case_id == "unstartable"


def test_real_syntax_warning_is_reported_as_a_case_failure(tmp_path: Path) -> None:
    _write_case(
        tmp_path,
        "syntax-warning",
        '{"version": 1, "kind": "good", "pair": "p", "expected": []}',
        "def broken(:\n    return 1\n",
    )
    case = corpus_cases(tmp_path)[0]

    outcome = execute_case(case)

    if not isinstance(outcome, CaseFailure):
        pytest.fail(f"syntax warnings must not be scored: {outcome!r}")
    assert "syntax warning" in outcome.detail
    assert outcome.case.case_id == "syntax-warning"


def test_execution_failure_is_excluded_from_every_metric(tmp_path: Path) -> None:
    missed = CaseRun(_case(CaseKind.BAD, (_expected(),), "a-missed"), _report())
    broken = CaseFailure(_case(CaseKind.GOOD, case_id="b-broken"), "pluvy exited with status 2")

    report = build_report(tmp_path, (broken, missed))

    findings = report.metrics.findings
    assert (findings.true_positives, findings.false_positives, findings.false_negatives) == (
        0,
        0,
        1,
    )
    assert findings.precision is None
    assert findings.recall == 0.0
    assert findings.f1 == 0.0
    assert report.metrics.cases.positives_missed == 1
    assert report.metrics.cases.negatives_flagged == 0
    assert report.complete is False
    assert [case.case for case in report.cases] == ["a-missed", "b-broken"]
    assert report.cases[1].error == "pluvy exited with status 2"
    assert report.cases[1].result is None


def test_only_unexpected_findings_leave_recall_undefined(tmp_path: Path) -> None:
    case = _case(CaseKind.GOOD)

    scored = score_case(case, _report(_finding(1), _finding(2)))
    metrics = detection_metrics((scored,))
    text = render_text(build_report(tmp_path, (CaseRun(case, _report(_finding(1))),)))

    assert scored.result is CaseResult.NEGATIVE_FALSE_POSITIVE
    assert (metrics.true_positives, metrics.false_positives, metrics.false_negatives) == (0, 2, 0)
    assert metrics.precision == 0.0
    assert metrics.recall is None
    assert metrics.f1 == 0.0
    assert "precision 0.000, recall undefined, F1 0.000" in text


def test_unexpected_details_keep_a_deterministic_order(tmp_path: Path) -> None:
    case = _case(CaseKind.GOOD)
    report = _report(_finding(5, 3), _finding(2, 9), _finding(2, 1))

    scored = score_case(case, report)
    first = build_report(tmp_path, (CaseRun(case, report),))
    second = build_report(tmp_path, (CaseRun(case, report),))
    text = render_text(first)

    assert [(item.line, item.column) for item in scored.unexpected] == [(2, 1), (2, 9), (5, 3)]
    assert first == second
    assert text.index("src/module.py:2:1 ") < text.index("src/module.py:2:9 ")
    assert text.index("src/module.py:2:9 ") < text.index("src/module.py:5:3 ")


def test_rejected_process_detail_is_truncated_to_a_bounded_tail() -> None:
    with pytest.raises(ExecutionError) as error:
        report = review_process(ProcessOutcome(2, "", "e" * 3000, False))
        pytest.fail(f"status 2 was scored with {len(report.findings)} findings")

    assert len(str(error.value)) < 2100
    assert str(error.value).startswith("pluvy exited with status 2: ")
    assert str(error.value).endswith("e" * 100)


def test_manifest_severity_defaults_to_error_for_a_real_case(tmp_path: Path) -> None:
    _write_case(
        tmp_path,
        "case",
        '{"version": 1, "kind": "bad", "pair": "p", "expected": ['
        '{"path": "src/module.py", "line": 1, "rule": "imports.wildcard"}]}',
        "from pathlib import *\n",
    )

    cases = corpus_cases(tmp_path)

    assert cases[0].expected == (_expected(),)


def test_real_cli_severity_mismatch_scores_one_miss_and_one_false_positive(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_case(tmp_path, "imports.wildcard/bad", _WILDCARD_MANIFEST, "from pathlib import *\n")

    assert main(["--corpus", str(tmp_path), "--format", "json"]) == 0
    report = BenchmarkReport.model_validate_json(capsys.readouterr().out)

    case = report.cases[0]
    assert report.complete is True
    assert case.result is CaseResult.POSITIVE_MISS
    assert [(item.line, item.rule, item.severity) for item in case.missing] == [
        (1, "imports.wildcard", "warning")
    ]
    assert [(item.line, item.rule, item.severity) for item in case.unexpected] == [
        (1, "imports.wildcard", "error")
    ]
    findings = report.metrics.findings
    assert (findings.true_positives, findings.false_positives, findings.false_negatives) == (
        0,
        1,
        1,
    )
    assert report.metrics.cases.positives_missed == 1


def test_real_corpus_runs_every_case_without_execution_errors(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--corpus", str(_CORPUS), "--format", "json"]) == 0
    report = BenchmarkReport.model_validate_json(capsys.readouterr().out)

    assert report.complete is True
    assert report.cases
    assert all(case.error is None for case in report.cases)
    assert all(case.result is not None for case in report.cases)
    assert all(case.pair for case in report.cases)
