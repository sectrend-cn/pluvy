"""Performance workload generation, statistics, semantic comparison and CLI behavior."""

import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Literal

import pytest

from pluvy.benchmark.baseline import (
    SemanticBaseline,
    SemanticCapture,
    SemanticComparison,
    render_comparison_text,
)
from pluvy.benchmark.execution import (
    DEFAULT_TIMEOUT_SECONDS,
    ExecutionError,
    ProcessOutcome,
    review_process,
)
from pluvy.benchmark.measurement import (
    MeasuredRunner,
    SampleStatistics,
    ScalingPoint,
    peak_rss_bytes_from_maxrss,
    scaling_exponent,
)
from pluvy.benchmark.performance import _arguments, _selected_workloads, main
from pluvy.benchmark.workload_catalog import WORKLOAD_GENERATORS
from pluvy.benchmark.workloads import (
    AuditMode,
    WorkloadContext,
    WorkloadError,
    WorkloadWorkspace,
)
from pluvy.diagnostics import Finding, Report
from pluvy.policy.models import Policy

_SYNTHETIC_CASES: tuple[tuple[str, int], ...] = (
    ("go-multi", 4),
    ("ts-multi", 4),
    ("tsx-multi", 4),
    ("js-single", 40),
    ("ts-single", 40),
    ("tsx-single", 40),
    ("java-overloads", 40),
    ("rust-macros", 40),
)
_SHAPES: dict[str, tuple[str, ...]] = {
    "go-multi": ("nextpkg", "encoding/json", "type Box_", "Record_"),
    "ts-multi": ("constructor(private", "extends Base_"),
    "tsx-multi": ("constructor(private", "extends Base_", "<div className="),
    "js-single": ("!== undefined",),
    "ts-single": ("!== undefined",),
    "tsx-single": ("!== undefined", "<section>"),
    "java-overloads": ("static int pick_0(int", "static long pick_0(long"),
    "rust-macros": ("macro_rules!", "let first =", "let second ="),
}
_REPO_ROOT = Path(__file__).resolve().parents[1]


def _generated_files(base: Path, name: str, size: int) -> dict[str, bytes]:
    context = WorkloadContext(artifacts=base, root=base.parent / "protected")
    prepared = WORKLOAD_GENERATORS[name].prepare(context, size, AuditMode.ALL)
    return {
        path.relative_to(prepared.root).as_posix(): path.read_bytes()
        for path in sorted(prepared.root.rglob("*"))
        if path.is_file()
    }


def _source_files(files: dict[str, bytes]) -> dict[str, str]:
    return {
        path: content.decode("utf-8")
        for path, content in files.items()
        if path != ".pluvy/pluvy.json"
    }


def _report_with(
    capture: SemanticCapture,
    findings: tuple[Finding, ...] | None = None,
    *,
    scope: Literal["full_files", "affected_definitions_and_statements"] | None = None,
    files: int | None = None,
    disabled_checkers: tuple[str, ...] | None = None,
) -> Report:
    report = capture.report
    return Report(
        mode=report.mode,
        scope=scope if scope is not None else report.scope,
        files=files if files is not None else report.files,
        usage_files=report.usage_files,
        findings=findings if findings is not None else report.findings,
        disabled_checkers=(
            disabled_checkers if disabled_checkers is not None else report.disabled_checkers
        ),
    )


def _stale_finding() -> Finding:
    return Finding(
        path="src/perf.js",
        line=1,
        column=1,
        rule="imports.wildcard",
        message="stale baseline finding",
        severity="error",
    )


def _actual_capture(tmp_path: Path) -> SemanticCapture:
    context = WorkloadContext(artifacts=tmp_path / "capture", root=tmp_path / "protected")
    prepared = WORKLOAD_GENERATORS["js-single"].prepare(context, 40, AuditMode.ALL)
    run = MeasuredRunner(60.0).run_validated(prepared.root, prepared.audit_arguments)
    return SemanticCapture(
        workload=prepared.name,
        scale=prepared.scale,
        audit=prepared.audit,
        report=run.report,
        exit_code=run.exit_code,
        stderr=run.stderr,
    )


