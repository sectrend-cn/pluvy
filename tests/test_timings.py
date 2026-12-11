"""Explicit stage timing stays optional and never writes the timing table to stdout."""

import re
from pathlib import Path

import pytest

from pluvy.analysis.timings import PREPARE_STAGE, PROJECT_SCOPE, RunTimings
from pluvy.cli import main
from pluvy.diagnostics import Report

_PLAIN_REPORT = """{
  "mode": "all",
  "scope": "full_files",
  "files": 1,
  "usage_files": 1,
  "findings": [],
  "disabled_checkers": []
}"""


_STAGE_ENTRY = re.compile(
    r"      \{\n"
    r'        "stage": "[^"]+",\n'
    r'        "language": "[^"]+",\n'
    r'        "seconds": [0-9.eE+-]+\n'
    r"      \}"
)


def _workspace(tmp_path: Path) -> Path:
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text("{}\n")
    (tmp_path / "app.py").write_text("def run() -> int:\n    return 1\n")
    return tmp_path


def test_durations_accumulate_by_stage_and_scope() -> None:
    timings = RunTimings()
    timings.add("bundle.builtin.architecture", "python", 0.5)
    timings.add("bundle.builtin.architecture", "python", 0.25)
    timings.add(PREPARE_STAGE, PROJECT_SCOPE, 0.125)
    assert [(stage.stage, stage.language, stage.seconds) for stage in timings.report().stages] == [
        ("bundle.builtin.architecture", "python", 0.75),
        (PREPARE_STAGE, PROJECT_SCOPE, 0.125),
    ]


def test_stage_measurement_is_explicit_and_optional() -> None:
    timings = RunTimings()
    with timings.stage(PREPARE_STAGE, PROJECT_SCOPE):
        pass
    stages = timings.report().stages
    assert [(stage.stage, stage.language) for stage in stages] == [(PREPARE_STAGE, PROJECT_SCOPE)]
    assert stages[0].seconds >= 0.0
    assert RunTimings().report().stages == ()


def test_disabled_timings_leave_the_json_report_byte_identical(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _workspace(tmp_path)
    assert main(["--root", str(root), "--all", "--format", "json"]) == 0
    written = capsys.readouterr().out
    assert written == _PLAIN_REPORT + "\n"
    assert Report.model_validate_json(written).timings is None


def test_enabled_timings_add_one_ordered_section(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _workspace(tmp_path)
    assert main(["--root", str(root), "--all", "--format", "json", "--timings"]) == 0
    written = capsys.readouterr().out
    report = Report.model_validate_json(written)
    assert report.timings is not None
    scopes = [(stage.stage, stage.language) for stage in report.timings.stages]
    assert scopes == sorted(scopes)
    assert (PREPARE_STAGE, PROJECT_SCOPE) in scopes
    assert ("bundle.builtin.architecture", "python") in scopes
    entries = _STAGE_ENTRY.findall(written)
    assert len(entries) == len(report.timings.stages)
    assert re.search(r'  "timings": \{\n    "stages": \[.*?\n    \]\n  \}', written, re.DOTALL)


def test_text_timings_are_reported_on_stderr_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _workspace(tmp_path)
    assert main(["--root", str(root), "--all"]) == 0
    plain = capsys.readouterr().out
    assert plain.startswith("Diagnostic scope: full_files.")
    assert main(["--root", str(root), "--all", "--timings"]) == 0
    captured = capsys.readouterr()
    assert captured.out == plain
    assert "Stage timings:" in captured.err
    assert f"{PREPARE_STAGE} [{PROJECT_SCOPE}]" in captured.err


def test_repeated_runs_do_not_accumulate_timing_state(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _workspace(tmp_path)
    options = ["--root", str(root), "--all", "--format", "json", "--timings"]
    assert main(options) == 0
    first = Report.model_validate_json(capsys.readouterr().out)
    assert first.timings is not None
    assert main(options) == 0
    second = Report.model_validate_json(capsys.readouterr().out)
    assert second.timings is not None
    first_scopes = [(stage.stage, stage.language) for stage in first.timings.stages]
    second_scopes = [(stage.stage, stage.language) for stage in second.timings.stages]
    assert first_scopes == second_scopes
    assert len(first_scopes) == len(set(first_scopes))
