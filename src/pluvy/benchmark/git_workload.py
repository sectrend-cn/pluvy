"""Temporary Git repository workload for staged and base changed audits."""

from collections.abc import Callable
from pathlib import Path

from pluvy.benchmark.workloads import (
    AuditMode,
    PreparedWorkload,
    WorkloadContext,
    WorkloadError,
    WorkloadGenerator,
    WorkloadPolicy,
    WriteBoundary,
)
from pluvy.benchmark.workspace import BASELINE_MESSAGE, WorkspaceError, run_git

_GIT_TIMEOUT_SECONDS = 60.0
_SUPPORTED_AUDITS = frozenset({AuditMode.STAGED, AuditMode.BASE})


class GitChangeWorkload(WorkloadGenerator):
    """Commit a test baseline and leave staged or working-tree changes for audit."""

    identifier = "git-change"
    default_sizes = (50,)
    scale_unit = "test_files"

    def supports(self, audit: AuditMode) -> bool:
        return audit in _SUPPORTED_AUDITS

    def prepare(self, context: WorkloadContext, size: int, audit: AuditMode) -> PreparedWorkload:
        if not self.supports(audit):
            raise WorkloadError("git-change workload supports only --audit staged or --audit base")
        root = context.require_outside_root(
            context.artifacts / self.identifier / f"{audit.value}-{size}",
            "git-change workload output",
        )
        WorkloadPolicy.for_tests(("json", "pydantic")).write(root, context.boundary)
        self._write_tests(root, size, self._baseline_source, context.boundary)
        self._commit_baseline(root)
        self._write_tests(root, size, self._changed_source, context.boundary)
        if audit is AuditMode.STAGED:
            self._git(root, "add", "--all")
        return PreparedWorkload(
            name=self.identifier,
            scale=size,
            scale_unit=self.scale_unit,
            audit=audit,
            root=root,
        )

    def _write_tests(
        self, root: Path, size: int, source: Callable[[int], str], boundary: WriteBoundary
    ) -> None:
        tests = root / "tests"
        for index in range(size):
            boundary.write_file(tests / f"test_case_{index}.py", source(index))

    def _commit_baseline(self, root: Path) -> None:
        self._git(root, "init", "--quiet")
        self._git(root, "add", "--all")
        self._git(
            root,
            "commit",
            "--quiet",
            "--allow-empty",
            "--no-verify",
            "--message",
            BASELINE_MESSAGE,
        )

    def _git(self, root: Path, *arguments: str) -> None:
        try:
            return run_git(root, _GIT_TIMEOUT_SECONDS, *arguments)
        except WorkspaceError as error:
            raise WorkloadError(str(error)) from error

    def _baseline_source(self, index: int) -> str:
        return "\n".join(
            (
                "def helper(value: int) -> int:",
                "    return value + 1",
                "",
                f"def test_case_{index}() -> None:",
                *(f"    assert helper({value}) == {value + 1}" for value in range(5)),
                "",
            )
        )

    def _changed_source(self, index: int) -> str:
        return "\n".join(
            (
                "def helper(value: int) -> int:",
                "    return value + 1",
                "",
                f"def test_case_{index}() -> None:",
                "    assert helper(0) == 1",
                "",
            )
        )
