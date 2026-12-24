"""Policy patterns that select no source files warn during full audits."""

import subprocess
from pathlib import Path

import pytest

from pluvy.cli import main
from pluvy.diagnostics import Report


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
