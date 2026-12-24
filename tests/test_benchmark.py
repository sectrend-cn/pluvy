"""Benchmark corpus loading, execution and CLI behavior."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from pluvy.benchmark.__main__ import main
from pluvy.benchmark.corpus import (
    CaseKind,
    CorpusError,
    ExpectedFinding,
    corpus_cases,
)
from pluvy.benchmark.execution import (
    CaseFailure,
    CaseRun,
    ExecutionError,
    ProcessOutcome,
    execute_case,
    execute_corpus,
    pluvy_command,
    review_process,
    run_process,
)
from pluvy.benchmark.report import BenchmarkReport, build_report
from pluvy.benchmark.scoring import CaseResult, Severity, score_case

_CORPUS = Path(__file__).resolve().parents[1] / "benchmarks" / "corpus"
_POLICY = '{"version": 2, "include": ["src/*"]}'
_OWNER_POLICY = (
    '{"version": 2, "include": ["src/*"], "checkers": '
    '{"architecture.owner": {"owners": [{"name": "first", "paths": ["src/*"]}, '
    '{"name": "second", "paths": ["src/*"]}]}}}'
)
_EMPTY_REPORT = (
    '{"mode":"all","scope":"full_files","files":1,"usage_files":1,'
    '"findings":[],"disabled_checkers":[]}'
)
_ERROR_REPORT = (
    '{"mode":"all","scope":"full_files","files":1,"usage_files":1,"findings":['
    '{"path":"src/module.py","line":1,"column":1,"rule":"imports.wildcard",'
    '"message":"Import explicit supported names","severity":"error","scope":"line"}],'
    '"disabled_checkers":[]}'
)
_WARNING_REPORT = _ERROR_REPORT.replace('"severity":"error"', '"severity":"warning"')
_UNREPRESENTABLE_TIMEOUT_SECONDS = 2592000.0


class _UnrepresentableTimeoutRun:
    """Stand in for the subprocess boundary when the platform rejects the timeout."""

    def __call__(
        self,
        command: tuple[str, ...],
        *,
        cwd: Path | None,
        capture_output: bool,
        timeout: float,
        env: dict[str, str],
    ) -> subprocess.CompletedProcess[bytes]:
        detail = f"{command} {cwd} capture={capture_output} timeout={timeout}"
        raise OverflowError(f"timeout is too large for {detail}; env keys={sorted(env)}")


def _json_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _write_case(
    root: Path,
    case_id: str,
    manifest: str,
    source: str = "CURRENT = 1\n",
    policy: str = _POLICY,
) -> None:
    case_root = root / case_id
    (case_root / "src").mkdir(parents=True)
    (case_root / ".pluvy").mkdir()
    (case_root / "case.json").write_text(manifest, encoding="utf-8")
    (case_root / ".pluvy" / "pluvy.json").write_text(policy, encoding="utf-8")
    (case_root / "src" / "module.py").write_text(source, encoding="utf-8")


def _good_manifest(pair: str = "imports.wildcard") -> str:
    return '{"version": 1, "kind": "good", "pair": "' + _json_text(pair) + '", "expected": []}'


def _bad_manifest(
    path: str = "src/module.py",
    line: int = 1,
    pair: str = "imports.wildcard",
    rule: str = "imports.wildcard",
    severity: str = "error",
) -> str:
    return (
        '{"version": 1, "kind": "bad", "pair": "'
        + _json_text(pair)
        + '", "expected": [{"path": "'
        + _json_text(path)
        + '", "line": '
        + str(line)
        + ', "rule": "'
        + _json_text(rule)
        + '", "severity": "'
        + _json_text(severity)
        + '"}]}'
    )


def _expected(line: int = 1, severity: Severity = "error") -> ExpectedFinding:
    return ExpectedFinding(
        path="src/module.py", line=line, rule="imports.wildcard", severity=severity
    )


def _reject_corpus(root: Path, match: str) -> None:
    with pytest.raises(CorpusError, match=match):
        cases = corpus_cases(root)
        pytest.fail(f"corpus unexpectedly loaded {len(cases)} cases")


def _reject_process(outcome: ProcessOutcome, match: str | None = None) -> None:
    with pytest.raises(ExecutionError, match=match):
        report = review_process(outcome)
        pytest.fail(f"process unexpectedly accepted {len(report.findings)} findings")


def test_corpus_loads_cases_in_deterministic_relative_order(tmp_path: Path) -> None:
    _write_case(tmp_path, "z-last", _good_manifest())
    _write_case(tmp_path, "nested/a-first", _bad_manifest())

    cases = corpus_cases(tmp_path)

    assert [case.case_id for case in cases] == ["nested/a-first", "z-last"]
    assert cases[0].kind is CaseKind.BAD
    assert cases[0].expected == (_expected(),)
    assert cases[0].root == tmp_path / "nested" / "a-first"
    assert cases[1].kind is CaseKind.GOOD
    assert cases[1].pair == "imports.wildcard"
    assert cases[1].expected == ()


@pytest.mark.parametrize(
    "manifest",
    [
        '{"version": 1, "kind": "good", "pair": "p", "expected": [], "extra": true}',
        '{"version": 1, "kind": "good", "pair": "p"}',
        '{"version": 1, "kind": "good", "pair": " ", "expected": []}',
        '{"version": 2, "kind": "good", "pair": "p", "expected": []}',
        '{"version": 1, "kind": "unknown", "pair": "p", "expected": []}',
        '{"version": 1, "kind": "good", "pair": "p", "expected": ['
        '{"path": "src/module.py", "line": 1, "rule": "imports.wildcard"}]}',
        '{"version": 1, "kind": "bad", "pair": "p", "expected": []}',
        '{"version": 1, "kind": "bad", "pair": "p", "expected": ['
        '{"path": "src/module.py", "line": 0, "rule": "imports.wildcard"}]}',
        "not json",
    ],
)
def test_corpus_rejects_invalid_manifests(tmp_path: Path, manifest: str) -> None:
    _write_case(tmp_path, "case", manifest)

    _reject_corpus(tmp_path, "invalid manifest")


def test_corpus_rejects_unknown_diagnostic_id(tmp_path: Path) -> None:
    _write_case(tmp_path, "case", _bad_manifest(rule="checker.not.registered"))

    _reject_corpus(tmp_path, "unknown diagnostic id")


def test_corpus_accepts_policy_file_warnings(tmp_path: Path) -> None:
    _write_case(
        tmp_path,
        "include",
        _bad_manifest(path=".pluvy/pluvy.json", rule="policy.include", severity="warning"),
        policy='{"version": 2, "include": ["src/*", "gone/*"]}',
    )
    _write_case(
        tmp_path,
        "boundary",
        _bad_manifest(path=".pluvy/pluvy.json", rule="architecture.import", severity="warning"),
        policy='{"version": 2, "include": ["src/*"], "checkers": {"architecture.import": '
        '{"boundaries": [{"name": "old", "sources": ["gone/*"], '
        '"forbidden_imports": ["example/*"]}]}}}',
    )

    cases = corpus_cases(tmp_path)

    assert [case.case_id for case in cases] == ["boundary", "include"]
    assert cases[0].expected == (
        ExpectedFinding(
            path=".pluvy/pluvy.json", line=1, rule="architecture.import", severity="warning"
        ),
    )
    assert cases[1].expected == (
        ExpectedFinding(
            path=".pluvy/pluvy.json", line=1, rule="policy.include", severity="warning"
        ),
    )


@pytest.mark.parametrize(
    "path",
    [
        "../outside.py",
        "/src/module.py",
        "src\\module.py",
        "src/./module.py",
        "src//module.py",
        "src/module.py/",
        "src/missing.py",
    ],
)
def test_corpus_rejects_expected_paths_outside_the_case_contract(tmp_path: Path, path: str) -> None:
    _write_case(tmp_path, "case", _bad_manifest(path=path))

    _reject_corpus(tmp_path, "expected path")


def test_corpus_rejects_case_without_policy(tmp_path: Path) -> None:
    _write_case(tmp_path, "case", _good_manifest())
    (tmp_path / "case" / ".pluvy" / "pluvy.json").unlink()

    _reject_corpus(tmp_path, "missing .pluvy/pluvy.json")


def test_corpus_rejects_empty_or_missing_roots(tmp_path: Path) -> None:
    _reject_corpus(tmp_path, "No case.json")
    _reject_corpus(tmp_path / "missing", "not a directory")


def test_corpus_fixes_absolute_case_roots_against_the_entry_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_case(tmp_path / "corpus", "case", _good_manifest())
    monkeypatch.chdir(tmp_path)

    cases = corpus_cases(Path("corpus"))
    monkeypatch.chdir(tmp_path / "corpus" / "case")

    assert cases[0].root == tmp_path / "corpus" / "case"
    assert cases[0].root.is_absolute()


def test_corpus_reports_unreadable_directories_instead_of_skipping_them(tmp_path: Path) -> None:
    if os.name == "nt":
        pytest.skip("POSIX directory permissions are unavailable on Windows")
    if os.geteuid() == 0:
        pytest.skip("A privileged user can enumerate permission-denied directories")
    _write_case(tmp_path, "readable", _good_manifest())
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    blocked.chmod(0o000)
    try:
        _reject_corpus(tmp_path, "Could not enumerate corpus directory")
    finally:
        blocked.chmod(0o755)


def test_corpus_rejects_manifest_bytes_that_are_not_utf8(tmp_path: Path) -> None:
    _write_case(tmp_path, "case", _good_manifest())
    (tmp_path / "case" / "case.json").write_bytes(b'\xff{"version": 1}')

    _reject_corpus(tmp_path, "cannot read manifest")


def test_corpus_rejects_a_case_policy_that_is_not_valid_json(tmp_path: Path) -> None:
    _write_case(tmp_path, "case", _good_manifest(), policy="{not json")

    _reject_corpus(tmp_path, "invalid .pluvy/pluvy.json")


def test_corpus_rejects_expected_sources_that_are_not_utf8(tmp_path: Path) -> None:
    _write_case(tmp_path, "case", _bad_manifest())
    (tmp_path / "case" / "src" / "module.py").write_bytes(b"\xff\n")

    _reject_corpus(tmp_path, "cannot read expected source")


def test_corpus_rejects_expected_lines_outside_the_source(tmp_path: Path) -> None:
    _write_case(tmp_path, "case", _bad_manifest(line=2), source="CURRENT = 1\n")

    _reject_corpus(tmp_path, "expected line 2 is outside 'src/module.py'")


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\u0085"])
def test_corpus_counts_lines_by_lf_not_unicode_line_separators(
    tmp_path: Path, separator: str
) -> None:
    _write_case(
        tmp_path,
        "case",
        _bad_manifest(line=3),
        source=f'from pathlib import *\nNAME = "{separator}"\n',
    )

    _reject_corpus(tmp_path, "expected line 3 is outside 'src/module.py'")


def test_corpus_rejects_a_line_beyond_a_source_without_a_trailing_newline(tmp_path: Path) -> None:
    _write_case(
        tmp_path,
        "case",
        _bad_manifest(line=3),
        source="from pathlib import *\nOTHER = 1",
    )

    _reject_corpus(tmp_path, "expected line 3 is outside 'src/module.py'")


def test_corpus_accepts_the_last_line_of_a_source_without_a_trailing_newline(
    tmp_path: Path,
) -> None:
    _write_case(
        tmp_path,
        "case",
        _bad_manifest(line=2),
        source="from pathlib import *\nOTHER = 1",
    )

    cases = corpus_cases(tmp_path)

    assert [expected.line for expected in cases[0].expected] == [2]


def test_pluvy_command_uses_the_real_full_audit_json_entry(tmp_path: Path) -> None:
    assert pluvy_command(tmp_path) == (
        sys.executable,
        "-P",
        "-m",
        "pluvy",
        "--root",
        str(tmp_path.resolve()),
        "--all",
        "--format",
        "json",
    )


def test_review_process_accepts_consistent_reports() -> None:
    empty = review_process(ProcessOutcome(0, _EMPTY_REPORT, "", False))
    failing = review_process(ProcessOutcome(1, _ERROR_REPORT, "", False))
    warning = review_process(ProcessOutcome(0, _WARNING_REPORT, "", False))

    assert empty.findings == ()
    assert len(failing.findings) == 1
    assert [item.severity for item in warning.findings] == ["warning"]


@pytest.mark.parametrize(
    "outcome",
    [
        ProcessOutcome(0, _ERROR_REPORT, "", False),
        ProcessOutcome(1, _EMPTY_REPORT, "", False),
        ProcessOutcome(2, _EMPTY_REPORT, "boom", False),
        ProcessOutcome(0, "not json", "", False),
        ProcessOutcome(0, _EMPTY_REPORT + "{}", "", False),
        ProcessOutcome(
            0,
            _EMPTY_REPORT,
            "src/module.py:1:1: syntax warning: 'unexpected'; analysis results may be inaccurate",
            False,
        ),
        ProcessOutcome(None, "", "", True),
    ],
)
def test_review_process_rejects_unscorable_results(outcome: ProcessOutcome) -> None:
    _reject_process(outcome)


def test_run_process_captures_output_status_and_timeout(tmp_path: Path) -> None:
    completed = run_process(
        (sys.executable, "-c", "import sys; print('ok'); sys.exit(3)"), 30, tmp_path
    )
    timed_out = run_process((sys.executable, "-c", "import time; time.sleep(5)"), 0.2)

    assert (completed.return_code, completed.stdout.strip(), completed.timed_out) == (
        3,
        "ok",
        False,
    )
    assert timed_out.timed_out
    assert timed_out.return_code is None
    _reject_process(timed_out, "timed out")


def test_execute_case_ignores_a_shadowing_module_in_the_case_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_case(
        tmp_path,
        "imports.wildcard/bad",
        _bad_manifest(),
        source="from pathlib import *\n",
    )
    case_root = tmp_path / "imports.wildcard" / "bad"
    (case_root / "pluvy.py").write_text(
        'raise SystemExit("shadowing pluvy module")\n', encoding="utf-8"
    )
    case = corpus_cases(tmp_path)[0]
    monkeypatch.chdir(case_root)

    outcome = execute_case(case)

    if not isinstance(outcome, CaseRun):
        pytest.fail(outcome.detail)
    assert score_case(case, outcome.report).result is CaseResult.POSITIVE_HIT


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_run_process_rejects_streams_that_are_not_utf8(tmp_path: Path, stream: str) -> None:
    command = (sys.executable, "-c", f"import sys; sys.{stream}.buffer.write(b'\\377')")

    with pytest.raises(ExecutionError, match="not valid UTF-8"):
        outcome = run_process(command, 30, tmp_path)
        pytest.fail(f"invalid bytes were accepted as {outcome.stdout!r}")


def test_execute_corpus_keeps_scoring_after_a_failed_case(tmp_path: Path) -> None:
    _write_case(tmp_path, "a-broken", _good_manifest())
    _write_case(tmp_path, "b-clean", _good_manifest())
    cases = corpus_cases(tmp_path)
    (tmp_path / "a-broken" / ".pluvy" / "pluvy.json").write_text("{not json", encoding="utf-8")

    broken, clean = execute_corpus(cases, 60)

    if not isinstance(broken, CaseFailure):
        pytest.fail(f"an unreadable policy must fail instead of scoring: {broken!r}")
    assert "pluvy exited with status 2" in broken.detail
    if not isinstance(clean, CaseRun):
        pytest.fail(clean.detail)
    assert score_case(clean.case, clean.report).result is CaseResult.NEGATIVE_PASS


def test_run_process_reports_an_unrepresentable_timeout_as_an_execution_error() -> None:
    if sys.platform != "linux":
        pytest.skip("The platform timeout overflow is reproducible on Linux only")

    with pytest.raises(ExecutionError, match="not representable"):
        outcome = run_process((sys.executable, "-c", "pass"), _UNREPRESENTABLE_TIMEOUT_SECONDS)
        pytest.fail(f"an unrepresentable timeout returned {outcome!r}")


def test_main_reports_an_unrepresentable_timeout_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_case(tmp_path, "case", _good_manifest())
    monkeypatch.setattr(subprocess, "run", _UnrepresentableTimeoutRun())

    exit_code = main(
        [
            "--corpus",
            str(tmp_path),
            "--timeout",
            str(_UNREPRESENTABLE_TIMEOUT_SECONDS),
            "--format",
            "json",
        ]
    )

    assert exit_code == 1
    output = capsys.readouterr().out
    assert '"complete": false' in output
    assert "not representable" in output


def test_repository_corpus_executes_every_case() -> None:
    cases = corpus_cases(_CORPUS)
    report = build_report(_CORPUS, execute_corpus(cases))

    assert report.complete
    assert [case.case for case in report.cases] == sorted(case.case_id for case in cases)
    assert [case.error for case in report.cases] == [None] * len(cases)


def test_main_reports_corpus_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--corpus", str(tmp_path)]) == 1
    assert "Benchmark corpus error" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "-inf"])
def test_main_rejects_non_positive_or_non_finite_timeouts(tmp_path: Path, value: str) -> None:
    with pytest.raises(SystemExit) as error:
        exit_code = main(["--corpus", str(tmp_path), "--timeout", value])
        pytest.fail(f"timeout {value} was accepted with exit code {exit_code}")

    assert error.value.code == 2


def test_main_runs_clean_corpus_as_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_case(tmp_path, "imports.wildcard/good", _good_manifest())

    assert main(["--corpus", str(tmp_path), "--format", "json"]) == 0
    output = capsys.readouterr().out
    assert '"complete": true' in output
    assert '"negatives_passed": 1' in output
    assert '"precision": null' in output


def test_main_reports_detection_differences_without_failing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_case(
        tmp_path,
        "case",
        _bad_manifest(line=2),
        source="from pathlib import *\nOTHER = 1\n",
    )

    assert main(["--corpus", str(tmp_path), "--format", "json"]) == 0
    output = capsys.readouterr().out
    assert '"result": "positive_miss"' in output
    assert '"false_positives": 1' in output
    assert '"false_negatives": 1' in output


def test_main_rejects_an_expected_path_the_case_policy_does_not_select(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_case(tmp_path, "case", _bad_manifest(path="case.json"))

    assert main(["--corpus", str(tmp_path), "--format", "json"]) == 1
    captured = capsys.readouterr()
    assert "Benchmark corpus error" in captured.err
    assert "outside the selected sources" in captured.err
    assert captured.out == ""


def test_main_rejects_an_expected_line_outside_a_single_line_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_case(
        tmp_path,
        "case",
        _bad_manifest(line=2),
        source="from pathlib import *\n",
    )

    assert main(["--corpus", str(tmp_path), "--format", "json"]) == 1
    captured = capsys.readouterr()
    assert "Benchmark corpus error" in captured.err
    assert "expected line 2 is outside 'src/module.py'" in captured.err
    assert captured.out == ""


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\u0085"])
def test_main_scores_two_lf_lines_holding_a_unicode_line_separator(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], separator: str
) -> None:
    _write_case(
        tmp_path,
        "case",
        _bad_manifest(line=2),
        source=f'from pathlib import *\nNAME = "{separator}"\n',
    )

    assert main(["--corpus", str(tmp_path), "--format", "json"]) == 0
    output = capsys.readouterr().out
    assert '"complete": true' in output
    assert '"false_positives": 1' in output
    assert '"false_negatives": 1' in output


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\u0085"])
def test_main_rejects_an_expected_line_beyond_two_lf_lines_with_a_unicode_separator(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], separator: str
) -> None:
    _write_case(
        tmp_path,
        "case",
        _bad_manifest(line=3),
        source=f'from pathlib import *\nNAME = "{separator}"\n',
    )

    assert main(["--corpus", str(tmp_path), "--format", "json"]) == 1
    captured = capsys.readouterr()
    assert "Benchmark corpus error" in captured.err
    assert "expected line 3 is outside 'src/module.py'" in captured.err
    assert captured.out == ""


def test_main_ignores_a_caller_stream_encoding_that_is_not_utf8(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_case(tmp_path, "imports.wildcard/good", _good_manifest())
    monkeypatch.setenv("PYTHONIOENCODING", "utf-16")

    assert main(["--corpus", str(tmp_path), "--format", "json"]) == 0
    output = capsys.readouterr().out
    assert '"complete": true' in output
    assert '"negatives_passed": 1' in output


def test_main_json_report_keeps_finding_scope(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_case(tmp_path, "case", _good_manifest(), policy=_OWNER_POLICY)

    assert main(["--corpus", str(tmp_path), "--format", "json"]) == 0
    report = BenchmarkReport.model_validate_json(capsys.readouterr().out)

    unexpected = report.cases[0].unexpected
    assert [item.rule for item in unexpected] == ["architecture.owner"]
    assert [item.scope for item in unexpected] == ["file"]


def test_main_surfaces_execution_failure_as_incomplete(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_case(tmp_path, "case", _good_manifest())

    assert main(["--corpus", str(tmp_path), "--format", "json", "--timeout", "0.001"]) == 1
    output = capsys.readouterr().out
    assert '"complete": false' in output
    assert "timed out" in output


def test_main_renders_text_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_case(tmp_path, "imports.wildcard/good", _good_manifest())

    assert main(["--corpus", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "imports.wildcard/good [good]: negative_pass" in output
    assert "Findings: TP 0, FP 0, FN 0; precision undefined" in output
