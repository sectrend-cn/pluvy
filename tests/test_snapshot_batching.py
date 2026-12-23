"""Verify batched Git snapshots, diff segmentation and encoding regressions."""

import contextlib
import io
import os
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

from pluvy.cli import main
from pluvy.diagnostics import GateError, Report
from pluvy.plugins.builtins import builtin_registry
from pluvy.policy.models import Policy
from pluvy.snapshots import (
    Selection,
    _changed_lines,
    baseline_sources,
    changed_paths,
    deleted_sources,
    read_index,
    sources,
)
from pluvy.snapshots import (
    git as snapshot_git,
)

_WEIRD_BASELINE: dict[str, bytes] = {
    ".gitattributes": b"binary.py -diff\n",
    "space name.py": b"def f() -> int:\n    return 1\n",
    'quote"name.py': b"def f() -> int:\n    return 1\n",
    "back\\slash.py": b"def f() -> int:\n    return 1\n",
    "tab\tname.py": b"def f() -> int:\n    return 1\n",
    "new\nline.py": b"def f() -> int:\n    return 1\n",
    "unicode-\u00f6\u4e2d.py": b"def f() -> int:\n    return 1\n",
    "binary.py": b"def f() -> int:\n    return 1\n",
    "mode.py": b"def f() -> int:\n    return 1\n",
    "deleted.py": b"def f() -> int:\n    return 1\n",
    "unchanged.py": b"def f() -> int:\n    return 1\n",
    "no-newline.py": b"def f() -> int:\n    return 1",
    "pluvy:mark.py": b"def f() -> int:\n    return 1\n",
}
_WEIRD_CHANGED = (
    "space name.py",
    'quote"name.py',
    "back\\slash.py",
    "tab\tname.py",
    "new\nline.py",
    "unicode-\u00f6\u4e2d.py",
    "binary.py",
    "no-newline.py",
    "pluvy:mark.py",
)
_DIFF_CONFIGS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("default", ()),
    ("color", (("color.ui", "always"),)),
    ("noprefix", (("diff.noprefix", "true"),)),
    ("mnemonic", (("diff.mnemonicPrefix", "true"),)),
    ("prefixes", (("diff.srcPrefix", "old/"), ("diff.dstPrefix", "new/"))),
    ("quotepath-true", (("core.quotepath", "true"),)),
    ("quotepath-false", (("core.quotepath", "false"),)),
    (
        "combined",
        (
            ("color.ui", "always"),
            ("diff.noprefix", "true"),
            ("diff.mnemonicPrefix", "true"),
            ("core.quotepath", "false"),
        ),
    ),
)


def _run_git(root: Path, *arguments: str) -> None:
    result = subprocess.run(("git", "-C", str(root), *arguments), capture_output=True, check=False)
    assert result.returncode == 0, result.stderr


