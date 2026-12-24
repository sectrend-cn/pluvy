"""Read working files or exact index blobs without changing Git or source files."""

import os
import re
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path

from pluvy.diagnostics import GateError
from pluvy.engine import registry
from pluvy.git_blobs import GitBlob, GitBlobReader, index_entries, staged_blob, tree_entries
from pluvy.plugins.registry import AnalyzerRegistry
from pluvy.policy.models import Policy
from pluvy.policy.paths import matches, prunable
from pluvy.source import Source

_ENVIRONMENT = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
    }
)
_MAX_PATH_BYTES = 12 * 1024
_DIFF_PREFIX = b"diff --git "
_MALFORMED_DIFF = "Git returned a malformed diff"
_ESCAPES = dict(zip(b'abtnvfr"\\', (7, 8, 9, 10, 11, 12, 13, 34, 92), strict=True))


@dataclass(frozen=True)
class Selection:
    """Choose one exact source view, keeping base validation outside shell parsing."""

    root: Path
    mode: str
    base: str | None = None


def git(root: Path, arguments: tuple[str, ...]) -> bytes:
    """Run read-only Git commands and preserve filenames as NUL-delimited bytes."""
    result = subprocess.run(
        ("git", "-C", str(root), *arguments),
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise GateError(result.stderr.decode("utf-8", errors="replace").strip())
    return result.stdout


def _paths(output: bytes) -> tuple[str, ...]:
    if output and not output.endswith(b"\0"):
        raise GateError("Git returned a malformed filename list")
    return tuple(path.decode("utf-8") for path in output.split(b"\0") if path)


def _untracked_paths(root: Path) -> frozenset[str]:
    """List untracked non-ignored working-tree paths."""
    return frozenset(_paths(git(root, ("ls-files", "--others", "--exclude-standard", "-z"))))


def selected(path: str, policy: Policy, analyzers: AnalyzerRegistry) -> bool:
    """Infrastructure directories are never authored input; all other scope is explicit."""
    return (
        analyzers.language_for(path) is not None
        and not _ENVIRONMENT.intersection(Path(path).parts)
        and matches(path, policy.include)
        and not matches(path, policy.exclude)
    )


def _retained_children(root: Path, directory: str, names: list[str], policy: Policy) -> list[str]:
    """Drop infrastructure and policy-pruned directories before any symlink check."""
    return [
        name
        for name in names
        if name not in _ENVIRONMENT
        and not prunable(
            (Path(directory) / name).relative_to(root).as_posix(),
            policy.include,
            policy.exclude,
        )
    ]


def _disk_paths(root: Path, policy: Policy, analyzers: AnalyzerRegistry) -> tuple[str, ...]:
    result: list[str] = []
    for directory, children, filenames in os.walk(root, onerror=_walk_error):
        children[:] = _retained_children(root, directory, children, policy)
        for name in children:
            if (Path(directory) / name).is_symlink():
                raise GateError(f"Refusing to traverse symlink directory: {directory}/{name}")
        for filename in filenames:
            path = (Path(directory) / filename).relative_to(root).as_posix()
            if selected(path, policy, analyzers):
                result.append(_utf8_source_path(path))
    return tuple(sorted(result))


def _utf8_source_path(path: str) -> str:
    """Return a selected disk path only when it can be reported as UTF-8."""
    try:
        path.encode("utf-8")
    except UnicodeEncodeError as error:
        raise GateError(f"Source path is not valid UTF-8: {path!r}") from error
    return path


def _walk_error(error: OSError) -> None:
    raise GateError(f"Cannot enumerate source files: {error}") from error


def _git_paths(selection: Selection) -> tuple[str, ...]:
    root = selection.root
    actual = Path(git(root, ("rev-parse", "--show-toplevel")).decode().strip()).resolve()
    if root != actual:
        raise GateError("For Git modes, --root must be the repository root")
    if selection.mode == "staged":
        if git(root, ("ls-files", "--unmerged", "-z")):
            raise GateError("Resolve unmerged index entries before checking staged files")
        return _paths(
            git(
                root,
                ("diff", "--cached", "--name-only", "-z", "--no-renames", "--diff-filter=ACMT"),
            )
        )
    revision = _baseline_revision(selection)
    changed = _paths(
        git(
            root,
            ("diff", "--name-only", "-z", "--no-renames", "--diff-filter=ACMT", revision, "--"),
        )
    )
    untracked = _untracked_paths(root)
    return tuple(sorted(set((*changed, *untracked))))


def read_disk(root: Path, path: str) -> bytes:
    """Reject symlink traversal, including a symlink in an ancestor directory."""
    current = root
    for part in Path(path).parts:
        current = current / part
        if current.is_symlink():
            raise GateError(f"Refusing source/config symlink: {path}")
    if not current.resolve().is_relative_to(root):
        raise GateError(f"Path escapes root: {path}")
    return current.read_bytes()


def read_index(root: Path, path: str) -> bytes:
    """Check index mode before reading a blob; staged symlinks are not source."""
    entries = index_entries(git(root, ("ls-files", "--stage", "-z")))
    with GitBlobReader(root) as reader:
        return reader.read(staged_blob(entries, path).blob)


def sources(
    selection: Selection, policy: Policy, analyzers: AnalyzerRegistry | None = None
) -> tuple[Source, ...]:
    """Read exact snapshots and attach edit lines for affected-scope reporting."""
    analyzers = analyzers if analyzers is not None else registry()
    paths = (
        _disk_paths(selection.root, policy, analyzers)
        if selection.mode == "all"
        else _git_paths(selection)
    )
    with GitBlobReader(selection.root) as reader:
        inputs = _read_sources(selection, paths, policy, analyzers, reader)
    return inputs if selection.mode == "all" else _changed_sources(selection, inputs)


def usage_sources(
    selection: Selection, policy: Policy, analyzers: AnalyzerRegistry
) -> tuple[Source, ...]:
    """Read unchanged reference evidence from the same disk or index view as the audit."""
    if selection.mode == "staged":
        paths = _paths(git(selection.root, ("ls-files", "--cached", "-z")))
    else:
        paths = _disk_paths(selection.root, policy, analyzers)
    with GitBlobReader(selection.root) as reader:
        return _read_sources(selection, paths, policy, analyzers, reader)


def deleted_sources(
    selection: Selection, policy: Policy, analyzers: AnalyzerRegistry
) -> tuple[Source, ...]:
    """Read baseline blobs for files removed by the selected comparison."""
    revision = _baseline_revision(selection)
    if selection.mode == "staged":
        if git(selection.root, ("ls-files", "--unmerged", "-z")):
            raise GateError("Resolve unmerged index entries before checking staged files")
    entries = _diff_status(selection, revision, ("--diff-filter=D",))
    result: list[Source] = []
    tree: dict[str, GitBlob] | None = None
    with GitBlobReader(selection.root) as reader:
        for status, paths in entries:
            if status[:1] != "D" or len(paths) != 1:
                continue
            path = paths[0]
            if not selected(path, policy, analyzers):
                continue
            language = analyzers.language_for(path)
            if language is None:
                raise GateError(f"Selected source has no registered language: {path}")
            if tree is None:
                tree = tree_entries(git(selection.root, ("ls-tree", "-r", "-z", revision)))
            blob = tree.get(path)
            if blob is None:
                raise GateError(f"Deleted path is not in the baseline tree: {path}")
            content = reader.read(blob)
            result.append(Source(path, analyzers.to_utf8(language, path, content), language))
    return tuple(result)


def changed_paths(selection: Selection) -> tuple[str, ...]:
    """List every changed path while ignoring exact renames and including untracked files."""
    entries = _diff_status(selection, _baseline_revision(selection))
    paths = [path for status, names in entries if status != "R100" for path in names]
    if selection.mode != "staged":
        paths.extend(_untracked_paths(selection.root))
    return tuple(sorted(set(paths)))


def baseline_sources(
    selection: Selection, paths: tuple[str, ...], analyzers: AnalyzerRegistry
) -> tuple[Source, ...]:
    """Read baseline blobs that still exist for given current paths."""
    revision = _baseline_revision(selection)
    entries = tree_entries(git(selection.root, ("ls-tree", "-r", "-z", revision)))
    result: list[Source] = []
    with GitBlobReader(selection.root) as reader:
        for path in paths:
            language = analyzers.language_for(path)
            if language is None or path not in entries:
                continue
            content = reader.read(entries[path])
            result.append(Source(path, analyzers.to_utf8(language, path, content), language))
    return tuple(result)


def _baseline_revision(selection: Selection) -> str:
    if selection.mode == "staged":
        return "HEAD"
    if selection.base is None:
        raise GateError("Base mode requires a commit reference")
    return (
        git(
            selection.root,
            ("rev-parse", "--verify", "--end-of-options", f"{selection.base}^{{commit}}"),
        )
        .decode()
        .strip()
    )


def _diff_status(
    selection: Selection, revision: str, filter_option: tuple[str, ...] = ()
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Run the exact-rename-aware name-status diff used by changed and deleted views."""
    comparison = ("--cached",) if selection.mode == "staged" else (revision,)
    arguments = ("diff", *filter_option, "--name-status", "--find-renames=100%", "-z")
    return _name_status(git(selection.root, (*arguments, *comparison, "--")))


def _name_status(output: bytes) -> tuple[tuple[str, tuple[str, ...]], ...]:
    if output and not output.endswith(b"\0"):
        raise GateError("Git returned a malformed filename list")
    tokens = output.split(b"\0")[:-1] if output else []
    entries: list[tuple[str, tuple[str, ...]]] = []
    index = 0
    while index < len(tokens):
        status = tokens[index].decode("utf-8")
        index += 1
        width = 2 if status[:1] in {"R", "C"} else 1
        names = tokens[index : index + width]
        if len(names) != width:
            raise GateError("Git returned a malformed name-status list")
        entries.append((status, tuple(name.decode("utf-8") for name in names)))
        index += width
    return tuple(entries)


def _read_sources(
    selection: Selection,
    paths: tuple[str, ...],
    policy: Policy,
    analyzers: AnalyzerRegistry,
    reader: GitBlobReader,
) -> tuple[Source, ...]:
    """Read selected sources from the index batch or the working tree."""
    index = (
        index_entries(git(selection.root, ("ls-files", "--stage", "-z")))
        if selection.mode == "staged"
        else None
    )
    result: list[Source] = []
    for path in paths:
        if not selected(path, policy, analyzers):
            continue
        if index is not None:
            content = reader.read(staged_blob(index, path).blob)
        else:
            content = read_disk(selection.root, path)
        language = analyzers.language_for(path)
        if language is None:
            raise GateError(f"Selected source has no registered language: {path}")
        result.append(Source(path, analyzers.to_utf8(language, path, content), language))
    return tuple(result)


def _diff_view(selection: Selection) -> tuple[tuple[str, ...], frozenset[str]]:
    """Return comparison arguments and untracked paths for zero-context diffs."""
    if selection.mode == "staged":
        return ("--cached",), frozenset()
    return (_baseline_revision(selection),), _untracked_paths(selection.root)


def _changed_sources(selection: Selection, inputs: tuple[Source, ...]) -> tuple[Source, ...]:
    """Use zero-context diffs from the same index or working view as source reads."""
    comparison, untracked = _diff_view(selection)
    tracked = tuple(source.path for source in inputs if source.path not in untracked)
    changes: dict[str, frozenset[int] | None] = {}
    for chunk in _path_chunks(tracked):
        diff = git(selection.root, _diff_arguments(comparison, chunk))
        changes.update(_diff_changes(diff, chunk))
    return tuple(
        source
        if source.path in untracked
        else replace(source, changed_lines=changes.get(source.path, frozenset()))
        for source in inputs
    )


def _diff_arguments(comparison: tuple[str, ...], chunk: tuple[str, ...]) -> tuple[str, ...]:
    """Build the fixed zero-context diff command for one pathspec chunk.

    Exclude deletions because a literal pathspec also recurses into matching
    baseline directory paths whose removed files belong to the deletion view.
    """
    return (
        "diff",
        *comparison,
        "--no-ext-diff",
        "--no-textconv",
        "--no-renames",
        "--diff-filter=ACMT",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        "--text",
        "--no-color",
        "--unified=0",
        "--",
        *(f":(literal){path}" for path in chunk),
    )


def _path_chunks(paths: tuple[str, ...]) -> tuple[tuple[str, ...], ...]:
    """Split pathspec arguments so each batch stays within command-line limits."""
    chunks: list[tuple[str, ...]] = []
    current: list[str] = []
    size = 0
    for path in paths:
        argument = len(f":(literal){path}".encode())
        if current and size + argument > _MAX_PATH_BYTES:
            chunks.append(tuple(current))
            current, size = [], 0
        current.append(path)
        size += argument
    if current:
        chunks.append(tuple(current))
    return tuple(chunks)


def _diff_changes(output: bytes, chunk: tuple[str, ...]) -> dict[str, frozenset[int] | None]:
    """Split one batch diff into per-path segments and map changed lines."""
    if not output:
        return {}
    if not output.startswith(_DIFF_PREFIX):
        raise GateError(_MALFORMED_DIFF)
    body = output[len(_DIFF_PREFIX) :]
    if body.endswith(b"\n"):
        body = body[:-1]
    candidates = frozenset(chunk)
    changes: dict[str, frozenset[int] | None] = {}
    for segment in body.split(b"\ndiff --git "):
        path = _diff_path(segment)
        if path not in candidates:
            raise GateError(f"Git returned a diff for an unexpected path: {path}")
        changes[path] = _changed_lines(_DIFF_PREFIX + segment + b"\n")
    return changes


def _diff_path(segment: bytes) -> str:
    """Recover the exact path from a symmetric diff header line."""
    line = segment.split(b"\n", 1)[0]
    if line.startswith(b'"'):
        return _quoted_diff_path(line)
    return _symmetric_diff_path(line)


def _symmetric_diff_path(line: bytes) -> str:
    """Recover an unquoted symmetric ``a/path b/path`` header path."""
    if len(line) < 7 or (len(line) - 5) % 2:
        raise GateError(_MALFORMED_DIFF)
    width = (len(line) - 5) // 2
    if line[:2] != b"a/" or line[2 + width : 5 + width] != b" b/":
        raise GateError(_MALFORMED_DIFF)
    path = line[2 : 2 + width]
    if line[5 + width :] != path:
        raise GateError(_MALFORMED_DIFF)
    return path.decode("utf-8")


def _quoted_diff_path(line: bytes) -> str:
    """Recover a C-quoted symmetric header path and verify both sides match."""
    left, remainder = _quoted_bytes(line)
    if not remainder.startswith(b" "):
        raise GateError(_MALFORMED_DIFF)
    right, trailing = _quoted_bytes(remainder[1:])
    if trailing or not left.startswith(b"a/") or not right.startswith(b"b/"):
        raise GateError(_MALFORMED_DIFF)
    if left[2:] != right[2:]:
        raise GateError(_MALFORMED_DIFF)
    return left[2:].decode("utf-8")


def _quoted_bytes(line: bytes) -> tuple[bytes, bytes]:
    """Decode one C-quoted byte string and return the remaining header bytes."""
    if not line.startswith(b'"'):
        raise GateError(_MALFORMED_DIFF)
    result = bytearray()
    index = 1
    while index < len(line) and line[index] != 34:
        if line[index] == 92:
            byte, index = _escaped_byte(line, index + 1)
        else:
            byte, index = line[index], index + 1
        result.append(byte)
    if index >= len(line):
        raise GateError(_MALFORMED_DIFF)
    return bytes(result), line[index + 1 :]


def _escaped_byte(line: bytes, index: int) -> tuple[int, int]:
    """Decode one Git C escape sequence starting after its backslash."""
    if index >= len(line):
        raise GateError(_MALFORMED_DIFF)
    simple = _ESCAPES.get(line[index])
    if simple is not None:
        return simple, index + 1
    digits = line[index : index + 3]
    if len(digits) != 3 or any(digit not in b"01234567" for digit in digits):
        raise GateError(_MALFORMED_DIFF)
    value = int(digits, 8)
    if value > 255:
        raise GateError(_MALFORMED_DIFF)
    return value, index + 3


def _changed_lines(diff: bytes) -> frozenset[int] | None:
    """Keep deletion anchors and conservatively include removed directive targets.

    Removed marker text only expands scope; parser comment evidence from the
    audited snapshot exclusively controls suppression and directive validation.
    """
    touched: set[int] = set()
    target: int | None = None
    for line in diff.splitlines():
        if line.startswith(b"new file mode "):
            return None
        if line.startswith(b"@@"):
            lines = _hunk_range(line)
            touched.update(lines or (max(1, lines.start),))
            target = lines.stop if lines else lines.start + 1
        elif target is not None and line.startswith(b"-") and b"pluvy:" in line:
            touched.add(target)
    return frozenset(touched)


def _hunk_range(line: bytes) -> range:
    match = re.fullmatch(rb"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@.*", line)
    if match is None:
        raise GateError("Git returned a malformed diff hunk")
    start = int(match[1])
    count = int(match[2]) if match[2] is not None else 1
    if count and start < 1:
        raise GateError("Git returned an invalid changed-line range")
    return range(start, start + count)
