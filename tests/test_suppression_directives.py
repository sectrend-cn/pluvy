"""Verify suppression directives resolve against the selected Git snapshot in change modes."""

import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from pluvy.cli import main
from pluvy.models import Report


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        ("git", "-C", str(root), *arguments), check=True, capture_output=True, text=True
    ).stdout


@pytest.mark.parametrize("mode", ["--base", "--staged"])
@pytest.mark.parametrize("operation", ["add", "remove", "replace"])
def test_changed_suppression_selects_following_target(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    mode: str,
    operation: str,
) -> None:
    directive = "// pluvy: ignore-next-line type.broad -- Serialized fixture.\n"
    prefix = "export const unrelated = 1;\n"
    target = "const input = JSON.stringify(payload) as Payload;\n"
    source = repository / "test.ts"
    source.write_text(prefix + ("" if operation == "add" else directive) + target)
    assert _git(repository, "add", "test.ts") == ""
    assert _git(repository, "commit", "-qm", "suppression fixture") == ""
    replacement = {"add": directive, "remove": "", "replace": "// ordinary explanation\n"}
    source.write_text(prefix + replacement[operation] + target)
    options = ["HEAD"] if mode == "--base" else []
    if mode == "--staged":
        assert _git(repository, "add", "test.ts") == ""
    assert main(["--root", str(repository), mode, *options, "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    expected = {"type.assertion"} if operation == "add" else {"type.assertion", "type.broad"}
    assert {f.rule for f in report.findings} == expected
    assert {f.line for f in report.findings} == {2 if operation == "remove" else 3}


def test_unstaged_directive_cannot_suppress_index_finding(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = repository / "test.ts"
    target = "const input = JSON.stringify(payload);\n"
    source.write_text(target)
    assert _git(repository, "add", "test.ts") == ""
    source.write_text("// pluvy: ignore-next-line type.broad -- Fixture.\n" + target)
    assert main(["--root", str(repository), "--staged", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert [(f.path, f.line, f.rule) for f in report.findings] == [("test.ts", 1, "type.broad")]


def test_staged_directive_is_independent_of_disk_removal(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = repository / "test.ts"
    target = "const input = JSON.stringify(payload);\n"
    source.write_text("// pluvy: ignore-next-line type.broad -- Fixture.\n" + target)
    assert _git(repository, "add", "test.ts") == ""
    source.write_text(target)
    assert main(["--root", str(repository), "--staged", "--format", "json"]) == 0
    assert Report.model_validate_json(capsys.readouterr().out).findings == ()


@dataclass(frozen=True)
class _SuppressionSource:
    """Bind one repository file to a language's directive marker and target."""

    filename: str
    prefix: str
    directive: str
    target: str

    def body(self, middle: str) -> str:
        return self.prefix + middle + self.target


_PYTHON_SUPPRESSION = _SuppressionSource(
    "test.py",
    "from typing import Any\n",
    "# pluvy: ignore-next-line type.annotation -- Serialized fixture.\n",
    "x: Any = 1\n",
)
_GO_SUPPRESSION = _SuppressionSource(
    "test.go",
    "package sample\n",
    "// pluvy: ignore-next-line type.broad -- Serialized fixture.\n",
    "type Input any\n",
)
_JAVA_SUPPRESSION = _SuppressionSource(
    "Sample.java",
    "class Sample {\n",
    "// pluvy: ignore-next-line type.broad -- Serialized fixture.\n",
    "void run(Object value) { consume(value); }\n}\n",
)


def _write_suppression_source(repository: Path, fixture: _SuppressionSource, middle: str) -> None:
    (repository / fixture.filename).write_text(fixture.body(middle))


@pytest.mark.parametrize("mode", ["--base", "--staged"])
@pytest.mark.parametrize("operation", ["add", "remove", "replace"])
def test_python_changed_suppression_matrix(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    mode: str,
    operation: str,
) -> None:
    fixture = _PYTHON_SUPPRESSION
    _write_suppression_source(repository, fixture, "" if operation == "add" else fixture.directive)
    assert _git(repository, "add", fixture.filename) == ""
    assert _git(repository, "commit", "-qm", "python suppression fixture") == ""
    replacement = {"add": fixture.directive, "remove": "", "replace": "# explanation\n"}
    _write_suppression_source(repository, fixture, replacement[operation])
    options = ["HEAD"] if mode == "--base" else []
    if mode == "--staged":
        assert _git(repository, "add", fixture.filename) == ""
    assert main(["--root", str(repository), mode, *options, "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    expected = {"type.broad"} if operation == "add" else {"type.annotation", "type.broad"}
    assert {f.rule for f in report.findings} == expected
    assert {f.line for f in report.findings} == {2 if operation == "remove" else 3}


@pytest.mark.parametrize(("mode", "operation"), [("--base", "add"), ("--staged", "remove")])
def test_go_changed_suppression_samples(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    mode: str,
    operation: str,
) -> None:
    fixture = _GO_SUPPRESSION
    _write_suppression_source(repository, fixture, "" if operation == "add" else fixture.directive)
    assert _git(repository, "add", fixture.filename) == ""
    assert _git(repository, "commit", "-qm", "go suppression fixture") == ""
    _write_suppression_source(repository, fixture, fixture.directive if operation == "add" else "")
    options = ["HEAD"] if mode == "--base" else []
    if mode == "--staged":
        assert _git(repository, "add", fixture.filename) == ""
    exit_code = main(["--root", str(repository), mode, *options, "--format", "json"])
    report = Report.model_validate_json(capsys.readouterr().out)
    expected = [] if operation == "add" else [(fixture.filename, 2, "type.broad")]
    assert exit_code == (0 if operation == "add" else 1)
    assert [(f.path, f.line, f.rule) for f in report.findings] == expected


@pytest.mark.parametrize(("mode", "operation"), [("--base", "replace"), ("--staged", "add")])
def test_java_changed_suppression_samples(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    mode: str,
    operation: str,
) -> None:
    fixture = _JAVA_SUPPRESSION
    _write_suppression_source(repository, fixture, "" if operation == "add" else fixture.directive)
    assert _git(repository, "add", fixture.filename) == ""
    assert _git(repository, "commit", "-qm", "java suppression fixture") == ""
    replacement = fixture.directive if operation == "add" else "// explanation\n"
    _write_suppression_source(repository, fixture, replacement)
    options = ["HEAD"] if mode == "--base" else []
    if mode == "--staged":
        assert _git(repository, "add", fixture.filename) == ""
    exit_code = main(["--root", str(repository), mode, *options, "--format", "json"])
    report = Report.model_validate_json(capsys.readouterr().out)
    expected = [] if operation == "add" else [(fixture.filename, 3, "type.broad")]
    assert exit_code == (0 if operation == "add" else 1)
    assert [(f.path, f.line, f.rule) for f in report.findings] == expected


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        (_PYTHON_SUPPRESSION, [("type.annotation", 2), ("type.broad", 2)]),
        (_GO_SUPPRESSION, [("type.broad", 2)]),
    ],
    ids=["python", "go"],
)
def test_unstaged_directive_cannot_suppress_index_finding_in_any_language(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    fixture: _SuppressionSource,
    expected: list[tuple[str, int]],
) -> None:
    _write_suppression_source(repository, fixture, "")
    assert _git(repository, "add", fixture.filename) == ""
    _write_suppression_source(repository, fixture, fixture.directive)
    assert main(["--root", str(repository), "--staged", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert [(f.rule, f.line) for f in report.findings] == expected


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [(_PYTHON_SUPPRESSION, [("type.broad", 3)]), (_JAVA_SUPPRESSION, [])],
    ids=["python", "java"],
)
def test_staged_directive_is_independent_of_disk_removal_in_any_language(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    fixture: _SuppressionSource,
    expected: list[tuple[str, int]],
) -> None:
    _write_suppression_source(repository, fixture, fixture.directive)
    assert _git(repository, "add", fixture.filename) == ""
    _write_suppression_source(repository, fixture, "")
    exit_code = main(["--root", str(repository), "--staged", "--format", "json"])
    report = Report.model_validate_json(capsys.readouterr().out)
    assert exit_code == (1 if expected else 0)
    assert [(f.rule, f.line) for f in report.findings] == expected


def test_directive_marker_in_diff_filename_does_not_expand_scope(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    filename = "pluvy:example.ts"
    source = repository / filename
    source.write_text("type Old = any;\nexport const changed = 1;\n")
    assert _git(repository, "add", filename) == ""
    assert _git(repository, "commit", "-qm", "filename fixture") == ""
    source.write_text("type Old = any;\nexport const changed = 2;\n")
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 0
    assert Report.model_validate_json(capsys.readouterr().out).findings == ()
