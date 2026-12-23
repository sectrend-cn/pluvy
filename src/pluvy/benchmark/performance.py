"""Performance benchmark and semantic differential verification CLI."""

import argparse
import math
import sys
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from pluvy.benchmark.baseline import (
    BaselineError,
    SemanticBaseline,
    SemanticCapture,
    SemanticComparison,
    render_comparison_text,
)
from pluvy.benchmark.execution import DEFAULT_TIMEOUT_SECONDS, ExecutionError
from pluvy.benchmark.measurement import (
    MeasuredRunner,
    SampleStatistics,
    ScalingPoint,
    ValidatedRun,
    scaling_exponent,
)
from pluvy.benchmark.workload_catalog import WORKLOAD_GENERATORS
from pluvy.benchmark.workloads import (
    AuditMode,
    PreparedWorkload,
    WorkloadContext,
    WorkloadError,
    WorkloadGenerator,
    WorkloadWorkspace,
    WriteBoundary,
)


class _Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ScalePerformance(_Entry):
    """Measured timing dispersion and peak RSS for one workload scale.

    ``max_run_peak_rss_bytes`` is the maximum across measured runs of each
    run's independently captured child peak resident set size, in bytes.
    ``os.wait4`` reports Linux ``ru_maxrss`` in KiB, converted by multiplying
    by 1024, while Darwin reports ``ru_maxrss`` directly in bytes.
    """

    scale: int
    audit: AuditMode
    measured_runs: int
    median_seconds: float
    iqr_seconds: float
    min_seconds: float
    max_seconds: float
    max_run_peak_rss_bytes: int


class WorkloadPerformance(_Entry):
    """All measured scales of one workload and its fitted log-log scaling exponent.

    ``scaling_exponent`` is the least-squares slope of log(median seconds)
    against log(scale), or ``None`` when fewer than two distinct scales were
    measured.
    """

    workload: str
    scale_unit: str
    scaling_exponent: float | None
    scales: tuple[ScalePerformance, ...]


class PerformanceReport(_Entry):
    """Deterministic performance benchmark report over measured runs only."""

    audit: AuditMode
    warmup: int
    runs: int
    workloads: tuple[WorkloadPerformance, ...]


class _Arguments(argparse.Namespace):
    workloads: list[str] | None
    sizes: tuple[int, ...] | None
    warmup: int
    runs: int
    root: str
    audit: AuditMode
    output_dir: str | None
    format: str
    snapshot: str | None
    compare: str | None
    timeout: float


@dataclass(frozen=True)
class _MeasuredScale:
    prepared: PreparedWorkload
    statistics: SampleStatistics
    capture: SemanticCapture


def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a positive integer") from error
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return parsed


def _nonnegative_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a non-negative integer") from error
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be a non-negative integer")
    return parsed


def _positive_sizes(value: str) -> tuple[int, ...]:
    parts = tuple(part.strip() for part in value.split(","))
    if not parts or any(not part for part in parts):
        raise argparse.ArgumentTypeError("sizes must be comma-separated positive integers")
    try:
        sizes = tuple(int(part) for part in parts)
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            "sizes must be comma-separated positive integers"
        ) from error
    if any(size <= 0 for size in sizes):
        raise argparse.ArgumentTypeError("sizes must be positive integers")
    return tuple(sorted(set(sizes)))


def _positive_seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("timeout must be a positive finite number") from error
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("timeout must be a positive finite number")
    return seconds


def _audit_mode(value: str) -> AuditMode:
    try:
        return AuditMode(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"unknown audit mode: {value!r}") from error


def _arguments(arguments: list[str] | None) -> _Arguments:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--workload",
        dest="workloads",
        action="append",
        choices=tuple(WORKLOAD_GENERATORS),
        help="Workload family to run; repeat for multiple families (default: repository)",
    )
    parser.add_argument(
        "--sizes",
        type=_positive_sizes,
        default=None,
        help="Comma-separated positive workload sizes (default: workload-specific)",
    )
    parser.add_argument("--warmup", type=_nonnegative_int, default=1)
    parser.add_argument("--runs", type=_positive_int, default=5)
    parser.add_argument("--root", default=".", help="Repository root for repository audits")
    parser.add_argument("--audit", type=_audit_mode, default=AuditMode.ALL)
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--timeout", type=_positive_seconds, default=DEFAULT_TIMEOUT_SECONDS)
    semantic = parser.add_mutually_exclusive_group()
    semantic.add_argument("--snapshot", default=None, metavar="PATH")
    semantic.add_argument("--compare", default=None, metavar="PATH")
    options = _Arguments()
    parser.parse_args(arguments, namespace=options)
    return options


def _selected_workloads(
    options: _Arguments,
) -> tuple[tuple[str, WorkloadGenerator], ...]:
    names = tuple(dict.fromkeys(options.workloads or ["repository"]))
    return tuple((name, WORKLOAD_GENERATORS[name]) for name in names)


def _output_directory(options: _Arguments, boundary: WriteBoundary) -> Path | None:
    if options.output_dir is None:
        return None
    return boundary.require_outside(Path(options.output_dir), "output directory")


def _prepare_workloads(
    options: _Arguments,
    selected: tuple[tuple[str, WorkloadGenerator], ...],
    artifacts: Path,
    root: Path,
) -> tuple[PreparedWorkload, ...]:
    context = WorkloadContext(artifacts=artifacts, root=root)
    prepared: list[PreparedWorkload] = []
    for name, generator in selected:
        if not generator.supports(options.audit):
            raise WorkloadError(f"{name} workload does not support --audit {options.audit.value}")
        sizes = options.sizes if options.sizes is not None else generator.default_sizes
        for size in sizes:
            prepared.append(generator.prepare(context, size, options.audit))
    return tuple(prepared)


