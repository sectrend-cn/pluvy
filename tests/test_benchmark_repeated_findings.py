"""Manifest repeated keys, multiset scoring, real CLI repeated warnings and report presentation."""

from pathlib import Path

import pytest
from test_benchmark import _write_case

from pluvy.benchmark.__main__ import main
from pluvy.benchmark.corpus import BenchmarkCase, CaseKind, ExpectedFinding, corpus_cases
from pluvy.benchmark.execution import CaseRun, execute_case
from pluvy.benchmark.report import BenchmarkReport
from pluvy.benchmark.scoring import CaseResult, score_case
from pluvy.diagnostics import Finding, Report


def _expected(line: int = 1) -> ExpectedFinding:
    return ExpectedFinding(
        path="src/module.py", line=line, rule="imports.wildcard", severity="error"
    )


def _finding(line: int = 1) -> Finding:
    return Finding(
        path="src/module.py",
        line=line,
        column=1,
        rule="imports.wildcard",
        message="Import explicit supported names",
        severity="error",
    )


def _case(expected: tuple[ExpectedFinding, ...]) -> BenchmarkCase:
    return BenchmarkCase(
        case_id="case",
        root=Path("/nonexistent"),
        kind=CaseKind.BAD,
        pair="imports.wildcard",
        expected=expected,
    )


def _report(*findings: Finding) -> Report:
    return Report(mode="all", files=1, findings=findings)


def test_repeated_match_keys_keep_sorted_matched_and_missing_entries() -> None:
    case = _case((_expected(2), _expected(1), _expected(1), _expected(2)))

    scored = score_case(case, _report(_finding(1), _finding(1)))

    assert scored.result is CaseResult.POSITIVE_MISS
    assert [item.line for item in scored.matched] == [1, 1]
    assert [item.line for item in scored.missing] == [2, 2]
    assert scored.unexpected == ()


def test_repeated_policy_warnings_render_once_per_matched_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    case_root = tmp_path / "include"
    (case_root / "src").mkdir(parents=True)
    (case_root / ".pluvy").mkdir()
    (case_root / "case.json").write_text(
        '{"version": 1, "kind": "bad", "pair": "policy.include", "expected": ['
        '{"path": ".pluvy/pluvy.json", "line": 1, "rule": "policy.include", "severity": "warning"},'
        '{"path": ".pluvy/pluvy.json", "line": 1, "rule": "policy.include", '
        '"severity": "warning"}]}',
        encoding="utf-8",
    )
    (case_root / ".pluvy" / "pluvy.json").write_text(
        '{"version": 2, "include": ["src/*", "gone/*", "missing/*"]}',
        encoding="utf-8",
    )
    (case_root / "src" / "module.py").write_text("VALUE = 1\n", encoding="utf-8")

    assert main(["--corpus", str(tmp_path)]) == 0
    text = capsys.readouterr().out
    matched_line = "  matched: .pluvy/pluvy.json:1 policy.include [warning]"
    assert text.count(matched_line) == 2
    assert "Findings: TP 2, FP 0, FN 0" in text

    assert main(["--corpus", str(tmp_path), "--format", "json"]) == 0
    report = BenchmarkReport.model_validate_json(capsys.readouterr().out)
    assert report.cases[0].result is CaseResult.POSITIVE_HIT
    assert len(report.cases[0].matched) == 2
    assert report.metrics.findings.true_positives == 2


def test_corpus_accepts_repeated_expected_match_keys(tmp_path: Path) -> None:
    _write_case(
        tmp_path,
        "case",
        '{"version": 1, "kind": "bad", "pair": "p", "expected": ['
        '{"path": "src/module.py", "line": 1, "rule": "imports.wildcard"},'
        '{"path": "src/module.py", "line": 1, "rule": "imports.wildcard"}]}',
    )

    cases = corpus_cases(tmp_path)

    assert cases[0].expected == (_expected(), _expected())


def test_repeated_expected_and_actual_findings_match_as_multisets() -> None:
    case = _case((_expected(), _expected()))

    scored = score_case(case, _report(_finding(), _finding()))

    assert scored.result is CaseResult.POSITIVE_HIT
    assert len(scored.matched) == 2
    assert scored.unexpected == ()
    assert scored.missing == ()


def test_extra_actual_finding_beyond_repeated_expectation_is_unexpected() -> None:
    case = _case((_expected(),))

    scored = score_case(case, _report(_finding(), _finding()))

    assert scored.result is CaseResult.POSITIVE_HIT
    assert len(scored.matched) == 1
    assert len(scored.unexpected) == 1
    assert scored.missing == ()


def test_missing_actual_finding_below_repeated_expectation_is_a_positive_miss() -> None:
    case = _case((_expected(), _expected()))

    scored = score_case(case, _report(_finding()))

    assert scored.result is CaseResult.POSITIVE_MISS
    assert len(scored.matched) == 1
    assert scored.unexpected == ()
    assert scored.missing == (_expected(),)


def test_repeated_policy_include_warnings_score_as_match(tmp_path: Path) -> None:
    _write_case(
        tmp_path,
        "include",
        '{"version": 1, "kind": "bad", "pair": "policy.include", "expected": ['
        '{"path": ".pluvy/pluvy.json", "line": 1, "rule": "policy.include", "severity": "warning"},'
        '{"path": ".pluvy/pluvy.json", "line": 1, "rule": "policy.include", '
        '"severity": "warning"}]}',
        policy='{"version": 2, "include": ["src/*", "gone/*", "missing/*"]}',
    )
    case = corpus_cases(tmp_path)[0]

    outcome = execute_case(case)
    if not isinstance(outcome, CaseRun):
        pytest.fail(outcome.detail)
    scored = score_case(case, outcome.report)

    assert scored.result is CaseResult.POSITIVE_HIT
    assert len(scored.matched) == 2
    assert scored.missing == ()
    assert scored.unexpected == ()
