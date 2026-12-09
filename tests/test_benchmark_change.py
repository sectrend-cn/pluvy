"""Change-case loading, Git replay and changed-audit execution for the benchmark."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from pluvy.benchmark.corpus import CaseKind, CorpusError, ExpectedFinding, corpus_cases
from pluvy.benchmark.execution import CaseFailure, CaseRun, execute_case, pluvy_command
from pluvy.benchmark.report import build_report
from pluvy.benchmark.scoring import CaseResult
from pluvy.benchmark.workspace import (
    BASELINE_MESSAGE,
    WorkspaceError,
    change_repository,
    git_environment,
)

_POLICY = '{"version": 2, "include": ["tests/*"]}\n'
_KEPT = "def test_total_is_three() -> None:\n    total = 1 + 2\n    assert total == 3\n"
_SAMPLE = "def test_product_is_six() -> None:\n    product = 2 * 3\n    assert product == 6\n"
_DELETION = (
    '{"version": 1, "kind": "bad", "mode": "base", "pair": "test.deletion", "expected": ['
    '{"path": "tests/test_sample.py", "line": 1, "rule": "test.deletion"}]}'
)
_CLEAN = '{"version": 1, "kind": "good", "mode": "base", "pair": "test.deletion", "expected": []}'


def _write_tree(root: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _write_change(
    root: Path,
    manifest: str,
    before: dict[str, str],
    after: dict[str, str],
    case_id: str = "case",
) -> None:
    case_root = root / case_id
    case_root.mkdir(parents=True)
    (case_root / "case.json").write_text(manifest, encoding="utf-8")
    _write_tree(case_root / "before", before)
    _write_tree(case_root / "after", after)


def _project(*tests: tuple[str, str]) -> dict[str, str]:
    return {".pluvy/pluvy.json": _POLICY, **dict(tests)}


def _git_text(repository: Path, *arguments: str) -> str:
    completed = subprocess.run(
        ("git", *arguments),
        cwd=repository,
        capture_output=True,
        check=True,
        env=git_environment(),
    )
    return completed.stdout.decode("utf-8").strip()


def _reject_corpus(root: Path, match: str) -> None:
    with pytest.raises(CorpusError, match=match):
        cases = corpus_cases(root)
        pytest.fail(f"corpus unexpectedly loaded {len(cases)} cases")


def test_change_case_audits_after_against_before(tmp_path: Path) -> None:
    case_root = tmp_path / "case"
    _write_change(
        tmp_path,
        _DELETION,
        _project(("tests/test_kept.py", _KEPT), ("tests/test_sample.py", _SAMPLE)),
        _project(("tests/test_kept.py", _KEPT)),
    )

    case = corpus_cases(tmp_path)[0]

    assert case.root == case_root / "after"
    assert case.baseline == case_root / "before"
    assert case.kind is CaseKind.BAD
    assert case.expected == (
        ExpectedFinding(path="tests/test_sample.py", line=1, rule="test.deletion"),
    )


def test_full_audit_cases_keep_their_manifest_directory_as_root(tmp_path: Path) -> None:
    _write_tree(tmp_path / "case", _project(("tests/test_kept.py", _KEPT)))
    (tmp_path / "case" / "case.json").write_text(
        '{"version": 1, "kind": "good", "pair": "p", "expected": []}', encoding="utf-8"
    )

    case = corpus_cases(tmp_path)[0]

    assert case.root == tmp_path / "case"
    assert case.baseline is None


@pytest.mark.parametrize("missing", ["before", "after"])
def test_change_case_requires_both_trees(tmp_path: Path, missing: str) -> None:
    project = _project(("tests/test_kept.py", _KEPT))
    _write_change(tmp_path, _CLEAN, project, project)
    shutil.rmtree(tmp_path / "case" / missing)

    _reject_corpus(tmp_path, f"require a {missing}/ directory")


def test_change_case_requires_a_current_policy(tmp_path: Path) -> None:
    _write_change(
        tmp_path,
        _CLEAN,
        _project(("tests/test_kept.py", _KEPT)),
        {"tests/test_kept.py": _KEPT},
    )

    _reject_corpus(tmp_path, "missing after/.pluvy/pluvy.json")


def test_run_level_labels_are_rejected_in_full_audit_cases(tmp_path: Path) -> None:
    _write_tree(tmp_path / "case", _project(("tests/test_sample.py", _SAMPLE)))
    (tmp_path / "case" / "case.json").write_text(
        _DELETION.replace('"mode": "base", ', ""), encoding="utf-8"
    )

    _reject_corpus(tmp_path, "unknown diagnostic id 'test.deletion'")


def test_run_level_labels_must_exist_in_one_tree(tmp_path: Path) -> None:
    project = _project(("tests/test_kept.py", _KEPT))
    _write_change(tmp_path, _DELETION, project, project)

    _reject_corpus(tmp_path, "does not exist in either tree")


def test_run_level_labels_are_bounded_by_the_tree_holding_the_file(tmp_path: Path) -> None:
    _write_change(
        tmp_path,
        _DELETION.replace('"line": 1', '"line": 9'),
        _project(("tests/test_sample.py", _SAMPLE)),
        _project(("tests/test_kept.py", _KEPT)),
    )

    _reject_corpus(tmp_path, "expected line 9 is outside 'tests/test_sample.py'")


def test_unknown_audit_mode_is_an_invalid_manifest(tmp_path: Path) -> None:
    project = _project(("tests/test_kept.py", _KEPT))
    _write_change(tmp_path, _CLEAN.replace('"base"', '"staged"'), project, project)

    _reject_corpus(tmp_path, "invalid manifest")


def test_change_repository_commits_before_and_checks_out_after(tmp_path: Path) -> None:
    _write_tree(tmp_path / "before", {"kept.txt": "kept\n", "gone.txt": "gone\n"})
    _write_tree(tmp_path / "after", {"kept.txt": "changed\n", "new.txt": "new\n"})

    with change_repository(tmp_path / "before", tmp_path / "after", 60) as repository:
        assert _git_text(repository, "log", "--format=%s") == BASELINE_MESSAGE
        assert _git_text(repository, "show", "HEAD:gone.txt") == "gone"
        assert sorted(path.name for path in repository.iterdir()) == [
            ".git",
            "kept.txt",
            "new.txt",
        ]
        assert (repository / "kept.txt").read_text(encoding="utf-8") == "changed\n"
        held = repository

    assert not held.exists()
    assert (tmp_path / "before" / "gone.txt").is_file()
    assert not (tmp_path / "before" / ".git").exists()


def test_change_repository_ignores_inherited_git_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_tree(tmp_path / "before", {"file.txt": "before\n"})
    _write_tree(tmp_path / "after", {"file.txt": "after\n"})
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere.git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path))

    environment = git_environment()
    with change_repository(tmp_path / "before", tmp_path / "after", 60) as repository:
        assert _git_text(repository, "show", "HEAD:file.txt") == "before"

    assert "GIT_DIR" not in environment
    assert "GIT_WORK_TREE" not in environment
    assert not (tmp_path / "elsewhere.git").exists()


def test_change_repository_reports_git_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_tree(tmp_path / "before", {"file.txt": "before\n"})
    _write_tree(tmp_path / "after", {"file.txt": "after\n"})
    monkeypatch.setenv("PATH", str(tmp_path / "no-git"))

    with pytest.raises(WorkspaceError, match="could not run git init"):
        with change_repository(tmp_path / "before", tmp_path / "after", 60) as repository:
            pytest.fail(f"a repository was replayed without git at {repository}")


def test_pluvy_command_runs_change_audits_against_head(tmp_path: Path) -> None:
    command = pluvy_command(tmp_path, "python", ("--base", "HEAD"))

    assert command == (
        "python",
        "-P",
        "-m",
        "pluvy",
        "--root",
        str(tmp_path.resolve()),
        "--base",
        "HEAD",
        "--format",
        "json",
    )


def test_deleted_test_is_detected_by_the_real_changed_audit(tmp_path: Path) -> None:
    _write_change(
        tmp_path,
        _DELETION,
        _project(("tests/test_kept.py", _KEPT), ("tests/test_sample.py", _SAMPLE)),
        _project(("tests/test_kept.py", _KEPT)),
        "deleted",
    )
    _write_change(
        tmp_path,
        _CLEAN,
        _project(("tests/test_sample.py", _SAMPLE)),
        _project(("tests/test_sample.py", _SAMPLE + "    assert product > 5\n")),
        "strengthened",
    )

    outcomes = tuple(execute_case(case, 120.0, sys.executable) for case in corpus_cases(tmp_path))
    report = build_report(tmp_path, outcomes)

    assert all(isinstance(outcome, CaseRun) for outcome in outcomes)
    assert [case.result for case in report.cases] == [
        CaseResult.POSITIVE_HIT,
        CaseResult.NEGATIVE_PASS,
    ]
    assert report.metrics.findings.true_positives == 1
    assert report.metrics.findings.false_positives == 0
    assert report.complete


def test_change_case_without_git_is_an_execution_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(("tests/test_kept.py", _KEPT))
    _write_change(tmp_path, _CLEAN, project, project)
    case = corpus_cases(tmp_path)[0]
    monkeypatch.setenv("PATH", str(tmp_path / "no-git"))

    outcome = execute_case(case, 60.0, sys.executable)

    assert isinstance(outcome, CaseFailure)
    assert "could not run git init" in outcome.detail