def _capture_variant(
    capture: SemanticCapture,
    report: Report | None = None,
    exit_code: int | None = None,
    stderr: str | None = None,
) -> SemanticCapture:
    return SemanticCapture(
        workload=capture.workload,
        scale=capture.scale,
        audit=capture.audit,
        report=report if report is not None else capture.report,
        exit_code=exit_code if exit_code is not None else capture.exit_code,
        stderr=stderr if stderr is not None else capture.stderr,
    )


def _run_comparison(
    tmp_path: Path,
    name: str,
    baseline: SemanticBaseline,
    capsys: pytest.CaptureFixture[str],
) -> tuple[int, SemanticComparison]:
    path = tmp_path / f"{name}.json"
    baseline.save(path)
    code = main(
        [
            "--workload",
            "js-single",
            "--sizes",
            "40",
            "--warmup",
            "0",
            "--runs",
            "1",
            "--compare",
            str(path),
            "--format",
            "json",
        ]
    )
    captured = capsys.readouterr()
    return code, SemanticComparison.model_validate_json(captured.out)


@pytest.mark.parametrize(
    ("name", "size"),
    _SYNTHETIC_CASES,
    ids=[name for name, _ in _SYNTHETIC_CASES],
)
def test_synthetic_workload_runs_through_real_cli_without_syntax_warnings(
    name: str, size: int, tmp_path: Path
) -> None:
    context = WorkloadContext(artifacts=tmp_path / "artifacts", root=tmp_path / "protected")
    prepared = WORKLOAD_GENERATORS[name].prepare(context, size, AuditMode.ALL)

    run = MeasuredRunner(60.0).run_validated(prepared.root, prepared.audit_arguments)

    assert isinstance(run.report, Report)
    assert "syntax warning" not in run.stderr
    assert run.report.files >= 1
    assert prepared.audit_arguments == ("--all",)


def test_synthetic_workload_generation_is_byte_deterministic(tmp_path: Path) -> None:
    for name, size in _SYNTHETIC_CASES:
        first = _generated_files(tmp_path / "first" / name, name, size)
        second = _generated_files(tmp_path / "second" / name, name, size)
        assert first == second


def test_synthetic_workloads_include_required_shapes_and_complete_policies(
    tmp_path: Path,
) -> None:
    for name, size in _SYNTHETIC_CASES:
        files = _generated_files(tmp_path / "shape" / name, name, size)
        policy_text = files[".pluvy/pluvy.json"].decode("utf-8")
        for key in ("include", "exclude", "third_party_modules", "checkers"):
            assert f'"{key}"' in policy_text
        validated = Policy.model_validate_json(policy_text)
        assert validated.include
        assert validated.exclude
        assert validated.third_party_modules
        sources = _source_files(files)
        combined = "\n".join(sources.values())
        for marker in _SHAPES[name]:
            assert marker in combined
        if name.endswith("-single"):
            assert len(sources) == 1
            assert len(next(iter(sources.values())).splitlines()) == size


def test_workload_workspace_uses_temporary_directory_and_cleans_up(tmp_path: Path) -> None:
    temporary_root = Path(tempfile.gettempdir()).resolve()
    with WorkloadWorkspace().directory() as artifacts:
        prepared = WORKLOAD_GENERATORS["js-single"].prepare(
            WorkloadContext(artifacts=artifacts, root=tmp_path / "protected"), 40, AuditMode.ALL
        )
        assert artifacts.is_relative_to(temporary_root)
        assert not artifacts.is_relative_to(_REPO_ROOT)
        assert prepared.root.is_relative_to(artifacts)
        held_root = prepared.root
    assert not held_root.exists()


def test_workload_workspace_preserves_explicit_output_directory(tmp_path: Path) -> None:
    output = tmp_path / "kept"
    with WorkloadWorkspace(output).directory() as artifacts:
        prepared = WORKLOAD_GENERATORS["js-single"].prepare(
            WorkloadContext(artifacts=artifacts, root=tmp_path / "protected"), 40, AuditMode.ALL
        )
        assert prepared.root.is_relative_to(output)
    assert prepared.root.is_dir()


