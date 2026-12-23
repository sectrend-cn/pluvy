"""Verify Git index and tree parsing plus the lazy blob reader lifecycle."""

import io
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from pluvy.cli import main
from pluvy.diagnostics import GateError, Report
from pluvy.git_blobs import (
    GitBlob,
    GitBlobReader,
    GitIndexEntry,
    _ObjectPipe,
    index_entries,
    staged_blob,
    tree_entries,
)


def _run_git(root: Path, *arguments: str) -> None:
    result = subprocess.run(("git", "-C", str(root), *arguments), capture_output=True, check=False)
    assert result.returncode == 0, result.stderr


def _git_output(root: Path, *arguments: str) -> bytes:
    result = subprocess.run(("git", "-C", str(root), *arguments), capture_output=True, check=False)
    assert result.returncode == 0, result.stderr
    return result.stdout


def _blob_repository(root: Path) -> GitBlob:
    _run_git(root, "init", "-q")
    _run_git(root, "config", "user.name", "Gate Test")
    _run_git(root, "config", "user.email", "gate@example.invalid")
    (root / "sample.py").write_bytes(b"value = 1\n")
    _run_git(root, "add", "-A")
    _run_git(root, "commit", "-qm", "baseline")
    entries = tree_entries(_git_output(root, "ls-tree", "-r", "-z", "HEAD"))
    blob = entries["sample.py"]
    assert blob.path == "sample.py"
    return blob


def _assert_recycled(pipe: _ObjectPipe) -> None:
    assert pipe.process.returncode is not None
    assert pipe.requests.closed
    assert pipe.responses.closed
    assert pipe.diagnostics.closed


def _forbidden_popen(*args: str | tuple[str, ...], **kwargs: int | None) -> None:
    raise AssertionError(f"unexpected process launch: {args!r} {kwargs!r}")


def test_index_entries_groups_stages_and_preserves_fields() -> None:
    output = b"100755 bbb 2\tdir/run.py\x00100644 aaa 0\tdir/app.py\x00100644 ccc 1\tdir/run.py\x00"
    entries = index_entries(output)
    assert list(entries) == ["dir/run.py", "dir/app.py"]
    staged = entries["dir/run.py"]
    assert [entry.stage for entry in staged] == [1, 2]
    assert staged[0] == GitIndexEntry("100644", "ccc", 1, "dir/run.py")
    assert staged[1] == GitIndexEntry("100755", "bbb", 2, "dir/run.py")
    assert entries["dir/app.py"] == (GitIndexEntry("100644", "aaa", 0, "dir/app.py"),)
    assert index_entries(b"") == {}


@pytest.mark.parametrize(
    ("output", "message"),
    [
        (b"100644 aaa 0\tpath.py", "Git returned a malformed filename list"),
        (b"100644 aaa 0 path.py\0", "Git returned a malformed index entry"),
        (b"100644 aaa\0", "Git returned a malformed index entry"),
        (b"100644 aaa x\tpath.py\0", "Git returned a malformed index entry"),
        (b"100644 aaa \xff\tpath.py\0", "Git returned a malformed index entry"),
    ],
)
def test_index_entries_rejects_malformed_output(output: bytes, message: str) -> None:
    with pytest.raises(GateError, match=message):
        entries = index_entries(output)
        pytest.fail(f"accepted malformed index: {entries!r}")


def test_index_and_tree_paths_require_strict_utf8() -> None:
    with pytest.raises(UnicodeDecodeError):
        entries = index_entries(b"100644 aaa 0\tbad-\xff.py\0")
        pytest.fail(f"decoded index path: {entries!r}")
    with pytest.raises(UnicodeDecodeError):
        tree = tree_entries(b"100644 blob aaa\tbad-\xff.py\0")
        pytest.fail(f"decoded tree path: {tree!r}")


