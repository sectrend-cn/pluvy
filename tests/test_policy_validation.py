"""Policy patterns that select no source files warn during full audits."""

import subprocess
from pathlib import Path

import pytest

from pluvy.cli import main
from pluvy.diagnostics import Report

_VENDOR_SOURCE = "import vendor\n\n\ndef load() -> str:\n    return vendor.fetch()\n"


def _write_policy(root: Path, policy: str) -> None:
    (root / ".pluvy").mkdir(exist_ok=True)
    (root / ".pluvy/pluvy.json").write_text(policy + "\n")


def _write_clean_source(root: Path) -> None:
    source = root / "pkg" / "core" / "a.py"
    source.parent.mkdir(parents=True)
    source.write_text("def run() -> int:\n    return 1\n")


def test_unmatched_include_and_boundary_source_patterns_warn(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_policy(
        tmp_path,
        '{"include":["pkg/*","pkg/nonexistent/*"],"checkers":{"architecture.import":'
        '{"boundaries":[{"name":"old core does not depend on old ui",'
        '"sources":["pkg/deleted_core/*"],"forbidden_imports":["example/pkg/deleted_ui/*"]}]}}}',
    )
    _write_clean_source(tmp_path)

    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    warnings = {finding.rule: finding for finding in report.findings}
    assert set(warnings) == {"policy.include", "architecture.import"}
    assert all(finding.severity == "warning" for finding in report.findings)
    assert all(finding.path == ".pluvy/pluvy.json" for finding in report.findings)
    assert (
        warnings["policy.include"].message
        == "include pattern 'pkg/nonexistent/*' matches no selected source files"
    )
    assert "pkg/deleted_core/*" in warnings["architecture.import"].message
    assert "old core does not depend on old ui" in warnings["architecture.import"].message


def test_unmatched_include_warning_is_reported_in_text_mode(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_policy(tmp_path, '{"include":["pkg/*","pkg/missing/*"]}')
    _write_clean_source(tmp_path)

    assert main(["--root", str(tmp_path), "--all"]) == 0
    output = capsys.readouterr().out
    assert ".pluvy/pluvy.json:1:1: warning: policy.include:" in output
    assert "pkg/missing/*" in output


def test_include_pattern_excluded_from_selection_warns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_policy(tmp_path, '{"include":["pkg/*","pkg/ignored.py"],"exclude":["pkg/ignored.py"]}')
    _write_clean_source(tmp_path)
    (tmp_path / "pkg" / "ignored.py").write_text("def run() -> int:\n    return 1\n")

    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert [finding.rule for finding in report.findings] == ["policy.include"]
    assert report.findings[0].message == (
        "include pattern 'pkg/ignored.py' matches no selected source files"
    )


@pytest.mark.parametrize(
    ("owner_paths", "stale_patterns"),
    [
        ('["app.py", "gone/*", ""]', ("gone/*", "")),
        ('["app.py", "gone/*"]', ("gone/*",)),
        ('["app.py", ""]', ("",)),
    ],
)
def test_unmatched_owner_path_patterns_warn(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    owner_paths: str,
    stale_patterns: tuple[str, ...],
) -> None:
    _write_policy(
        tmp_path,
        '{"include":["*.py"],"checkers":{"architecture.owner":{"owners":'
        '[{"name":"application","paths":' + owner_paths + "}]}}}",
    )
    (tmp_path / "app.py").write_text("def run() -> int:\n    return 1\n")

    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert [finding.rule for finding in report.findings] == ["architecture.owner"] * len(
        stale_patterns
    )
    assert all(finding.path == ".pluvy/pluvy.json" for finding in report.findings)
    assert all(finding.line == 1 for finding in report.findings)
    assert all(finding.column == 1 for finding in report.findings)
    assert all(finding.severity == "warning" for finding in report.findings)
    assert sorted(finding.message for finding in report.findings) == sorted(
        f"owner 'application' path pattern {pattern!r} matches no selected source files"
        for pattern in stale_patterns
    )


def test_unmatched_owner_paths_are_not_reported_in_change_mode(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_policy(
        tmp_path,
        '{"include":["*.py"],"checkers":{"architecture.owner":{"owners":'
        '[{"name":"application","paths":["app.py","gone/*",""]}]}}}',
    )
    (tmp_path / "app.py").write_text("def run() -> int:\n    return 1\n")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(
        tmp_path,
        "-c",
        "user.name=Pluvy Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-q",
        "-m",
        "initial",
    )

    assert main(["--root", str(tmp_path), "--base", "HEAD", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.findings == ()


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(("git", "-C", str(root), *arguments), check=True, capture_output=True, text=True)


def test_unmatched_structure_and_object_model_paths_warn(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_policy(
        tmp_path,
        '{"checkers":{"architecture.structure":{"placements":[{"name":"rules home",'
        '"paths":["src/deleted/*"],"allowed_paths":["src/*"]}]},'
        '"architecture.object_model":{"paths":["src/deleted/*"]}}}',
    )
    (tmp_path / "app.py").write_text("def run() -> int:\n    return 1\n")

    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert {finding.rule for finding in report.findings} == {
        "architecture.structure",
        "architecture.object_model",
    }
    assert all(finding.severity == "warning" for finding in report.findings)
    structure = next(
        finding for finding in report.findings if finding.rule == "architecture.structure"
    )
    assert "src/deleted/*" in structure.message
    assert "rules home" in structure.message


def test_matching_patterns_do_not_emit_warnings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_policy(
        tmp_path,
        '{"include":["app.py","src/*"],"checkers":{"architecture.import":{"boundaries":'
        '[{"name":"domain","sources":["src/domain/*"],"forbidden_imports":["blocked/*"]}]},'
        '"architecture.structure":{"placements":[{"name":"rules home",'
        '"paths":["src/domain/*"],"allowed_paths":["src/*"]}]},'
        '"architecture.owner":{"owners":[{"name":"all","paths":["app.py","src/*"]}]},'
        '"architecture.object_model":{"paths":["src/domain/*"]}}}',
    )
    (tmp_path / "app.py").write_text("def run() -> int:\n    return 1\n")
    domain = tmp_path / "src" / "domain"
    domain.mkdir(parents=True)
    (domain / "feature.ts").write_text("export const value: number = 1;\n")

    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.findings == ()


@pytest.mark.parametrize(
    ("checker", "checker_policy"),
    [
        (
            "architecture.import",
            '{"enabled": false, "boundaries": [{"name": "old", "sources": ["gone/*"], '
            '"forbidden_imports": ["example/*"]}]}',
        ),
        (
            "architecture.structure",
            '{"enabled": false, "placements": [{"name": "old", "paths": ["gone/*"], '
            '"allowed_paths": ["app.py"]}]}',
        ),
        ("architecture.object_model", '{"enabled": false, "paths": ["gone/*"]}'),
        (
            "architecture.owner",
            '{"enabled": false, "owners": [{"name": "old", "paths": ["gone/*"]}]}',
        ),
    ],
)
def test_disabled_architecture_checkers_do_not_warn_but_include_does(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    checker: str,
    checker_policy: str,
) -> None:
    _write_policy(
        tmp_path,
        '{"include": ["app.py", "gone/*"], "checkers": {"'
        + checker
        + '": '
        + checker_policy
        + "}}",
    )
    (tmp_path / "app.py").write_text("def run() -> int:\n    return 1\n")

    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert checker in report.disabled_checkers
    assert [finding.rule for finding in report.findings] == ["policy.include"]
    assert all(finding.severity == "warning" for finding in report.findings)
    assert "gone/*" in report.findings[0].message


def test_third_party_module_liveness_ab_pair(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_policy(
        tmp_path,
        '{"include":["app.py"],"third_party_modules":["vendro"]}',
    )
    (tmp_path / "app.py").write_text(_VENDOR_SOURCE)

    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.files == 1
    assert report.disabled_checkers == ()
    assert len(report.findings) == 1
    warning = report.findings[0]
    assert (warning.path, warning.line, warning.column) == (".pluvy/pluvy.json", 1, 1)
    assert (warning.rule, warning.severity, warning.scope) == ("type.boundary", "warning", "file")
    assert warning.message == "third-party module 'vendro' matches no selected source imports"

    _write_policy(
        tmp_path,
        '{"include":["app.py"],"third_party_modules":["vendor"]}',
    )
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert [
        (finding.path, finding.line, finding.column, finding.rule) for finding in report.findings
    ] == [("app.py", 5, 12, "type.boundary")]
    assert all(finding.severity == "error" for finding in report.findings)


def test_empty_third_party_modules_stay_silent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_policy(tmp_path, '{"include":["app.py"],"third_party_modules":[]}')
    (tmp_path / "app.py").write_text(_VENDOR_SOURCE)

    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.findings == ()


def test_each_unmatched_third_party_module_warns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_policy(
        tmp_path,
        '{"include":["app.py"],"third_party_modules":["alpha.lib","beta.lib"]}',
    )
    (tmp_path / "app.py").write_text("def run() -> int:\n    return 1\n")

    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert [finding.rule for finding in report.findings] == ["type.boundary", "type.boundary"]
    assert [finding.message for finding in report.findings] == [
        "third-party module 'alpha.lib' matches no selected source imports",
        "third-party module 'beta.lib' matches no selected source imports",
    ]
    assert all(finding.severity == "warning" for finding in report.findings)
    assert all(finding.path == ".pluvy/pluvy.json" for finding in report.findings)


def test_disabled_type_boundary_suppresses_module_liveness_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_policy(
        tmp_path,
        '{"include":["app.py"],"third_party_modules":["vendro"],'
        '"checkers":{"type.boundary":{"enabled":false}}}',
    )
    (tmp_path / "app.py").write_text(_VENDOR_SOURCE)

    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.findings == ()
    assert report.disabled_checkers == ("type.boundary",)


@pytest.mark.parametrize(
    "mode_args",
    [
        ("--base", "HEAD"),
        ("--staged",),
    ],
)
def test_third_party_module_liveness_is_silent_in_change_modes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    mode_args: tuple[str, ...],
) -> None:
    _write_policy(
        tmp_path,
        '{"include":["app.py"],"third_party_modules":["vendro"]}',
    )
    app = tmp_path / "app.py"
    app.write_text(_VENDOR_SOURCE)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(
        tmp_path,
        "-c",
        "user.name=Pluvy Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-q",
        "-m",
        "initial",
    )
    app.write_text('import vendor\n\n\ndef load() -> str:\n    return "ok"\n')
    _git(tmp_path, "add", "app.py")

    assert main(["--root", str(tmp_path), *mode_args, "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.files == 1
    assert report.findings == ()


def test_recovered_source_import_counts_as_configured_module_usage(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    _write_policy(tmp_path, '{"include":["app.py"],"third_party_modules":["vendor"]}')
    (tmp_path / "app.py").write_text(_VENDOR_SOURCE + "\n)\n")

    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.findings == ()
    assert "syntax warning" in caplog.text