def test_sample_statistics_report_median_iqr_range_and_max_peak_rss() -> None:
    statistics = SampleStatistics.from_samples((1.0, 5.0, 2.0, 4.0, 3.0), (100, 500, 200, 400, 300))

    assert statistics.measured_runs == 5
    assert statistics.median_seconds == 3.0
    assert statistics.iqr_seconds == 2.0
    assert statistics.min_seconds == 1.0
    assert statistics.max_seconds == 5.0
    assert statistics.max_run_peak_rss_bytes == 500


def test_single_sample_has_zero_iqr() -> None:
    statistics = SampleStatistics.from_samples((2.5,), (1024,))

    assert statistics.iqr_seconds == 0.0
    assert statistics.median_seconds == 2.5
    assert statistics.max_run_peak_rss_bytes == 1024


def test_scaling_exponent_fits_linear_and_quadratic_pairs() -> None:
    linear = scaling_exponent(
        (
            ScalingPoint(1, 2.0),
            ScalingPoint(2, 4.0),
            ScalingPoint(4, 8.0),
        )
    )
    quadratic = scaling_exponent(
        (
            ScalingPoint(1, 1.0),
            ScalingPoint(2, 4.0),
            ScalingPoint(4, 16.0),
        )
    )

    assert linear == pytest.approx(1.0)
    assert quadratic == pytest.approx(2.0)


def test_scaling_exponent_is_none_for_insufficient_or_degenerate_scales() -> None:
    assert scaling_exponent(()) is None
    assert scaling_exponent((ScalingPoint(1, 2.0),)) is None
    assert scaling_exponent((ScalingPoint(2, 2.0), ScalingPoint(2, 4.0))) is None


def test_semantic_comparison_cli_returns_zero_for_identical_capture(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    actual = _actual_capture(tmp_path)

    code, comparison = _run_comparison(
        tmp_path, "equal", SemanticBaseline.from_captures((actual,)), capsys
    )

    assert code == 0
    assert comparison.equal
    difference = comparison.differences[0]
    assert difference.equal
    assert difference.added_findings == ()
    assert difference.missing_findings == ()
    assert not difference.exit_code_changed
    assert not difference.stderr_changed


def test_semantic_comparison_cli_detects_added_and_missing_findings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    actual = _actual_capture(tmp_path)
    assert actual.report.findings
    stale = _stale_finding()
    empty_report = _report_with(actual, ())
    stale_report = _report_with(actual, (*actual.report.findings, stale))
    cases = (
        (
            "added",
            _capture_variant(actual, report=empty_report),
            True,
            False,
            "added finding:",
        ),
        (
            "missing",
            _capture_variant(actual, report=stale_report),
            False,
            True,
            "missing finding:",
        ),
    )
    for name, capture, added, missing, marker in cases:
        code, comparison = _run_comparison(
            tmp_path, name, SemanticBaseline.from_captures((capture,)), capsys
        )
        assert code == 1
        assert not comparison.equal
        difference = comparison.differences[0]
        assert not difference.equal
        assert bool(difference.added_findings) is added
        assert bool(difference.missing_findings) is missing
        assert not difference.exit_code_changed
        assert not difference.stderr_changed
        assert marker in render_comparison_text(comparison)


def test_semantic_comparison_cli_detects_exit_code_and_stderr_changes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    actual = _actual_capture(tmp_path)
    cases = (
        (
            "exit",
            _capture_variant(actual, exit_code=1 - actual.exit_code),
            True,
            False,
            "exit code changed:",
        ),
        (
            "stderr",
            _capture_variant(actual, stderr=actual.stderr + "baseline-only\n"),
            False,
            True,
            "stderr changed:",
        ),
    )
    for name, capture, exit_changed, stderr_changed, marker in cases:
        code, comparison = _run_comparison(
            tmp_path, name, SemanticBaseline.from_captures((capture,)), capsys
        )
        assert code == 1
        assert not comparison.equal
        difference = comparison.differences[0]
        assert not difference.added_findings
        assert not difference.missing_findings
        assert difference.exit_code_changed is exit_changed
        assert difference.stderr_changed is stderr_changed
        assert marker in render_comparison_text(comparison)


def test_git_change_workload_runs_staged_and_base_changed_audits(tmp_path: Path) -> None:
    context = WorkloadContext(artifacts=tmp_path / "artifacts", root=tmp_path / "protected")
    generator = WORKLOAD_GENERATORS["git-change"]
    runner = MeasuredRunner(60.0)

    for audit, expected_arguments in (
        (AuditMode.STAGED, ("--staged",)),
        (AuditMode.BASE, ("--base", "HEAD")),
    ):
        prepared = generator.prepare(context, 2, audit)
        assert prepared.audit_arguments == expected_arguments
        run = runner.run_validated(prepared.root, prepared.audit_arguments)
        assert isinstance(run.report, Report)
        assert "syntax warning" not in run.stderr
        assert any(finding.rule == "test.deletion" for finding in run.report.findings)


def test_git_change_workload_reports_missing_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "no-git"))
    context = WorkloadContext(artifacts=tmp_path / "artifacts", root=tmp_path / "protected")
    generator = WORKLOAD_GENERATORS["git-change"]

    with pytest.raises(WorkloadError, match="could not run git init"):
        prepared = generator.prepare(context, 2, AuditMode.STAGED)
        pytest.fail(f"git workload unexpectedly prepared {prepared.root}")