def test_tree_entries_parses_blobs_and_retains_other_types() -> None:
    output = b"100644 blob aaa\tsrc/app.py\x00160000 commit bbb\tvendor/lib\x00"
    entries = tree_entries(output)
    assert entries == {
        "src/app.py": GitBlob("aaa", "src/app.py"),
        "vendor/lib": GitBlob("bbb", "vendor/lib"),
    }
    assert tree_entries(b"") == {}


@pytest.mark.parametrize(
    ("output", "message"),
    [
        (b"100644 blob aaa\tsrc/app.py", "Git returned a malformed filename list"),
        (b"100644 blob\tsrc/app.py\0", "Git returned a malformed tree entry"),
        (b"100644\tsrc/app.py\0", "Git returned a malformed tree entry"),
        (b"100644 blob \xff\tsrc/app.py\0", "Git returned a malformed tree entry"),
    ],
)
def test_tree_entries_rejects_malformed_output(output: bytes, message: str) -> None:
    with pytest.raises(GateError, match=message):
        entries = tree_entries(output)
        pytest.fail(f"accepted malformed tree: {entries!r}")


@pytest.mark.parametrize(("mode", "path"), [("100644", "file.py"), ("100755", "run.py")])
def test_staged_blob_accepts_regular_modes(mode: str, path: str) -> None:
    entries = index_entries(f"{mode} aaa 0\t{path}\0".encode())
    entry = staged_blob(entries, path)
    assert entry == GitIndexEntry(mode, "aaa", 0, path)
    assert entry.blob == GitBlob("aaa", path)


def test_staged_blob_rejects_duplicate_stages_for_same_path() -> None:
    output = b"100644 aaa 1\tdup.py\x00100644 bbb 2\tdup.py\x00"
    entries = index_entries(output)
    stages = entries["dup.py"]
    assert len(stages) == 2
    assert [entry.stage for entry in stages] == [1, 2]
    with pytest.raises(GateError) as caught:
        entry = staged_blob(entries, "dup.py")
        pytest.fail(f"accepted duplicate staged entry: {entry!r}")
    assert str(caught.value) == "Expected one regular staged file: dup.py"


@pytest.mark.parametrize(
    ("output", "path"),
    [
        (b"120000 aaa 0\tlink.py\0", "link.py"),
        (b"160000 aaa 0\tsub.py\0", "sub.py"),
        (b"100644 aaa 0\tfile.py\0", "missing.py"),
        (b"", "missing.py"),
    ],
)
def test_staged_blob_rejects_non_regular_or_ambiguous_entries(output: bytes, path: str) -> None:
    with pytest.raises(GateError) as caught:
        entry = staged_blob(index_entries(output), path)
        pytest.fail(f"accepted staged entry: {entry!r}")
    assert str(caught.value) == f"Expected one regular staged file: {path}"


def test_reader_starts_no_process_without_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("subprocess.Popen", _forbidden_popen)
    with GitBlobReader(tmp_path) as reader:
        assert reader._pipe is None
    assert reader._pipe is None


def test_reader_reads_blob_and_recycles_on_exit(tmp_path: Path) -> None:
    blob = _blob_repository(tmp_path)
    expected = _git_output(tmp_path, "show", "HEAD:sample.py")
    with GitBlobReader(tmp_path) as reader:
        content = reader.read(blob)
        pipe = reader._pipe
        assert pipe is not None
    assert content == expected
    assert reader._pipe is None
    assert pipe.process.returncode == 0
    _assert_recycled(pipe)


def test_reader_rejects_missing_and_non_blob_objects(tmp_path: Path) -> None:
    blob = _blob_repository(tmp_path)
    assert blob.path == "sample.py"
    tree_id = _git_output(tmp_path, "rev-parse", "HEAD^{tree}").decode().strip()
    commit_id = _git_output(tmp_path, "rev-parse", "HEAD").decode().strip()
    cases = (
        (GitBlob("0" * 40, "ghost.py"), "Git object is missing: ghost.py"),
        (GitBlob(tree_id, "tree.py"), "Git object is not a blob: tree.py"),
        (GitBlob(commit_id, "commit.py"), "Git object is not a blob: commit.py"),
    )
    for target, message in cases:
        reader = GitBlobReader(tmp_path)
        with pytest.raises(GateError) as caught:
            with reader:
                content = reader.read(target)
                pytest.fail(f"accepted object content: {content!r}")
        assert str(caught.value) == message
        assert reader._pipe is None