def _run_git_input(root: Path, text: str, *arguments: str) -> None:
    result = subprocess.run(
        ("git", "-C", str(root), *arguments),
        input=text,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def _git_output(root: Path, *arguments: str) -> bytes:
    result = subprocess.run(("git", "-C", str(root), *arguments), capture_output=True, check=False)
    assert result.returncode == 0, result.stderr
    return result.stdout


def _init_repository(root: Path, files: Mapping[str, bytes]) -> None:
    _run_git(root, "init", "-q")
    _run_git(root, "config", "user.name", "Gate Test")
    _run_git(root, "config", "user.email", "gate@example.invalid")
    (root / ".pluvy").mkdir(exist_ok=True)
    (root / ".pluvy/pluvy.json").write_text('{"version": 2, "include": ["*"]}\n')
    for name, content in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    _run_git(root, "add", "-A")
    _run_git(root, "commit", "-qm", "baseline")


def _changed_repository(root: Path, scale: int, mode: str) -> None:
    baseline = {f"module_{index:03d}.py": b"value = 1\n" for index in range(scale)}
    _init_repository(root, baseline)
    for index in range(scale):
        (root / f"module_{index:03d}.py").write_bytes(b"value = 2\n")
    if mode == "staged":
        _run_git(root, "add", "-A")


def _count_audit(monkeypatch: pytest.MonkeyPatch, root: Path, mode: str) -> tuple[int, int, int]:
    launched: list[tuple[str, ...]] = []
    original = subprocess.Popen

    def recording_popen(
        args: str | tuple[str, ...] | list[str] | bytes,
        *,
        stdin: int | None = None,
        stdout: int | None = None,
        stderr: int | None = None,
    ) -> subprocess.Popen[bytes]:
        if isinstance(args, tuple):
            launched.append(args)
        elif isinstance(args, list):
            launched.append(tuple(args))
        else:
            launched.append((str(args),))
        return original(args, stdin=stdin, stdout=stdout, stderr=stderr)

    arguments = ["--root", str(root), "--format", "json"]
    if mode == "staged":
        arguments.append("--staged")
    elif mode == "base":
        arguments.extend(["--base", "HEAD"])
    else:
        arguments.append("--all")
    output = io.StringIO()
    with monkeypatch.context() as patch:
        patch.setattr("subprocess.Popen", recording_popen)
        with contextlib.redirect_stdout(output):
            status = main(arguments)
    assert all(command[0] == "git" for command in launched)
    report = Report.model_validate_json(output.getvalue())
    return status, len(launched), report.files


def _weird_repository(root: Path, mode: str) -> None:
    _init_repository(root, _WEIRD_BASELINE)
    for name in _WEIRD_CHANGED:
        content = b"def f() -> int:\n    return 2\n"
        if name == "no-newline.py":
            content = b"def f() -> int:\n    return 2"
        (root / name).write_bytes(content)
    (root / "mode.py").chmod(0o755)
    (root / "deleted.py").unlink()
    (root / "new file.py").write_bytes(b"def g() -> int:\n    return 3\n")
    (root / "empty-new.py").write_bytes(b"")
    if mode == "staged":
        _run_git(root, "add", "-A")
    (root / "untracked.py").write_bytes(b"def h() -> int:\n    return 4\n")


def _assert_changed_lines(root: Path, mode: str, config: tuple[tuple[str, str], ...]) -> None:
    for key, value in config:
        _run_git(root, "config", key, value)
    selection = Selection(root, mode, "HEAD" if mode == "base" else None)
    inputs = sources(selection, Policy(), builtin_registry())
    comparison = ("--cached",) if mode == "staged" else ("HEAD",)
    untracked = (
        frozenset()
        if mode == "staged"
        else frozenset({"new file.py", "empty-new.py", "untracked.py"})
    )
    by_path = {source.path: source for source in inputs}
    for source in inputs:
        if source.path in untracked:
            assert source.changed_lines is None
            continue
        diff = _git_output(
            root,
            "diff",
            *comparison,
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--diff-filter=ACMT",
            "--text",
            "--no-color",
            "--unified=0",
            "--",
            f":(literal){source.path}",
        )
        assert source.changed_lines == _changed_lines(diff)
    assert by_path["mode.py"].changed_lines == frozenset()
    assert by_path["binary.py"].changed_lines == frozenset({2})
    assert by_path["new file.py"].changed_lines is None
    if mode == "base":
        assert by_path["untracked.py"].changed_lines is None


@pytest.mark.parametrize(("mode", "first", "second"), [("staged", 50, 100), ("base", 50, 200)])
def test_git_launches_stay_constant_across_file_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, first: int, second: int
) -> None:
    results: list[tuple[int, int, int]] = []
    for scale in (first, second):
        root = tmp_path / f"{mode}_{scale}"
        root.mkdir()
        _changed_repository(root, scale, mode)
        results.append(_count_audit(monkeypatch, root, mode))
    first_result, second_result = results
    assert first_result[0] == second_result[0] == 0
    assert first_result[2] == first
    assert second_result[2] == second
    assert first_result[1] == second_result[1] <= 20
    assert first_result[1] > 0