def _measure_prepared(
    prepared: PreparedWorkload, runner: MeasuredRunner, warmup: int, runs: int
) -> _MeasuredScale:
    all_runs: tuple[ValidatedRun, ...] = tuple(
        runner.run_validated(prepared.root, prepared.audit_arguments) for _ in range(warmup + runs)
    )
    measured = all_runs[warmup:]
    first = measured[0]
    statistics = SampleStatistics.from_samples(
        tuple(run.elapsed_seconds for run in measured),
        tuple(run.peak_rss_bytes for run in measured),
    )
    capture = SemanticCapture(
        workload=prepared.name,
        scale=prepared.scale,
        audit=prepared.audit,
        report=first.report,
        exit_code=first.exit_code,
        stderr=first.stderr,
    )
    return _MeasuredScale(prepared=prepared, statistics=statistics, capture=capture)


def _scale_row(measured: _MeasuredScale) -> ScalePerformance:
    statistics = measured.statistics
    return ScalePerformance(
        scale=measured.prepared.scale,
        audit=measured.prepared.audit,
        measured_runs=statistics.measured_runs,
        median_seconds=statistics.median_seconds,
        iqr_seconds=statistics.iqr_seconds,
        min_seconds=statistics.min_seconds,
        max_seconds=statistics.max_seconds,
        max_run_peak_rss_bytes=statistics.max_run_peak_rss_bytes,
    )


def _build_report(options: _Arguments, measured: tuple[_MeasuredScale, ...]) -> PerformanceReport:
    grouped: dict[str, list[_MeasuredScale]] = {}
    for item in measured:
        grouped.setdefault(item.prepared.name, []).append(item)
    workloads: list[WorkloadPerformance] = []
    for name in sorted(grouped):
        entries = sorted(grouped[name], key=lambda item: item.prepared.scale)
        points = tuple(
            ScalingPoint(item.prepared.scale, item.statistics.median_seconds) for item in entries
        )
        workloads.append(
            WorkloadPerformance(
                workload=name,
                scale_unit=entries[0].prepared.scale_unit,
                scaling_exponent=scaling_exponent(points),
                scales=tuple(_scale_row(item) for item in entries),
            )
        )
    return PerformanceReport(
        audit=options.audit,
        warmup=options.warmup,
        runs=options.runs,
        workloads=tuple(workloads),
    )


def _run_workloads(
    options: _Arguments,
    selected: tuple[tuple[str, WorkloadGenerator], ...],
    boundary: WriteBoundary,
) -> tuple[PerformanceReport, tuple[SemanticCapture, ...]]:
    output = _output_directory(options, boundary)
    workspace = WorkloadWorkspace(output)
    with workspace.directory() as artifacts:
        prepared = _prepare_workloads(options, selected, artifacts, boundary.root)
        runner = MeasuredRunner(options.timeout)
        measured = tuple(
            _measure_prepared(item, runner, options.warmup, options.runs) for item in prepared
        )
    return _build_report(options, measured), tuple(item.capture for item in measured)


def render_performance_text(report: PerformanceReport) -> str:
    """Render the performance report as deterministic human-readable lines."""
    lines = [
        f"Performance benchmark: audit={report.audit.value}, "
        f"warmup={report.warmup}, runs={report.runs}"
    ]
    for workload in report.workloads:
        lines.append(
            f"{workload.workload} [{workload.scale_unit}]: "
            f"scaling exponent {_exponent_text(workload.scaling_exponent)}"
        )
        for scale in workload.scales:
            lines.append(
                f"  scale {scale.scale} ({scale.audit.value}): "
                f"median {scale.median_seconds:.6f}s, "
                f"IQR {scale.iqr_seconds:.6f}s, "
                f"min {scale.min_seconds:.6f}s, "
                f"max {scale.max_seconds:.6f}s, "
                f"max run peak RSS {scale.max_run_peak_rss_bytes} bytes"
            )
    return "\n".join(lines)


def _exponent_text(value: float | None) -> str:
    if value is None:
        return "undefined"
    return f"{value:.3f}"


def _emit_performance(report: PerformanceReport, output: str) -> None:
    if output == "json":
        print(report.model_dump_json(indent=2))
        return
    print(render_performance_text(report))


def _emit_comparison(comparison: SemanticComparison, output: str) -> None:
    if output == "json":
        print(comparison.model_dump_json(indent=2))
        return
    print(render_comparison_text(comparison))


def _execute(options: _Arguments) -> int:
    boundary = WriteBoundary(Path(options.root))
    snapshot = (
        boundary.require_outside(Path(options.snapshot), "snapshot path")
        if options.snapshot is not None
        else None
    )
    selected = _selected_workloads(options)
    saved_baseline = (
        SemanticBaseline.load(Path(options.compare)) if options.compare is not None else None
    )
    report, captures = _run_workloads(options, selected, boundary)
    if snapshot is not None:
        SemanticBaseline.from_captures(captures).save(snapshot)
        print(f"Semantic baseline saved: {options.snapshot}", file=sys.stderr)
    if saved_baseline is not None:
        comparison = saved_baseline.compare(SemanticBaseline.from_captures(captures))
        _emit_comparison(comparison, options.format)
        return 0 if comparison.equal else 1
    _emit_performance(report, options.format)
    return 0


def main(arguments: list[str] | None = None) -> int:
    """Run selected workloads, report timing and RSS, and optionally compare semantics."""
    options = _arguments(arguments)
    try:
        return _execute(options)
    except WorkloadError as error:
        print(f"Performance workload error: {error}", file=sys.stderr)
        return 2
    except (BaselineError, ExecutionError) as error:
        print(f"Performance benchmark error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
