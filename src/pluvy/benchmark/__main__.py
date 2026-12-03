"""Command-line entry point for the end-to-end Pluvy benchmark evaluation."""

import argparse
import math
import sys
from pathlib import Path

from pluvy.benchmark.corpus import CorpusError, corpus_cases
from pluvy.benchmark.execution import DEFAULT_TIMEOUT_SECONDS, execute_corpus
from pluvy.benchmark.report import BenchmarkReport, build_report, render_text


class _Arguments(argparse.Namespace):
    corpus: str
    format: str
    timeout: float


def _positive_seconds(value: str) -> float:
    seconds = float(value)
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("timeout must be a positive finite number of seconds")
    return seconds


def _arguments(arguments: list[str] | None) -> _Arguments:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--corpus",
        default="benchmarks/corpus",
        help="Benchmark corpus root (default: benchmarks/corpus)",
    )
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument(
        "--timeout",
        type=_positive_seconds,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="Per-case subprocess timeout in seconds (default: %(default)s)",
    )
    options = _Arguments()
    parser.parse_args(arguments, namespace=options)
    return options


def _emit(report: BenchmarkReport, output: str) -> None:
    if output == "json":
        print(report.model_dump_json(indent=2))
        return
    print(render_text(report))


def main(arguments: list[str] | None = None) -> int:
    """Load a strict corpus, run the real CLI and report detection evidence."""
    options = _arguments(arguments)
    corpus_root = Path(options.corpus).resolve()
    try:
        cases = corpus_cases(corpus_root)
    except CorpusError as error:
        print(f"Benchmark corpus error: {error}", file=sys.stderr)
        return 1
    report = build_report(corpus_root, execute_corpus(cases, options.timeout))
    _emit(report, options.format)
    return 0 if report.complete else 1


if __name__ == "__main__":
    sys.exit(main())