def test_reader_recycles_process_after_read_error(tmp_path: Path) -> None:
    blob = _blob_repository(tmp_path)
    pipe: _ObjectPipe | None = None
    with pytest.raises(GateError):
        with GitBlobReader(tmp_path) as reader:
            assert reader.read(blob) == b"value = 1\n"
            pipe = reader._pipe
            content = reader.read(GitBlob("0" * 40, "ghost.py"))
            pytest.fail(f"accepted missing object content: {content!r}")
    assert pipe is not None
    _assert_recycled(pipe)


def test_reader_preserves_body_exception_and_second_exit_is_noop(tmp_path: Path) -> None:
    blob = _blob_repository(tmp_path)
    reader = GitBlobReader(tmp_path)
    pipe: _ObjectPipe | None = None
    with pytest.raises(RuntimeError, match="boom"):
        with reader:
            assert reader.read(blob) == b"value = 1\n"
            pipe = reader._pipe
            raise RuntimeError("boom")
    assert reader._pipe is None
    assert pipe is not None
    _assert_recycled(pipe)
    returncode = pipe.process.returncode
    assert returncode is not None
    reader.__exit__(None, None, None)
    assert reader._pipe is None
    assert pipe.process.returncode == returncode
    _assert_recycled(pipe)


def test_reader_nonzero_exit_raises_gate_error(tmp_path: Path) -> None:
    blob = _blob_repository(tmp_path)
    reader = GitBlobReader(tmp_path)
    pipe: _ObjectPipe | None = None
    with pytest.raises(GateError):
        with reader:
            assert reader.read(blob) == b"value = 1\n"
            pipe = reader._pipe
            assert pipe is not None
            pipe.process.kill()
            assert pipe.process.wait() != 0
    assert reader._pipe is None
    assert pipe is not None
    _assert_recycled(pipe)


def test_reader_nonzero_exit_reports_cat_file_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    executable = bin_dir / "git"
    executable.write_text(
        '#!/bin/sh\nread line\nprintf "%s blob 1\\nx\\n" "$line"\n'
        'printf "cat-file failed\\n" >&2\nexit 3\n'
    )
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    with pytest.raises(GateError) as caught:
        with GitBlobReader(tmp_path) as reader:
            assert reader.read(GitBlob("a" * 40, "file.py")) == b"x"
    assert str(caught.value) == "cat-file failed"


def test_reader_broken_pipe_fails_closed(tmp_path: Path) -> None:
    blob = _blob_repository(tmp_path)
    reader = GitBlobReader(tmp_path)
    pipe: _ObjectPipe | None = None
    with pytest.raises(GateError, match="pipe closed"):
        with reader:
            assert reader.read(blob) == b"value = 1\n"
            pipe = reader._pipe
            assert pipe is not None
            pipe.process.kill()
            assert pipe.process.wait() != 0
            content = reader.read(blob)
            pytest.fail(f"accepted broken pipe content: {content!r}")
    assert reader._pipe is None
    assert pipe is not None
    _assert_recycled(pipe)


