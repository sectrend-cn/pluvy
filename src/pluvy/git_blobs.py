"""Parse Git index and tree listings and stream blob contents through one process."""

import contextlib
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import IO, Self

from pluvy.diagnostics import GateError


@dataclass(frozen=True)
class GitBlob:
    """One tree entry whose object type is checked when its content is read."""

    object_id: str
    path: str


@dataclass(frozen=True)
class GitIndexEntry:
    """One staged index record with its mode, object, stage and exact path."""

    mode: str
    object_id: str
    stage: int
    path: str

    @property
    def blob(self) -> GitBlob:
        """Expose the staged content-addressed blob for the batch reader."""
        return GitBlob(self.object_id, self.path)


@dataclass(frozen=True)
class _ObjectPipe:
    """Hold one running batch reader with its request and response streams."""

    process: subprocess.Popen[bytes]
    requests: IO[bytes]
    responses: IO[bytes]
    diagnostics: IO[bytes]


def _records(output: bytes) -> tuple[bytes, ...]:
    """Validate NUL termination and split non-empty records."""
    if output and not output.endswith(b"\0"):
        raise GateError("Git returned a malformed filename list")
    return tuple(record for record in output.split(b"\0") if record)


def _index_entry(record: bytes) -> GitIndexEntry:
    """Parse one ``<mode> <object> <stage>\\t<path>`` index record."""
    meta, separator, raw_path = record.partition(b"\t")
    fields = meta.split(b" ")
    if not separator or len(fields) != 3 or not all(fields):
        raise GateError("Git returned a malformed index entry")
    try:
        mode = fields[0].decode("ascii")
        object_id = fields[1].decode("ascii")
        stage = int(fields[2].decode("ascii"))
    except ValueError as error:
        raise GateError("Git returned a malformed index entry") from error
    return GitIndexEntry(mode, object_id, stage, raw_path.decode("utf-8"))


def index_entries(output: bytes) -> dict[str, tuple[GitIndexEntry, ...]]:
    """Group staged index entries by exact path while preserving stage order."""
    grouped: dict[str, list[GitIndexEntry]] = {}
    for record in _records(output):
        entry = _index_entry(record)
        grouped.setdefault(entry.path, []).append(entry)
    return {
        path: tuple(sorted(items, key=lambda item: item.stage)) for path, items in grouped.items()
    }


def staged_blob(entries: Mapping[str, tuple[GitIndexEntry, ...]], path: str) -> GitIndexEntry:
    """Return the only regular staged entry for an exact path."""
    matches = entries.get(path, ())
    if len(matches) != 1 or matches[0].mode not in {"100644", "100755"}:
        raise GateError(f"Expected one regular staged file: {path}")
    return matches[0]


def _tree_entry(record: bytes) -> GitBlob:
    """Parse one ``<mode> <type> <object>\\t<path>`` tree record."""
    meta, separator, raw_path = record.partition(b"\t")
    fields = meta.split(b" ")
    if not separator or len(fields) != 3 or not all(fields):
        raise GateError("Git returned a malformed tree entry")
    try:
        object_id = fields[2].decode("ascii")
    except ValueError as error:
        raise GateError("Git returned a malformed tree entry") from error
    path = raw_path.decode("utf-8")
    return GitBlob(object_id, path)


def tree_entries(output: bytes) -> dict[str, GitBlob]:
    """Index tree entries by exact path, retaining non-blob object types."""
    entries: dict[str, GitBlob] = {}
    for record in _records(output):
        entry = _tree_entry(record)
        entries[entry.path] = entry
    return entries


def _request(pipe: _ObjectPipe, blob: GitBlob) -> bytes:
    """Write one object request, flush it, and read its response header line."""
    object_id = blob.object_id.encode("ascii")
    try:
        pipe.requests.write(object_id + b"\n")
        pipe.requests.flush()
    except BrokenPipeError as error:
        raise GateError(f"Git object reader pipe closed: {blob.path}") from error
    return pipe.responses.readline()


def _blob_size(header: bytes, blob: GitBlob) -> int:
    """Validate a blob response header and return its exact decimal size."""
    object_id = blob.object_id.encode("ascii")
    if header == object_id + b" missing\n":
        raise GateError(f"Git object is missing: {blob.path}")
    prefix = object_id + b" blob "
    if not header.startswith(prefix):
        raise GateError(f"Git object is not a blob: {blob.path}")
    if not header.endswith(b"\n"):
        raise GateError(f"Git object response is malformed: {blob.path}")
    size_field = header[len(prefix) : -1]
    if not size_field or not size_field.isdigit():
        raise GateError(f"Git object response is malformed: {blob.path}")
    return int(size_field)


class GitBlobReader:
    """Stream blob contents over one lazily started ``git cat-file --batch`` process."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._pipe: _ObjectPipe | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, *exception: type[BaseException] | BaseException | TracebackType | None
    ) -> None:
        pipe = self._pipe
        if pipe is None:
            return
        self._pipe = None
        with contextlib.suppress(BrokenPipeError):
            pipe.requests.close()
        pipe.process.stdin = None
        try:
            pipe.process.communicate()
            pipe.diagnostics.seek(0)
            diagnostic = pipe.diagnostics.read()
        finally:
            pipe.diagnostics.close()
        if not any(item is not None for item in exception) and pipe.process.returncode:
            raise GateError(diagnostic.decode("utf-8", errors="replace").strip())

    def _start(self) -> _ObjectPipe:
        diagnostics = tempfile.TemporaryFile()
        try:
            process = subprocess.Popen(
                ("git", "-C", str(self.root), "cat-file", "--batch"),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=diagnostics,
            )
        except OSError:
            diagnostics.close()
            raise
        requests = process.stdin
        responses = process.stdout
        if requests is None or responses is None:
            process.kill()
            process.communicate()
            diagnostics.seek(0)
            message = diagnostics.read().decode("utf-8", errors="replace").strip()
            diagnostics.close()
            raise GateError(message or "Git object reader did not expose its pipes")
        self._pipe = _ObjectPipe(process, requests, responses, diagnostics)
        return self._pipe

    def read(self, blob: GitBlob) -> bytes:
        """Request one blob only after its entry is known and read its exact bytes."""
        pipe = self._pipe if self._pipe is not None else self._start()
        size = _blob_size(_request(pipe, blob), blob)
        payload = pipe.responses.read(size + 1)
        if len(payload) != size + 1 or payload[-1:] != b"\n":
            raise GateError(f"Git object response was truncated: {blob.path}")
        return payload[:-1]