def test_all_mode_launches_no_git_processes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "all_repo"
    root.mkdir()
    _init_repository(root, {"app.py": b"value = 1\n"})
    status, launches, files = _count_audit(monkeypatch, root, "all")
    assert status == 0
    assert launches == 0
    assert files == 1


@pytest.mark.parametrize("mode", ["staged", "base"])
@pytest.mark.parametrize(
    "config",
    [config for _, config in _DIFF_CONFIGS],
    ids=[name for name, _ in _DIFF_CONFIGS],
)
def test_batch_changed_lines_match_per_file_diff(
    tmp_path: Path, mode: str, config: tuple[tuple[str, str], ...]
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _weird_repository(root, mode)
    _assert_changed_lines(root, mode, config)


def test_batch_segments_reconstruct_per_file_diff_bytes(tmp_path: Path) -> None:
    from pluvy.snapshots import _DIFF_PREFIX, _diff_arguments, _diff_changes, _diff_path

    root = tmp_path / "repo"
    root.mkdir()
    _weird_repository(root, "staged")
    inputs = sources(Selection(root, "staged"), Policy(), builtin_registry())
    candidates = tuple(source.path for source in inputs)
    output = snapshot_git(root, _diff_arguments(("--cached",), candidates))
    changes = _diff_changes(output, candidates)
    body = output[len(_DIFF_PREFIX) :]
    assert body.endswith(b"\n")
    reconstructed: dict[str, bytes] = {}
    for segment in body[:-1].split(b"\ndiff --git "):
        path = _diff_path(segment)
        assert path in candidates
        reconstructed[path] = _DIFF_PREFIX + segment + b"\n"
    for path in candidates:
        per_file = snapshot_git(root, _diff_arguments(("--cached",), (path,)))
        assert reconstructed[path] == per_file
        assert changes[path] == _changed_lines(per_file)
    header = snapshot_git(root, _diff_arguments(("--cached",), ("new\nline.py",))).split(b"\n", 1)[
        0
    ]
    assert header == b'diff --git "a/new\\nline.py" "b/new\\nline.py"'
    assert _diff_path(header.removeprefix(_DIFF_PREFIX) + b"\n") == "new\nline.py"


@pytest.mark.parametrize(
    ("output", "candidates"),
    [
        (b"not a diff\n", ("a.py",)),
        (b"diff --git a/outside.py b/outside.py\n", ("inside.py",)),
        (b"diff --git a/a.py b/b.py\n", ("a.py",)),
        (b'diff --git "a/a.py" "b/b.py"\n', ("a.py",)),
        (b'diff --git "a/a.py" "b/a.py" extra\n', ("a.py",)),
    ],
)
def test_malformed_batch_diff_outputs_fail_closed(
    output: bytes, candidates: tuple[str, ...]
) -> None:
    from pluvy.snapshots import _diff_changes

    with pytest.raises(GateError):
        changes = _diff_changes(output, candidates)
        pytest.fail(f"accepted malformed diff changes: {changes!r}")


def test_c_quoted_diff_paths_round_trip() -> None:
    from pluvy.snapshots import _diff_path

    cases = (
        (rb'"a/q\"x\\y.py" "b/q\"x\\y.py"', 'q"x\\y.py'),
        (rb'"a/\303\266.py" "b/\303\266.py"', "\u00f6.py"),
        (b'"a/x\xc3\xb6.py" "b/x\xc3\xb6.py"', "x\u00f6.py"),
        (rb'"a/\a\b\f\n\r\v.py" "b/\a\b\f\n\r\v.py"', "\a\b\f\n\r\v.py"),
        (rb'"a/tab\tname.py" "b/tab\tname.py"', "tab\tname.py"),
    )
    for line, expected in cases:
        assert _diff_path(line) == expected


def test_staged_content_matches_git_show_for_regular_files(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _init_repository(root, {"app.py": b"value = 1\n", "script.py": b"print(1)\n"})
    (root / "app.py").write_bytes(b"value = 2\n")
    (root / "script.py").write_bytes(b"print(2)\n")
    (root / "script.py").chmod(0o755)
    (root / "empty-new.py").write_bytes(b"")
    _run_git(root, "add", "-A")
    for path in ("app.py", "script.py", "empty-new.py"):
        assert read_index(root, path) == _git_output(root, "show", f":{path}")
    staged = sources(Selection(root, "staged"), Policy(), builtin_registry())
    assert {source.path: source.content for source in staged} == {
        "app.py": b"value = 2\n",
        "script.py": b"print(2)\n",
        "empty-new.py": b"",
    }
    for source in staged:
        assert source.content == _git_output(root, "show", f":{source.path}")


def test_read_index_rejects_staged_symlink(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _init_repository(root, {"app.py": b"value = 1\n"})
    (root / "link.py").symlink_to("app.py")
    _run_git(root, "add", "link.py")
    with pytest.raises(GateError) as caught:
        content = read_index(root, "link.py")
        pytest.fail(f"accepted symlink content: {content!r}")
    assert str(caught.value) == "Expected one regular staged file: link.py"


@pytest.mark.parametrize("kind", ["symlink", "gitlink"])
def test_staged_non_regular_files_exit_with_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _init_repository(root, {"app.py": b"value = 1\n"})
    if kind == "symlink":
        (root / "link.py").symlink_to("app.py")
        _run_git(root, "add", "link.py")
        path = "link.py"
    else:
        head = _git_output(root, "rev-parse", "HEAD").decode().strip()
        _run_git_input(root, f"160000 {head} 0\tsub.py\n", "update-index", "--index-info")
        path = "sub.py"
    assert main(["--root", str(root), "--staged"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"Architecture gate error: Expected one regular staged file: {path}\n"


@pytest.mark.parametrize("stages", [(1, 2, 3), (2, 3)], ids=["unmerged", "duplicate"])
def test_staged_conflicted_or_duplicate_index_entries_exit_with_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], stages: tuple[int, ...]
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _init_repository(root, {"app.py": b"value = 1\n"})
    blob = _git_output(root, "rev-parse", "HEAD:app.py").decode().strip()
    entries = "".join(f"100644 {blob} {stage}\tdup.py\n" for stage in stages)
    _run_git_input(root, entries, "update-index", "--index-info")
    assert main(["--root", str(root), "--staged"]) == 2
    captured = capsys.readouterr()
    assert captured.err.strip().endswith(
        "Resolve unmerged index entries before checking staged files"
    )


@pytest.mark.parametrize("mode", ["staged", "base"])
def test_baseline_and_deleted_contents_match_git_show(tmp_path: Path, mode: str) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _init_repository(
        root,
        {
            "keep.py": b"value = 1\n",
            "gone.py": b"value = 2\n",
            "notes.txt": b"notes\n",
        },
    )
    (root / "keep.py").write_bytes(b"value = 3\n")
    (root / "gone.py").unlink()
    if mode == "staged":
        _run_git(root, "add", "-A")
    selection = Selection(root, mode, "HEAD" if mode == "base" else None)
    analyzers = builtin_registry()
    baselines = baseline_sources(
        selection, ("keep.py", "gone.py", "notes.txt", "new.py"), analyzers
    )
    assert [(source.path, source.content) for source in baselines] == [
        ("keep.py", _git_output(root, "show", "HEAD:keep.py")),
        ("gone.py", _git_output(root, "show", "HEAD:gone.py")),
    ]
    deleted = deleted_sources(selection, Policy(), analyzers)
    assert [(source.path, source.content) for source in deleted] == [
        ("gone.py", _git_output(root, "show", "HEAD:gone.py"))
    ]


def test_diff_arguments_exclude_deleted_paths_from_batch_changes() -> None:
    from pluvy.snapshots import _diff_arguments

    arguments = _diff_arguments(("--cached",), ("lib.py",))
    assert arguments[:2] == ("diff", "--cached")
    assert "--diff-filter=ACMT" in arguments
    assert arguments[-2:] == ("--", ":(literal)lib.py")


@pytest.mark.parametrize("mode", ["staged", "base"])
def test_directory_replaced_by_same_name_file_is_audited(
    tmp_path: Path, mode: str, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _init_repository(root, {"lib.py/app.py": b"value = 1\n"})
    (root / "lib.py/app.py").unlink()
    (root / "lib.py").rmdir()
    (root / "lib.py").write_text("def make() -> int:\n    return 1\n\nmake()\n")
    _run_git(root, "add", "-A")
    if mode == "staged":
        arguments = ["--root", str(root), "--staged", "--format", "json"]
    else:
        arguments = ["--root", str(root), "--base", "HEAD", "--format", "json"]
    assert main(arguments) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.files == 1
    assert [
        (finding.path, finding.line, finding.rule, finding.severity) for finding in report.findings
    ] == [("lib.py", 4, "unused.return", "warning")]
    selection = Selection(root, mode, "HEAD" if mode == "base" else None)
    analyzers = builtin_registry()
    inputs = sources(selection, Policy(), analyzers)
    assert [source.path for source in inputs] == ["lib.py"]
    assert inputs[0].changed_lines is None
    deleted = deleted_sources(selection, Policy(), analyzers)
    assert [(source.path, source.content) for source in deleted] == [
        ("lib.py/app.py", b"value = 1\n")
    ]


def test_deleted_sources_filter_selection_and_changed_paths_ignore_exact_rename(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _init_repository(root, {"old.py": b"value = 1\n", "gone.py": b"value = 2\n"})
    _run_git(root, "mv", "old.py", "new.py")
    (root / "gone.py").unlink()
    (root / "untracked.py").write_bytes(b"value = 3\n")
    selection = Selection(root, "base", "HEAD")
    analyzers = builtin_registry()
    excluded = Policy.model_validate_json('{"exclude": ["gone.py"]}')
    assert deleted_sources(selection, excluded, analyzers) == ()
    deleted = deleted_sources(selection, Policy(), analyzers)
    assert [source.path for source in deleted] == ["gone.py"]
    assert changed_paths(selection) == ("gone.py", "untracked.py")


def test_deleted_deletion_anchor_expands_changed_lines(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    baseline = b"value = 1\n# pluvy: ignore-next-line type.annotation\nvalue = 2\nvalue = 3\n"
    _init_repository(root, {"anchor.py": baseline})
    (root / "anchor.py").write_bytes(b"value = 1\nvalue = 2\nvalue = 3\n")
    result = sources(Selection(root, "base", "HEAD"), Policy(), builtin_registry())
    assert [source.changed_lines for source in result] == [frozenset({1, 2})]


def _long_name_repository(root: Path, count: int) -> tuple[str, ...]:
    names = tuple(f"module_{index:02d}_" + "a" * 200 + ".py" for index in range(count))
    _init_repository(root, {name: b"value = 1\n" for name in names})
    for name in names:
        (root / name).write_bytes(b"value = 2\n")
    _run_git(root, "add", "-A")
    return names


def test_long_path_batches_split_and_cover_each_path_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    names = _long_name_repository(root, 60)
    assert sum(len(f":(literal){name}".encode()) for name in names) > 12 * 1024
    diffs: list[tuple[str, ...]] = []

    def recording_git(repository: Path, arguments: tuple[str, ...]) -> bytes:
        output = snapshot_git(repository, arguments)
        if "--unified=0" in arguments:
            diffs.append(arguments)
        return output

    monkeypatch.setattr("pluvy.snapshots.git", recording_git)
    results = sources(Selection(root, "staged"), Policy(), builtin_registry())
    assert 2 <= len(diffs) < len(names)
    seen: list[str] = []
    for arguments in diffs:
        separator = arguments.index("--")
        path_arguments = arguments[separator + 1 :]
        assert sum(len(argument.encode()) for argument in path_arguments) <= 12 * 1024
        seen.extend(argument.removeprefix(":(literal)") for argument in path_arguments)
    assert sorted(seen) == sorted(names)
    assert len(results) == len(names)
    assert all(source.changed_lines == frozenset({1}) for source in results)


def test_staged_config_equivalent_relative_path_keeps_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _init_repository(root, {"app.py": b"value = 1\n"})
    (root / "app.py").write_bytes(b"value: object = 1\n")
    _run_git(root, "add", "app.py")
    base_arguments = ["--root", str(root), "--staged", "--format", "json"]
    assert main(base_arguments) == 1
    canonical = Report.model_validate_json(capsys.readouterr().out)
    assert main([*base_arguments, "--config", "./.pluvy/pluvy.json"]) == 1
    equivalent = Report.model_validate_json(capsys.readouterr().out)
    assert equivalent == canonical


@pytest.mark.parametrize("mode", ["staged", "base"])
def test_non_utf8_git_path_fails_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], mode: str
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _init_repository(root, {"app.py": b"value = 1\n"})
    bad_path = root / os.fsdecode(b"bad-\xff.py")
    bad_path.write_bytes(b"value = 1\n")
    if mode == "staged":
        _run_git(root, "add", "-A")
        arguments = ["--root", str(root), "--staged"]
    else:
        arguments = ["--root", str(root), "--base", "HEAD"]
    assert main(arguments) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("Architecture gate error: ")
    assert "'utf-8' codec can't decode" in captured.err


def test_non_utf8_disk_path_fails_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _init_repository(root, {"app.py": b"value = 1\n"})
    bad_path = root / os.fsdecode(b"bad-\xff.py")
    bad_path.write_bytes(b"value = 1\n")
    assert main(["--root", str(root), "--all"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("Architecture gate error: Source path is not valid UTF-8: ")


def test_project_policy_assigns_git_blobs_owner_and_import_boundary() -> None:
    policy = Policy.model_validate_json(
        (Path(__file__).resolve().parents[1] / ".pluvy/pluvy.json").read_text()
    )
    owners = [
        owner
        for owner in policy.checkers.architecture_owner.owners
        if "src/pluvy/git_blobs.py" in owner.paths
    ]
    assert [owner.name for owner in owners] == ["CLI and snapshots"]
    assert owners[0].paths == (
        "src/pluvy/cli.py",
        "src/pluvy/snapshots.py",
        "src/pluvy/git_blobs.py",
    )
    boundary = next(
        boundary
        for boundary in policy.checkers.architecture_import.boundaries
        if boundary.name == "analysis does not depend on CLI or snapshot infrastructure"
    )
    assert boundary.forbidden_imports[-2:] == ("pluvy.git_blobs", "pluvy.git_blobs.*")
    assert boundary.forbidden_imports[:-2] == (
        "pluvy.cli",
        "pluvy.snapshots",
        "pluvy.cli.*",
        "pluvy.snapshots.*",
    )


_POLICY_TARGET = b'{"version": 2, "include": ["app.py"]}\n'
_POLICY_WEAKENED = b'{"version": 2, "include": []}\n'


def _policy_repository(root: Path, policy_name: str) -> None:
    target = root / policy_name
    files: dict[str, bytes] = {
        target.name: _POLICY_TARGET,
        "app.py": b"value = 1\n",
        "other.py": b"value = 1\n",
    }
    _init_repository(root, files)


@pytest.mark.parametrize("policy_name", [":policy.json", ":(literal)policy.json"])
@pytest.mark.parametrize("output", ["text", "json"])
def test_staged_policy_change_with_magic_pathspec_name_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], policy_name: str, output: str
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _policy_repository(root, policy_name)
    (root / policy_name).write_bytes(_POLICY_WEAKENED)
    (root / "app.py").write_text("value: object = 1\n")
    _run_git(root, "--literal-pathspecs", "add", policy_name)
    _run_git(root, "add", "app.py")
    arguments = ["--root", str(root), "--staged", "--config", policy_name, "--format", output]
    assert main(arguments) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "Architecture gate error: Policy changed in index; "
        "review it and run --all before adoption\n"
    )


@pytest.mark.parametrize("policy_name", [":policy.json", ":(literal)policy.json"])
def test_unchanged_magic_policy_path_keeps_policy_effective(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], policy_name: str
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _policy_repository(root, policy_name)
    (root / "app.py").write_text("value: object = 1\n")
    (root / "other.py").write_text("value: object = 1\n")
    _run_git(root, "add", "app.py", "other.py")
    arguments = ["--root", str(root), "--staged", "--config", policy_name, "--format", "json"]
    assert main(arguments) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.files == 1
    assert [(finding.path, finding.rule) for finding in report.findings] == [
        ("app.py", "type.annotation")
    ]


@pytest.mark.parametrize("policy_name", ["pol*icy.json", "[p]olicy.json"])
def test_other_pathspec_policy_names_guard_staged_changes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], policy_name: str
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _policy_repository(root, policy_name)
    (root / "app.py").write_text("value: object = 1\n")
    _run_git(root, "add", "app.py")
    arguments = ["--root", str(root), "--staged", "--config", policy_name, "--format", "json"]
    assert main(arguments) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.files == 1
    assert [(finding.path, finding.rule) for finding in report.findings] == [
        ("app.py", "type.annotation")
    ]
    (root / policy_name).write_bytes(_POLICY_WEAKENED)
    _run_git(root, "--literal-pathspecs", "add", policy_name)
    assert main(arguments) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "Architecture gate error: Policy changed in index; "
        "review it and run --all before adoption\n"
    )


@pytest.mark.parametrize(
    "case",
    [
        ("GIT_GLOB_PATHSPECS", 1, (("app.py", "type.annotation"),)),
        ("GIT_ICASE_PATHSPECS", 1, (("app.py", "type.annotation"),)),
        ("GIT_LITERAL_PATHSPECS", 0, ()),
    ],
    ids=["glob", "icase", "literal"],
)
def test_staged_audit_with_env_pathspec_settings_scopes_findings(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[str, int, tuple[tuple[str, str], ...]],
) -> None:
    """GLOB/ICASE preserve the finding; LITERAL records no changed-line findings."""
    variable, expected_status, expected_findings = case
    root = tmp_path / "repo"
    root.mkdir()
    _init_repository(root, {"app.py": b"value = 1\n"})
    (root / "app.py").write_text("value: object = 1\n")
    _run_git(root, "add", "app.py")
    monkeypatch.setenv(variable, "1")
    status = main(["--root", str(root), "--staged", "--format", "json"])
    captured = capsys.readouterr()
    assert captured.err == ""
    assert status == expected_status
    report = Report.model_validate_json(captured.out)
    assert report.files == 1
    assert [(finding.path, finding.rule) for finding in report.findings] == list(expected_findings)


@pytest.mark.parametrize(
    "variable", ["GIT_GLOB_PATHSPECS", "GIT_ICASE_PATHSPECS", "GIT_LITERAL_PATHSPECS"]
)
def test_staged_policy_change_with_env_pathspec_settings_is_rejected(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _init_repository(root, {"app.py": b"value = 1\n"})
    (root / ".pluvy/pluvy.json").write_text('{"version": 2, "include": []}\n')
    _run_git(root, "add", ".pluvy/pluvy.json")
    monkeypatch.setenv(variable, "1")
    assert main(["--root", str(root), "--staged"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "Architecture gate error: Policy changed in index; "
        "review it and run --all before adoption\n"
    )