@pytest.mark.parametrize(
    ("tail", "payload", "include_oid", "match"),
    [
        (b"", b"", False, "not a blob"),
        (b" blob 5x\n", b"", True, "malformed"),
        (b" blob 5", b"", True, "malformed"),
        (b" blob \n", b"", True, "malformed"),
        (b" blob 5\n", b"abc", True, "truncated"),
        (b" blob 5\n", b"abcdeX", True, "truncated"),
    ],
)
def test_reader_rejects_malformed_or_truncated_responses(
    tmp_path: Path, tail: bytes, payload: bytes, include_oid: bool, match: str
) -> None:
    blob = _blob_repository(tmp_path)
    response = (blob.object_id.encode("ascii") if include_oid else b"") + tail + payload
    reader = GitBlobReader(tmp_path)
    pipe: _ObjectPipe | None = None
    with pytest.raises(GateError, match=match):
        with reader:
            assert reader.read(blob) == b"value = 1\n"
            pipe = reader._pipe
            assert pipe is not None
            reader._pipe = _ObjectPipe(
                pipe.process, pipe.requests, io.BytesIO(response), pipe.diagnostics
            )
            content = reader.read(blob)
            pytest.fail(f"accepted malformed response content: {content!r}")
    assert reader._pipe is None
    assert pipe is not None
    _assert_recycled(pipe)


def _staged_reader_repository(root: Path) -> None:
    _run_git(root, "init", "-q")
    _run_git(root, "config", "user.name", "Gate Test")
    _run_git(root, "config", "user.email", "gate@example.invalid")
    (root / ".pluvy").mkdir()
    (root / ".pluvy/pluvy.json").write_text("{}\n")
    (root / "sample.py").write_bytes(b"value = 1\n")
    _run_git(root, "add", "-A")
    _run_git(root, "commit", "-qm", "baseline")
    (root / "sample.py").write_bytes(b"value = 2\n")
    _run_git(root, "add", "sample.py")


def _fake_git_directory(tmp_path: Path) -> Path:
    real_git = shutil.which("git")
    assert real_git is not None
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir()
    executable = bin_dir / "git"
    executable.write_text(
        "#!/bin/sh\n"
        'if [ "$3" = "cat-file" ] && [ "$4" = "--batch" ]; then\n'
        "  exec timeout 15 /bin/sh -c "
        '\'head -c 96000 /dev/zero >&2; exec "$0" "$@"\' '
        f'{real_git} "$@"\n'
        "fi\n"
        f'exec {real_git} "$@"\n'
    )
    executable.chmod(0o755)
    return bin_dir


def test_reader_handles_large_cat_file_stderr_without_blocking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    blob = _blob_repository(root)
    expected = _git_output(root, "show", "HEAD:sample.py")
    bin_dir = _fake_git_directory(tmp_path)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    pipe: _ObjectPipe | None = None
    with GitBlobReader(root) as reader:
        content = reader.read(blob)
        pipe = reader._pipe
        assert pipe is not None
    assert content == expected
    assert pipe.process.returncode == 0
    _assert_recycled(pipe)


def test_cli_staged_report_matches_with_large_cat_file_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _staged_reader_repository(root)
    arguments = ["--root", str(root), "--staged", "--format", "json"]
    assert main(arguments) == 0
    expected = Report.model_validate_json(capsys.readouterr().out)
    bin_dir = _fake_git_directory(tmp_path)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    assert main(arguments) == 0
    observed = Report.model_validate_json(capsys.readouterr().out)
    assert observed == expected


def test_reader_closes_diagnostics_when_process_start_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    streams: list[io.BytesIO] = []

    def failing_temporary_file() -> io.BytesIO:
        stream = io.BytesIO()
        streams.append(stream)
        return stream

    def failing_popen(
        args: str | tuple[str, ...] | list[str] | bytes, **kwargs: int | None
    ) -> None:
        raise FileNotFoundError(f"git missing: {args!r} {kwargs!r}")

    monkeypatch.setattr("pluvy.git_blobs.tempfile.TemporaryFile", failing_temporary_file)
    monkeypatch.setattr("pluvy.git_blobs.subprocess.Popen", failing_popen)
    reader = GitBlobReader(tmp_path)
    with pytest.raises(FileNotFoundError, match="git missing"):
        content = reader.read(GitBlob("a" * 40, "file.py"))
        pytest.fail(f"started reader content: {content!r}")
    assert len(streams) == 1
    assert streams[0].closed
    assert reader._pipe is None
