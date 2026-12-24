"""Verify fail-closed CLI behavior and exact Git snapshot selection in isolated repos."""

import importlib.metadata
import io
import subprocess
import sys
from pathlib import Path

import pytest

from pluvy.cli import main
from pluvy.models import Report


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        ("git", "-C", str(root), *arguments), check=True, capture_output=True, text=True
    ).stdout


def test_full_json_report_has_declared_scope(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--root", str(repository), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.files == 1
    assert report.mode == "all"
    assert report.findings == ()


def test_staged_reads_index_instead_of_working_copy(repository: Path) -> None:
    (repository / "app.py").write_text("def run(value):\n    return value\n")
    _git(repository, "add", "app.py")
    (repository / "app.py").write_text("def run(value: int) -> int:\n    return value\n")
    working_copy = (repository / "app.py").read_bytes()
    before = _git(repository, "status", "--porcelain=v1")
    assert main(["--root", str(repository), "--staged"]) == 1
    assert (repository / "app.py").read_bytes() == working_copy
    assert _git(repository, "status", "--porcelain=v1") == before


def test_staged_ignores_unstaged_invalid_source(repository: Path) -> None:
    (repository / "app.py").write_text("def run() -> int:\n    return 2\n")
    _git(repository, "add", "app.py")
    (repository / "app.py").write_text("def broken(:")
    assert main(["--root", str(repository), "--staged"]) == 0


def test_base_includes_complete_untracked_sources(repository: Path) -> None:
    (repository / "new name\nfile.ts").write_text("type Payload = any;")
    assert main(["--root", str(repository), "--base", "HEAD"]) == 1


def test_deleted_sources_do_not_fail_or_get_read(repository: Path) -> None:
    (repository / "app.py").unlink()
    assert main(["--root", str(repository), "--base", "HEAD"]) == 0


def test_staged_policy_changes_require_full_review(repository: Path) -> None:
    (repository / ".pluvy/pluvy.json").write_text('{"include": []}')
    _git(repository, "add", ".pluvy/pluvy.json")
    assert main(["--root", str(repository), "--staged"]) == 2


def test_unstaged_policy_cannot_weaken_staged_gate(repository: Path) -> None:
    (repository / "app.py").write_text("def run(value):\n    return value")
    _git(repository, "add", "app.py")
    (repository / ".pluvy/pluvy.json").write_text('{"include": []}')
    assert main(["--root", str(repository), "--staged"]) == 1


@pytest.mark.parametrize(
    "policy",
    [
        '{"unknown_setting": true}',
        '{"checkers": {"function_size": {"lines": 0}}}',
        '{"checkers": {"function_size": {"lines": "50"}}}',
        '{"version": 3}',
        "{",
    ],
)
def test_malformed_or_unsupported_policy_is_an_error(repository: Path, policy: str) -> None:
    (repository / ".pluvy/pluvy.json").write_text(policy)
    assert main(["--root", str(repository), "--all"]) == 2


def test_unknown_base_and_missing_policy_are_errors(repository: Path) -> None:
    assert main(["--root", str(repository), "--base", "does-not-exist"]) == 2
    assert main(["--root", str(repository), "--all", "--config", "absent.json"]) == 2


def test_empty_audit_and_outside_config_are_errors(repository: Path) -> None:
    (repository / ".pluvy/pluvy.json").write_text('{"include": []}')
    assert main(["--root", str(repository), "--all"]) == 2
    assert main(["--root", str(repository), "--all", "--config", "../policy.json"]) == 2


@pytest.mark.parametrize("mode", ["--base", "--staged"])
@pytest.mark.parametrize(
    "config", [".pluvy/pluvy.json", "./.pluvy/pluvy.json", ".pluvy//pluvy.json"]
)
def test_incremental_modes_accept_equivalent_policy_paths(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    mode: str,
    config: str,
) -> None:
    source = repository / "app.py"
    source.write_text("def run(value):\n    return value\n")
    options = ["HEAD"] if mode == "--base" else []
    if mode == "--staged":
        assert _git(repository, "add", "app.py") == ""
    canonical_exit = main(["--root", str(repository), mode, *options, "--format", "json"])
    canonical = Report.model_validate_json(capsys.readouterr().out)
    assert canonical.findings
    exit_code = main(
        [
            "--root",
            str(repository),
            mode,
            *options,
            "--config",
            config,
            "--format",
            "json",
        ]
    )
    equivalent = Report.model_validate_json(capsys.readouterr().out)
    assert exit_code == canonical_exit
    assert equivalent == canonical


def test_staged_policy_change_rejects_equivalent_policy_path(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / ".pluvy/pluvy.json").write_text('{"include": []}')
    assert _git(repository, "add", ".pluvy/pluvy.json") == ""
    assert main(["--root", str(repository), "--staged", "--config", "./.pluvy/pluvy.json"]) == 2
    assert "Policy changed in index" in capsys.readouterr().err


@pytest.mark.parametrize("mode", ["--base", "--staged"])
@pytest.mark.parametrize("outside", ["absolute", "parent"])
def test_incremental_modes_reject_outside_policy_paths(
    repository: Path, mode: str, outside: str
) -> None:
    config = str(repository / ".pluvy/pluvy.json") if outside == "absolute" else "../policy.json"
    options = ["HEAD"] if mode == "--base" else []
    assert main(["--root", str(repository), mode, *options, "--config", config]) == 2


def test_symlink_sources_are_rejected(repository: Path) -> None:
    (repository / "link.py").symlink_to(repository / "app.py")
    assert main(["--root", str(repository), "--all"]) == 2
    _git(repository, "add", "link.py")
    assert main(["--root", str(repository), "--staged"]) == 2


def test_invalid_utf8_is_an_error(repository: Path) -> None:
    (repository / "app.py").write_bytes(b"\xff")
    assert main(["--root", str(repository), "--all"]) == 2


def test_public_cli_reports_type_violation(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "payload.ts").write_text("type Payload = any;\n")

    assert main(["--root", str(repository), "--all"]) == 1
    assert "type.broad" in capsys.readouterr().out


def test_public_cli_reports_metric_violation(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    branches = " ".join(f"if (value === {index}) {{}}" for index in range(10))
    (repository / "branches.js").write_text(f"function run(value) {{ {branches} }}\n")

    assert main(["--root", str(repository), "--all"]) == 1
    assert "size.complexity" in capsys.readouterr().out


def test_public_cli_reports_architecture_violation(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / ".pluvy/pluvy.json").write_text(
        '{"checkers":{"architecture.import":{"boundaries":[{"name":"domain",'
        '"sources":["src/domain/*"],"forbidden_imports":["blocked/*"]}]}}}\n'
    )
    source = repository / "src" / "domain" / "feature.ts"
    source.parent.mkdir(parents=True)
    source.write_text('import { Item } from "blocked/package";\n')

    assert main(["--root", str(repository), "--all"]) == 1
    assert "architecture.import" in capsys.readouterr().out


def test_unstaged_disable_does_not_change_staged_enforcement(repository: Path) -> None:
    (repository / "app.py").write_text("def run(value):\n    return value")
    _git(repository, "add", "app.py")
    (repository / ".pluvy/pluvy.json").write_text(
        '{"checkers":{"type.signature":{"enabled":false}}}'
    )
    assert main(["--root", str(repository), "--all"]) == 0
    assert main(["--root", str(repository), "--staged"]) == 1
    _git(repository, "add", ".pluvy/pluvy.json")
    assert main(["--root", str(repository), "--staged"]) == 2


def test_default_policy_does_not_fall_back_to_root(tmp_path: Path) -> None:
    (tmp_path / "pluvy.json").write_text('{"version": 2}')
    (tmp_path / "app.py").write_text("value: int = 1\n")
    assert main(["--root", str(tmp_path), "--all"]) == 2
    assert main(["--root", str(tmp_path), "--all", "--config", "pluvy.json"]) == 0


def test_explicit_policy_overrides_default(repository: Path) -> None:
    (repository / "pluvy.json").write_text('{"include": []}')
    assert main(["--root", str(repository), "--all"]) == 0
    assert main(["--root", str(repository), "--all", "--config", "pluvy.json"]) == 2


def test_example_policy_enforces_root_relative_boundaries(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    example = Path(__file__).parents[1] / "examples/.pluvy/pluvy.json"
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_bytes(example.read_bytes())
    source = tmp_path / "src/domain/feature.ts"
    source.parent.mkdir(parents=True)
    source.write_text("export const value: number = 1;\n")
    assert main(["--root", str(tmp_path), "--all"]) == 0
    capsys.readouterr()
    source.write_text('import { value } from "../adapters/storage";\n')
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert any(
        finding.rule == "architecture.import" and finding.severity == "error"
        for finding in report.findings
    )
    assert not any(
        finding.rule == "architecture.owner" and finding.severity == "error"
        for finding in report.findings
    )


def test_global_exclusion_keeps_other_files_in_the_audit(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (repository / "deferred").mkdir()
    (repository / "deferred/bad.py").write_text("value: object = None\n")
    (repository / "app.py").write_text("value: object = None\n")
    (repository / ".pluvy/pluvy.json").write_text('{"exclude":["deferred/*"]}')
    assert main(["--root", str(repository), "--all", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.files == 1
    assert {f.path for f in report.findings} == {"app.py"}


def test_checker_path_exclusions_are_not_silently_accepted(repository: Path) -> None:
    (repository / ".pluvy/pluvy.json").write_text(
        '{"checkers":{"type.broad":{"exclude":["deferred/*"]}}}'
    )
    assert main(["--root", str(repository), "--all"]) == 2


def test_staged_encoding_configuration_uses_index_policy(repository: Path) -> None:
    (repository / "app.py").write_text("import codec\nvalue = codec.encode({})\n")
    _git(repository, "add", "app.py")
    (repository / ".pluvy/pluvy.json").write_text(
        '{"checkers":{"type.broad":{"encoding":{"encoders":["codec.encode"]}}}}'
    )
    assert main(["--root", str(repository), "--all"]) == 1
    assert main(["--root", str(repository), "--staged"]) == 0
    _git(repository, "add", ".pluvy/pluvy.json")
    assert main(["--root", str(repository), "--staged"]) == 2


@pytest.mark.parametrize("option", ["--version", "-V"])
def test_version_prints_installed_version_without_a_mode(
    option: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLUMNS", "28")
    with pytest.raises(SystemExit) as excinfo:
        sys.exit(main([option]))
    assert excinfo.value.code == 0
    assert capsys.readouterr().out == f"pluvy {importlib.metadata.version('pluvy')}\n"


def test_help_lists_version_option(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    with pytest.raises(SystemExit) as excinfo:
        sys.exit(main(["--help"]))
    assert excinfo.value.code == 0
    assert "-V, --version" in capsys.readouterr().out


@pytest.mark.parametrize("output", ["text", "json"])
def test_unencodable_report_stdout_is_a_gate_error(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    output: str,
) -> None:
    (repository / "报告.py").write_text("def read() -> int:\n    return 1\nread()\n")
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(io.BytesIO(), encoding="ascii"))

    assert main(["--root", str(repository), "--all", "--format", output]) == 2

    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("Architecture gate error: ")
    assert "Traceback" not in lines[0]


def test_utf8_report_keeps_non_ascii_path(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "报告.py").write_text("def read() -> int:\n    return 1\nread()\n")

    assert main(["--root", str(repository), "--all"]) == 0

    assert "报告.py:3:1: warning: unused.return:" in capsys.readouterr().out


def test_text_report_escapes_path_control_characters(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "a\nb\x1b[31m.py").write_text("x: object\n")

    assert main(["--root", str(repository), "--all"]) == 1

    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert len(lines) == 4
    assert lines[0].startswith("a\\nb\\x1b[31m.py:1:4: type.annotation: ")
    assert "\x1b" not in captured.out
    assert "\r" not in captured.out

    assert main(["--root", str(repository), "--all", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    finding = next(finding for finding in report.findings if finding.rule == "type.annotation")
    assert finding.path == "a\nb\x1b[31m.py"
    assert finding.message == "Preserve a concrete contract instead of object"


def test_text_report_escapes_message_control_characters(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "handler.py").write_text(
        'try:\n    int("oops")\nexcept (\n    ValueError,\n    Exception,\n):\n    pass\n'
    )

    assert main(["--root", str(repository), "--all"]) == 1
    captured = capsys.readouterr()
    text_lines = captured.out.splitlines()
    diagnostic_lines = [line for line in text_lines if "flow.swallow" in line]
    assert len(diagnostic_lines) == 1
    assert "The except (\\n    ValueError,\\n    Exception,\\n)" in diagnostic_lines[0]

    assert main(["--root", str(repository), "--all", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    finding = next(finding for finding in report.findings if finding.rule == "flow.swallow")
    assert "except (\n    ValueError,\n    Exception,\n)" in finding.message
    assert len(text_lines) == len(report.findings) + 3