def test_arguments_default_to_one_warmup_five_runs_and_repository() -> None:
    options = _arguments([])

    assert options.warmup == 1
    assert options.runs == 5
    assert options.workloads is None
    assert options.sizes is None
    assert options.root == "."
    assert options.audit is AuditMode.ALL
    assert options.output_dir is None
    assert options.format == "text"
    assert options.snapshot is None
    assert options.compare is None
    assert options.timeout == DEFAULT_TIMEOUT_SECONDS
    assert _selected_workloads(options)[0][0] == "repository"


def test_arguments_parse_sizes_workloads_and_json_format() -> None:
    options = _arguments(["--workload", "go-multi", "--sizes", "20,10", "--format", "json"])

    assert options.workloads == ["go-multi"]
    assert options.sizes == (10, 20)
    assert options.format == "json"


@pytest.mark.parametrize(
    "arguments",
    [
        ["--runs", "0"],
        ["--runs", "-1"],
        ["--runs", "many"],
        ["--warmup", "-1"],
        ["--sizes", "0"],
        ["--sizes", "10,-2"],
        ["--sizes", "bad"],
        ["--workload", "unknown-workload"],
        ["--audit", "unknown-audit"],
        ["--format", "yaml"],
        ["--timeout", "0"],
        ["--timeout", "nan"],
        ["--snapshot", "a.json", "--compare", "b.json"],
    ],
)
def test_cli_rejects_invalid_arguments_without_traceback(
    arguments: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as raised:
        code = main(arguments)
        pytest.fail(f"invalid arguments were accepted with exit code {code}")

    captured = capsys.readouterr()
    assert raised.value.code == 2
    assert "Traceback" not in captured.err


_SINGLE_FILE_MINIMUMS: tuple[tuple[str, int], ...] = (
    ("js-single", 5),
    ("ts-single", 5),
    ("tsx-single", 5),
    ("java-overloads", 7),
    ("rust-macros", 8),
)


@pytest.mark.parametrize(
    ("name", "minimum"), _SINGLE_FILE_MINIMUMS, ids=[name for name, _ in _SINGLE_FILE_MINIMUMS]
)
def test_single_file_workload_rejects_scale_below_generated_minimum(
    name: str, minimum: int, tmp_path: Path
) -> None:
    context = WorkloadContext(artifacts=tmp_path / "artifacts", root=tmp_path / "protected")
    with pytest.raises(WorkloadError) as raised:
        prepared = WORKLOAD_GENERATORS[name].prepare(context, 1, AuditMode.ALL)
        pytest.fail(f"workload unexpectedly prepared {prepared.root}")

    message = str(raised.value)
    assert name in message
    assert "requested scale 1" in message
    assert f"minimum generatable scale is {minimum}" in message


def test_small_sizes_fail_before_snapshot_without_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snapshot = tmp_path / "small.json"

    code = main(
        [
            "--workload",
            "js-single",
            "--sizes",
            "1,2",
            "--snapshot",
            str(snapshot),
            "--warmup",
            "0",
            "--runs",
            "1",
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "js-single" in captured.err
    assert "Traceback" not in captured.err
    assert not snapshot.exists()


def test_snapshot_path_inside_protected_root_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    snapshot = root / "snapshot.json"

    code = main(
        [
            "--root",
            str(root),
            "--workload",
            "js-single",
            "--sizes",
            "40",
            "--snapshot",
            str(snapshot),
            "--warmup",
            "0",
            "--runs",
            "1",
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "outside the protected repository root" in captured.err
    assert "Traceback" not in captured.err
    assert not snapshot.exists()


def test_output_directory_ancestor_cannot_target_protected_root(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "js-single" / "40"
    root.mkdir(parents=True)

    code = main(
        [
            "--root",
            str(root),
            "--workload",
            "js-single",
            "--sizes",
            "40",
            "--output-dir",
            str(tmp_path),
            "--warmup",
            "0",
            "--runs",
            "1",
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "outside the protected repository root" in captured.err
    assert "Traceback" not in captured.err
    assert list(root.iterdir()) == []


def test_timeout_reaps_child_once_and_reports_controlled_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def kill_and_reap(process: subprocess.Popen[bytes]) -> None:
        os.kill(process.pid, signal.SIGKILL)
        os.wait4(process.pid, 0)

    monkeypatch.setattr(subprocess.Popen, "kill", kill_and_reap)
    command = (sys.executable, "-c", "import time; time.sleep(60)")

    timed = MeasuredRunner(0.0).run_command(command)

    assert timed.outcome == ProcessOutcome(None, "", "", True)
    with pytest.raises(ExecutionError, match="pluvy subprocess timed out"):
        report = review_process(timed.outcome)
        pytest.fail(f"timed out process produced report {report}")


@pytest.mark.parametrize(
    ("old", "new"),
    (
        ('"scale": 40', '"scale": true'),
        ('"exit_code": 0', '"exit_code": false'),
        ('"exit_code": 0', '"exit_code": "0"'),
    ),
)
def test_malformed_baseline_rejects_non_strict_scalars(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    old: str,
    new: str,
) -> None:
    capture = SemanticCapture(
        workload="js-single",
        scale=40,
        audit=AuditMode.ALL,
        report=Report(mode="all", files=1, findings=()),
        exit_code=0,
        stderr="",
    )
    path = tmp_path / "malformed.json"
    SemanticBaseline.from_captures((capture,)).save(path)
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")

    code = main(["--workload", "js-single", "--sizes", "40", "--compare", str(path), "--runs", "1"])

    captured = capsys.readouterr()
    assert code == 1
    assert "invalid semantic baseline" in captured.err
    assert "Traceback" not in captured.err


def test_output_dir_regular_file_is_a_controlled_workload_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "not-a-directory"
    output.write_text("x", encoding="utf-8")

    code = main(
        [
            "--workload",
            "js-single",
            "--sizes",
            "40",
            "--output-dir",
            str(output),
            "--warmup",
            "0",
            "--runs",
            "1",
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert str(output) in captured.err
    assert "Traceback" not in captured.err


def test_semantic_comparison_cli_detects_report_metadata_changes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    actual = _actual_capture(tmp_path)
    other_scope: Literal["full_files", "affected_definitions_and_statements"] = (
        "affected_definitions_and_statements"
        if actual.report.scope == "full_files"
        else "full_files"
    )
    variants = (
        ("scope", _report_with(actual, scope=other_scope), "scope:"),
        ("files", _report_with(actual, files=actual.report.files + 1), "files:"),
        (
            "disabled",
            _report_with(actual, disabled_checkers=("test.vacuous",)),
            "disabled_checkers:",
        ),
    )

    for name, report, marker in variants:
        baseline = SemanticBaseline.from_captures((_capture_variant(actual, report=report),))
        code, comparison = _run_comparison(tmp_path, name, baseline, capsys)

        assert code == 1
        assert not comparison.equal
        difference = comparison.differences[0]
        assert not difference.equal
        assert difference.report_changed
        assert not difference.added_findings
        assert not difference.missing_findings
        assert marker in render_comparison_text(comparison)


def test_semantic_baseline_detects_finding_scope_difference() -> None:
    line_finding = Finding(
        path="src/perf.js",
        line=1,
        column=1,
        rule="type.broad",
        message="broad payload",
        severity="error",
        scope="line",
    )
    file_finding = Finding(
        path="src/perf.js",
        line=1,
        column=1,
        rule="type.broad",
        message="broad payload",
        severity="error",
        scope="file",
    )
    baseline_capture = SemanticCapture(
        workload="js-single",
        scale=40,
        audit=AuditMode.ALL,
        report=Report(mode="all", files=1, findings=(line_finding,)),
        exit_code=1,
        stderr="",
    )
    current_capture = SemanticCapture(
        workload="js-single",
        scale=40,
        audit=AuditMode.ALL,
        report=Report(mode="all", files=1, findings=(file_finding,)),
        exit_code=1,
        stderr="",
    )

    comparison = SemanticBaseline.from_captures((baseline_capture,)).compare(
        SemanticBaseline.from_captures((current_capture,))
    )

    assert not comparison.equal
    difference = comparison.differences[0]
    assert difference.missing_findings == (line_finding,)
    assert difference.added_findings == (file_finding,)
    text = render_comparison_text(comparison)
    assert "missing finding: src/perf.js:1:1 type.broad [error] scope=line" in text
    assert "added finding: src/perf.js:1:1 type.broad [error] scope=file" in text


@pytest.mark.parametrize(
    ("platform_name", "ru_maxrss", "expected"),
    (
        ("linux", 4096, 4096 * 1024),
        ("darwin", 4096, 4096),
    ),
)
def test_peak_rss_conversion_uses_platform_unit(
    platform_name: str, ru_maxrss: int, expected: int
) -> None:
    assert peak_rss_bytes_from_maxrss(ru_maxrss, platform_name) == expected


def test_measured_runner_rejects_missing_wait4(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delattr(os, "wait4")

    with pytest.raises(ExecutionError, match="wait4"):
        MeasuredRunner(60.0)
    code = main(["--root", str(tmp_path), "--warmup", "0", "--runs", "1"])

    captured = capsys.readouterr()
    assert code == 1
    assert "wait4" in captured.err
    assert "Traceback" not in captured.err


def test_synthetic_output_ancestor_cannot_write_inside_root(tmp_path: Path) -> None:
    output = tmp_path / "det1"
    protected = output / "js-single" / "40" / "src"
    protected.mkdir(parents=True)
    target = protected / "perf.js"
    target.write_text("original", encoding="utf-8")
    context = WorkloadContext(artifacts=output, root=protected)

    with pytest.raises(WorkloadError, match="outside the protected repository root"):
        prepared = WORKLOAD_GENERATORS["js-single"].prepare(context, 40, AuditMode.ALL)
        pytest.fail(f"workload unexpectedly prepared {prepared.root}")

    assert target.read_text(encoding="utf-8") == "original"


def test_git_output_ancestor_cannot_write_inside_root(tmp_path: Path) -> None:
    output = tmp_path / "git_artifacts"
    protected = output / "git-change" / "staged-50" / ".pluvy"
    protected.mkdir(parents=True)
    target = protected / "pluvy.json"
    target.write_text("original", encoding="utf-8")
    context = WorkloadContext(artifacts=output, root=protected)

    with pytest.raises(WorkloadError, match="outside the protected repository root"):
        prepared = WORKLOAD_GENERATORS["git-change"].prepare(context, 50, AuditMode.STAGED)
        pytest.fail(f"workload unexpectedly prepared {prepared.root}")

    assert target.read_text(encoding="utf-8") == "original"
    assert not (protected.parent / ".git").exists()
