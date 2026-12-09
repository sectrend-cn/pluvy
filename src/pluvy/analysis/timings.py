"""Explicit per-stage execution timing without global state or module singletons."""

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from time import perf_counter

from pluvy.diagnostics import StageTiming, TimingReport

PREPARE_STAGE = "prepare"
PROJECT_SCOPE = "project"


class RunTimings:
    """Accumulate stage durations that callers pass explicitly down the run."""

    def __init__(self) -> None:
        self._seconds: dict[tuple[str, str], float] = {}

    @contextmanager
    def stage(self, stage: str, language: str) -> Iterator[None]:
        """Measure one stage and add it to the matching scope total."""
        started = perf_counter()
        try:
            yield
        finally:
            self.add(stage, language, perf_counter() - started)

    def add(self, stage: str, language: str, seconds: float) -> None:
        """Accumulate a duration under its stage and analysis scope."""
        key = (stage, language)
        self._seconds[key] = self._seconds.get(key, 0.0) + seconds

    def report(self) -> TimingReport:
        """Project accumulated durations in deterministic stage and scope order."""
        return TimingReport(
            stages=tuple(
                StageTiming(stage=stage, language=language, seconds=seconds)
                for (stage, language), seconds in sorted(self._seconds.items())
            )
        )


def measure(timings: RunTimings | None, stage: str, language: str) -> AbstractContextManager[None]:
    """Measure only when the caller enabled timing for this run."""
    if timings is None:
        return nullcontext()
    return timings.stage(stage, language)
