"""Timed Pluvy subprocess measurement, RSS collection and scaling statistics."""

from __future__ import annotations

import math
import os
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from pluvy.benchmark.execution import (
    ExecutionError,
    ProcessOutcome,
    cli_environment,
    pluvy_command,
    review_process,
)
from pluvy.diagnostics import Report

_WAIT_POLL_SECONDS = 0.005
_KIBIBYTE_BYTES = 1024


def peak_rss_bytes_from_maxrss(ru_maxrss: int, platform_name: str) -> int:
    """Normalize ``wait4`` ``ru_maxrss`` to bytes for the host platform.

    Supported measurement platforms expose ``os.wait4``: Linux and other POSIX
    systems report ``ru_maxrss`` in KiB and multiply by 1024, while Darwin
    (macOS) reports ``ru_maxrss`` directly in bytes.
    """
    if platform_name == "darwin":
        return ru_maxrss
    return ru_maxrss * _KIBIBYTE_BYTES


@dataclass(frozen=True)
class TimedProcess:
    """One subprocess outcome, elapsed time and this run's independent peak RSS.

    ``peak_rss_bytes`` is the peak resident set size of this child process as
    reported by ``os.wait4`` for this run alone, normalized to bytes: Linux
    and other POSIX ``ru_maxrss`` KiB values are multiplied by 1024, while
    Darwin values are already bytes.
    """

    outcome: ProcessOutcome
    elapsed_seconds: float
    peak_rss_bytes: int


@dataclass(frozen=True)
class ValidatedRun:
    """One completed Pluvy CLI run validated through the real report contract."""

    elapsed_seconds: float
    peak_rss_bytes: int
    report: Report
    exit_code: int
    stderr: str


@dataclass(frozen=True)
class SampleStatistics:
    """Timing dispersion and maximum per-run peak RSS over measured runs.

    ``median_seconds``, ``iqr_seconds``, ``min_seconds`` and ``max_seconds``
    summarize the measured runs only; warmup runs are excluded. The IQR uses
    inclusive quartiles and is 0.0 for a single measured run.
    ``max_run_peak_rss_bytes`` is the maximum across measured runs of each
    run's independently captured child peak RSS in bytes, where Linux
    and other POSIX ``ru_maxrss`` KiB values are multiplied by 1024 and Darwin
    values are already bytes.
    """

    measured_runs: int
    median_seconds: float
    iqr_seconds: float
    min_seconds: float
    max_seconds: float
    max_run_peak_rss_bytes: int

    @classmethod
    def from_samples(
        cls, elapsed_seconds: tuple[float, ...], peak_rss_bytes: tuple[int, ...]
    ) -> SampleStatistics:
        """Summarize non-empty measured elapsed times and independent peak RSS values."""
        ordered = sorted(elapsed_seconds)
        median = statistics.median(ordered)
        if len(ordered) == 1:
            iqr = 0.0
        else:
            lower, _, upper = statistics.quantiles(ordered, n=4, method="inclusive")
            iqr = upper - lower
        return cls(
            measured_runs=len(ordered),
            median_seconds=median,
            iqr_seconds=iqr,
            min_seconds=ordered[0],
            max_seconds=ordered[-1],
            max_run_peak_rss_bytes=max(peak_rss_bytes),
        )


@dataclass(frozen=True)
class ScalingPoint:
    """One workload scale paired with its median measured elapsed seconds."""

    scale: int
    median_seconds: float


def scaling_exponent(points: tuple[ScalingPoint, ...]) -> float | None:
    """Return the least-squares slope of log(median seconds) over log(scale).

    Positive finite scales and timings are required. Fewer than two points, or
    identical scales, leave the exponent undefined and explicitly ``None``.
    """
    if len(points) < 2:
        return None
    log_scales = tuple(math.log(point.scale) for point in points)
    log_seconds = tuple(math.log(point.median_seconds) for point in points)
    mean_scale = sum(log_scales) / len(log_scales)
    mean_seconds = sum(log_seconds) / len(log_seconds)
    denominator = sum((scale - mean_scale) ** 2 for scale in log_scales)
    if denominator == 0:
        return None
    numerator = sum(
        (scale - mean_scale) * (seconds - mean_seconds)
        for scale, seconds in zip(log_scales, log_seconds, strict=True)
    )
    return numerator / denominator


class MeasuredRunner:
    """Run the real Pluvy CLI subprocess and measure each child independently.

    Measurement requires a POSIX platform exposing ``os.wait4`` for child
    peak RSS accounting, such as Linux or macOS.
    """

    def __init__(self, timeout_seconds: float, interpreter: str = sys.executable) -> None:
        if not hasattr(os, "wait4"):
            raise ExecutionError(
                "performance measurement requires POSIX os.wait4 for child peak RSS "
                f"accounting; unavailable on platform {sys.platform!r}"
            )
        self._timeout_seconds = timeout_seconds
        self._interpreter = interpreter

    def run_validated(self, root: Path, audit_arguments: tuple[str, ...]) -> ValidatedRun:
        """Run one audit, require a valid report and retain exit code and stderr."""
        command = pluvy_command(root, self._interpreter, audit_arguments)
        timed = self.run_command(command)
        report = review_process(timed.outcome)
        if timed.outcome.return_code is None:
            raise ExecutionError("pluvy subprocess exited without a return code")
        return ValidatedRun(
            elapsed_seconds=timed.elapsed_seconds,
            peak_rss_bytes=timed.peak_rss_bytes,
            report=report,
            exit_code=timed.outcome.return_code,
            stderr=timed.outcome.stderr,
        )

    def run_command(self, command: tuple[str, ...]) -> TimedProcess:
        """Run one command with captured streams and wait4 child resource accounting."""
        with tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
            started = time.perf_counter()
            try:
                process = subprocess.Popen(
                    command,
                    stdout=stdout_file,
                    stderr=stderr_file,
                    env=cli_environment(),
                )
            except OSError as error:
                raise ExecutionError(f"could not start pluvy: {error}") from error
            return_code, peak_maxrss, timed_out = self._wait(process)
            elapsed = time.perf_counter() - started
            stdout_file.seek(0)
            stderr_file.seek(0)
            stdout = self._decode(stdout_file.read(), timed_out)
            stderr = self._decode(stderr_file.read(), timed_out)
        return TimedProcess(
            outcome=ProcessOutcome(return_code, stdout, stderr, timed_out),
            elapsed_seconds=elapsed,
            peak_rss_bytes=peak_rss_bytes_from_maxrss(peak_maxrss, sys.platform),
        )

    def _wait(self, process: subprocess.Popen[bytes]) -> tuple[int | None, int, bool]:
        """Wait for the child, reaping through ``wait4`` exactly once on timeout."""
        deadline = time.monotonic() + self._timeout_seconds
        while True:
            pid, status, usage = os.wait4(process.pid, os.WNOHANG)
            if pid != 0:
                code = os.waitstatus_to_exitcode(status)
                process.returncode = code
                return code, usage.ru_maxrss, False
            if time.monotonic() >= deadline:
                os.kill(process.pid, signal.SIGKILL)
                _, status, usage = os.wait4(process.pid, 0)
                process.returncode = os.waitstatus_to_exitcode(status)
                return None, usage.ru_maxrss, True
            time.sleep(_WAIT_POLL_SECONDS)

    def _decode(self, data: bytes, timed_out: bool) -> str:
        if timed_out:
            return data.decode("utf-8", errors="replace")
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ExecutionError(f"pluvy output is not valid UTF-8: {error}") from error
