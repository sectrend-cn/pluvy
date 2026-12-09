"""Execute each benchmark case through the real Pluvy CLI in a subprocess."""

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from pluvy.benchmark.corpus import BenchmarkCase
from pluvy.benchmark.workspace import WorkspaceError, change_repository, git_environment
from pluvy.diagnostics import Report

DEFAULT_TIMEOUT_SECONDS = 120.0
SYNTAX_WARNING_MARKER = "syntax warning:"
ISOLATED_INTERPRETER_FLAG = "-P"
FULL_AUDIT = ("--all",)
CHANGE_AUDIT = ("--base", "HEAD")
_MAX_DETAIL = 2000


class ExecutionError(Exception):
    """A benchmark subprocess result that must not be scored as a detection."""


@dataclass(frozen=True)
class ProcessOutcome:
    """The captured result of one subprocess invocation."""

    return_code: int | None
    stdout: str
    stderr: str
    timed_out: bool


@dataclass(frozen=True)
class CaseRun:
    """A case that produced one validated Pluvy report."""

    case: BenchmarkCase
    report: Report


@dataclass(frozen=True)
class CaseFailure:
    """A case whose execution or report was rejected before scoring."""

    case: BenchmarkCase
    detail: str


CaseOutcome = CaseRun | CaseFailure


def pluvy_command(
    case_root: Path, interpreter: str = sys.executable, audit: tuple[str, ...] = FULL_AUDIT
) -> tuple[str, ...]:
    """Build the real isolated JSON command for one absolute case root and audit mode."""
    return (
        interpreter,
        ISOLATED_INTERPRETER_FLAG,
        "-m",
        "pluvy",
        "--root",
        str(case_root.resolve()),
        *audit,
        "--format",
        "json",
    )


def run_process(
    command: tuple[str, ...], timeout_seconds: float, cwd: Path | None = None
) -> ProcessOutcome:
    """Run a command without a shell and require strictly decodable UTF-8 output.

    The child environment forces UTF-8 streams, so a caller-set ``PYTHONIOENCODING``
    cannot encode the audited report in another charset. A finite timeout the platform
    cannot represent raises ``ExecutionError`` instead of leaking the boundary error,
    so the caller records a case failure.
    """
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            timeout=timeout_seconds,
            env=_cli_environment(),
        )
    except subprocess.TimeoutExpired as error:
        return ProcessOutcome(None, _text(error.stdout), _text(error.stderr), True)
    except OverflowError as error:
        raise ExecutionError(
            f"timeout {timeout_seconds} seconds is not representable on this platform: {error}"
        ) from error
    return ProcessOutcome(
        completed.returncode,
        _strict_text(completed.stdout),
        _strict_text(completed.stderr),
        False,
    )


def review_process(outcome: ProcessOutcome) -> Report:
    """Require one consistent, warning-free JSON report from a completed run."""
    if outcome.timed_out:
        raise ExecutionError("pluvy subprocess timed out")
    if outcome.return_code not in (0, 1):
        raise ExecutionError(
            f"pluvy exited with status {outcome.return_code}: {_tail(outcome.stderr)}"
        )
    if SYNTAX_WARNING_MARKER in outcome.stderr:
        raise ExecutionError(f"unexpected syntax warning: {_tail(outcome.stderr)}")
    report = _report(outcome)
    expected_status = int(any(finding.severity == "error" for finding in report.findings))
    if outcome.return_code != expected_status:
        raise ExecutionError(
            f"exit status {outcome.return_code} contradicts report status {expected_status}"
        )
    return report


def execute_case(
    case: BenchmarkCase,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    interpreter: str = sys.executable,
) -> CaseOutcome:
    """Run one case outside its root and convert any execution failure into an outcome.

    A change case first replays its baseline commit in a temporary repository and
    then runs the changed audit against ``HEAD`` there.
    """
    try:
        if case.baseline is None:
            return CaseRun(case, _audit(case.root, FULL_AUDIT, timeout_seconds, interpreter))
        with change_repository(case.baseline, case.root, timeout_seconds) as repository:
            report = _audit(repository, CHANGE_AUDIT, timeout_seconds, interpreter)
        return CaseRun(case, report)
    except (ExecutionError, WorkspaceError) as error:
        return CaseFailure(case, str(error))
    except OSError as error:
        return CaseFailure(case, f"could not start pluvy: {error}")


def execute_corpus(
    cases: tuple[BenchmarkCase, ...],
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    interpreter: str = sys.executable,
) -> tuple[CaseOutcome, ...]:
    """Execute every case in corpus order."""
    return tuple(execute_case(case, timeout_seconds, interpreter) for case in cases)


def _audit(root: Path, audit: tuple[str, ...], timeout_seconds: float, interpreter: str) -> Report:
    command = pluvy_command(root, interpreter, audit)
    return review_process(run_process(command, timeout_seconds))


def _cli_environment() -> dict[str, str]:
    """Copy the Git-isolated caller environment and force UTF-8 streams for the CLI."""
    return {**git_environment(), "PYTHONIOENCODING": "utf-8"}


def _report(outcome: ProcessOutcome) -> Report:
    try:
        return Report.model_validate_json(outcome.stdout)
    except ValidationError as error:
        raise ExecutionError(f"pluvy did not print a single valid JSON report: {error}") from error


def _text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _strict_text(value: bytes) -> str:
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ExecutionError(f"pluvy output is not valid UTF-8: {error}") from error


def _tail(value: str) -> str:
    stripped = value.strip()
    if len(stripped) <= _MAX_DETAIL:
        return stripped
    return stripped[-_MAX_DETAIL:]
