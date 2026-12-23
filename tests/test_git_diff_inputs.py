"""Git diff inputs: configured diff colors must not hide changed source lines."""

import subprocess
from pathlib import Path

import pytest

from pluvy.cli import main
from pluvy.diagnostics import Report

_POLICY = '{"version": 2, "include": ["*"]}'
_BROAD = "value: object = 1\n"
_EXPECTED: dict[str, tuple[tuple[str, int, str], ...]] = {
    "new": (("new_source.py", 1, "type.annotation"),),
    "modified": (("modified.py", 2, "type.annotation"),),
    "deleted_lines": (("deleted_lines.py", 1, "type.annotation"),),
}


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        ("git", "-C", str(root), *arguments), check=True, capture_output=True, text=True
    ).stdout


def _changed_repository(root: Path, category: str) -> Path:
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "gate@example.invalid")
    _git(root, "config", "user.name", "Gate Test")
    (root / ".pluvy").mkdir()
    (root / ".pluvy" / "pluvy.json").write_text(_POLICY)
    baselines = {
        "new": {"base.py": "x = 1\n"},
        "modified": {"modified.py": "x = 1\n"},
        "deleted_lines": {"deleted_lines.py": f"first = 1\n{_BROAD}"},
    }[category]
    changes = {
        "new": {"new_source.py": _BROAD},
        "modified": {"modified.py": f"x = 1\n{_BROAD}"},
        "deleted_lines": {"deleted_lines.py": _BROAD},
    }[category]
    for name, content in baselines.items():
        (root / name).write_text(content)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "fixture")
    for name, content in changes.items():
        (root / name).write_text(content)
    return root


@pytest.mark.parametrize("category", ["new", "modified", "deleted_lines"])
@pytest.mark.parametrize("mode", ["base", "staged"])
def test_git_color_configuration_matches_uncolored_findings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mode: str,
    category: str,
) -> None:
    repository = _changed_repository(tmp_path, category)
    if mode == "staged":
        _git(repository, "add", "-A")
    revision = ["HEAD"] if mode == "base" else []
    arguments = ["--root", str(repository), f"--{mode}", *revision, "--format", "json"]
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "color.ui")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "never")
    uncolored_status = main(arguments)
    uncolored = Report.model_validate_json(capsys.readouterr().out)
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "always")
    colored_status = main(arguments)
    colored = Report.model_validate_json(capsys.readouterr().out)

    observed = [(finding.path, finding.line, finding.rule) for finding in colored.findings]
    assert colored_status == uncolored_status == 1
    assert colored.findings == uncolored.findings
    assert observed == list(_EXPECTED[category])
