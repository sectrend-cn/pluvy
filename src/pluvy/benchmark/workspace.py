"""Temporary Git repositories that replay a change case for a changed audit."""

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

GIT_DIRECTORY = ".git"
BASELINE_MESSAGE = "benchmark baseline"
_IDENTITY = "pluvy-benchmark"
_IDENTITY_EMAIL = "pluvy-benchmark@example.invalid"
_FIXED_DATE = "2000-01-01T00:00:00+00:00"


class WorkspaceError(Exception):
    """A change case whose Git repository could not be replayed."""


def git_environment() -> dict[str, str]:
    """Copy the caller environment without Git overrides and isolate user Git configuration.

    Inherited ``GIT_*`` variables such as ``GIT_DIR`` from a hook would redirect every
    command to another repository, and global or system configuration would make rename
    detection and commit identity depend on the machine running the benchmark.
    """
    inherited = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    return {
        **inherited,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": _IDENTITY,
        "GIT_AUTHOR_EMAIL": _IDENTITY_EMAIL,
        "GIT_AUTHOR_DATE": _FIXED_DATE,
        "GIT_COMMITTER_NAME": _IDENTITY,
        "GIT_COMMITTER_EMAIL": _IDENTITY_EMAIL,
        "GIT_COMMITTER_DATE": _FIXED_DATE,
    }


@contextmanager
def change_repository(baseline: Path, current: Path, timeout_seconds: float) -> Iterator[Path]:
    """Commit ``baseline`` in a temporary repository and leave ``current`` as its working tree.

    The repository is removed when the context exits, so the corpus itself is never
    modified and every run starts from the same committed baseline.
    """
    with tempfile.TemporaryDirectory(prefix="pluvy-benchmark-") as directory:
        repository = Path(directory) / "repository"
        _copy_tree(baseline, repository)
        run_git(repository, timeout_seconds, "init", "--quiet")
        run_git(repository, timeout_seconds, "add", "--all")
        run_git(
            repository,
            timeout_seconds,
            "commit",
            "--quiet",
            "--allow-empty",
            "--no-verify",
            "--message",
            BASELINE_MESSAGE,
        )
        _replace_working_tree(repository, current)
        yield repository


def _copy_tree(source: Path, destination: Path) -> None:
    try:
        shutil.copytree(source, destination, dirs_exist_ok=True)
    except (OSError, shutil.Error) as error:
        raise WorkspaceError(
            f"could not copy {source} into the change repository: {error}"
        ) from error


def _replace_working_tree(repository: Path, current: Path) -> None:
    try:
        for entry in repository.iterdir():
            _remove_tracked_entry(entry)
    except OSError as error:
        raise WorkspaceError(f"could not clear the baseline working tree: {error}") from error
    _copy_tree(current, repository)


def _remove_tracked_entry(entry: Path) -> None:
    if entry.name == GIT_DIRECTORY:
        return
    if entry.is_dir() and not entry.is_symlink():
        shutil.rmtree(entry)
        return
    entry.unlink()


def run_git(repository: Path, timeout_seconds: float, *arguments: str) -> None:
    """Run one Git command with isolated configuration and strict failure reporting."""
    command = ("git", *arguments)
    try:
        completed = subprocess.run(
            command,
            cwd=repository,
            capture_output=True,
            timeout=timeout_seconds,
            env=git_environment(),
        )
    except subprocess.TimeoutExpired as error:
        raise WorkspaceError(f"git {arguments[0]} timed out") from error
    except (OSError, OverflowError) as error:
        raise WorkspaceError(f"could not run git {arguments[0]}: {error}") from error
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise WorkspaceError(f"git {arguments[0]} exited with {completed.returncode}: {detail}")
