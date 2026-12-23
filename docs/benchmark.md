# Benchmark evaluation

Pluvy includes an end-to-end benchmark runner (`python -m pluvy.benchmark`) that
evaluates detection quality over standalone, human-labelled corpus projects
(such as `benchmarks/corpus/` in a repository checkout). Each case is executed
through the real Pluvy CLI in a subprocess and scored against a closed-world
manifest of expected findings.

Rule semantics, diagnostic IDs, per-language coverage, severity and policy
options remain defined by [Checker configuration](checker-configuration.md),
[Shared engineering standards](engineering-standards.md#automated-gate) and
[the checker reference index](../.agents/skills/pluvy/references/checkers.md).
This document covers the benchmark runner, ground truth, execution, scoring
rules and report schema. The corpus contract and contribution rules are in
[Benchmark corpus](benchmark-corpus.md); current coverage and scope
limitations are in [Benchmark coverage](benchmark-coverage.md).

## Running the benchmark

From the repository root in a development checkout (where `benchmarks/corpus/`
is present):

```sh
mise exec -- uv run --no-sync python -m pluvy.benchmark
```

The repository `mise.toml` pins the Python and uv versions used by CI. Change
cases additionally require `git` on `PATH`.

In a Python environment where `pluvy` is installed from a wheel or sdist, pass
an external `--corpus` directory—distribution packages do not include
`benchmarks/corpus/`:

```sh
python -m pluvy.benchmark --corpus /path/to/corpus
```

### CLI options

| Option | Default | Behavior |
| --- | --- | --- |
| `--corpus CORPUS` | `benchmarks/corpus` | Root directory searched recursively for `case.json` manifests. Relative paths are resolved against the **current working directory**, not the repository root or installed package directory. |
| `--format {text,json}` | `text` | Deterministic human-readable text summary or pretty-printed `BenchmarkReport` JSON (`indent=2`). |
| `--timeout TIMEOUT` | `120.0` | Per-case subprocess timeout in seconds. Must be a positive finite number (`> 0`); `0`, negative values, `nan`, `inf`/`-inf` and non-numeric values are rejected by `argparse` with exit code `2`. The CLI imposes no arbitrary upper limit; positive finite values too large for the platform to represent fail per-case execution (`complete: false`, exit `1`) without a traceback. |

Because `--corpus` defaults to the relative path `benchmarks/corpus` resolved
against the current working directory, running outside a repository checkout or
from an installed distribution requires passing an external
`--corpus /path/to/corpus`.

### Exit codes

| Exit code | Meaning |
| --- | --- |
| `0` | The corpus loaded cleanly and every discovered case completed without execution errors (`complete: true`). Detection misses, false positives and unexpected findings still exit `0`. |
| `1` | Either corpus loading failed before execution (an error prefixed with `Benchmark corpus error:` is printed to `stderr` and no report or metrics are emitted), or at least one case failed subprocess execution or output validation (`complete: false`, with the report still printed to `stdout`). |
| `2` | Invalid command-line arguments (`argparse` usage error, including non-positive, non-finite or non-numeric `--timeout` values). |

## Ground truth vs. runtime findings

`expected` entries represent human-authored ground truth written against the
published checker contract—never generated from current Pluvy output and never
edited to hide missed detections or false positives.

The benchmark keeps human labels and runtime diagnostics as distinct concrete
types:

- **`ExpectedFinding`** (`pluvy.benchmark.corpus`): carries only the
  closed-world match identity `(path, line, rule, severity)`. Column offsets,
  human-readable messages and finding scope are intentionally omitted so ground
  truth stays independent of message wording and column formatting.
- **`Finding`** (`pluvy.diagnostics`): Pluvy's runtime diagnostic record
  (`path`, `line`, `column`, `rule`, `message`, `severity`, `scope`), parsed
  strictly through `Report.model_validate_json`.

In benchmark reports (`CaseSummary`), `matched` and `missing` directly reuse
`ExpectedFinding` (`path`, `line`, `rule`, `severity`), whereas `unexpected`
directly reuses `pluvy.diagnostics.Finding` (`path`, `line`, `column`, `rule`,
`message`, `severity`, `scope`) so reviewers have exact columns, messages and
finding scope when triaging unexpected diagnostics.

## Subprocess execution and error handling

Each case runs in a real subprocess without a shell and with the configured
`--timeout`:

```text
<sys.executable> -P -m pluvy --root <absolute-case-root> --all --format json
<sys.executable> -P -m pluvy --root <temporary-repository> --base HEAD --format json
```

The first form runs full-audit cases; the second runs [change cases](benchmark-corpus.md#change-cases).

The runner does not switch the subprocess working directory (`cwd`) to the case
directory; the case root is passed only as data via an absolute `--root` path.
Passing `-P` prevents Python from prepending an unsafe search path (such as the
current working directory) to `sys.path`, so a `pluvy.py` file inside a case
root cannot shadow the real `pluvy` module. The runner also copies the caller's
environment and explicitly sets `PYTHONIOENCODING=utf-8` for the child process,
so a non-UTF-8 `PYTHONIOENCODING` in the caller environment (for example
`utf-16`) does not corrupt the child CLI's output, while the parent process
still strictly decodes captured `stdout` and `stderr` as UTF-8 and rejects
invalid UTF-8 bytes as a per-case execution failure.

A case is rejected as an unscorable execution error (`error` populated,
`result: null`) rather than scored as clean or missed when any of the following
occurs:

- The subprocess fails to start (`OSError`).
- Execution exceeds `--timeout`.
- `--timeout` is positive and finite but too large for the platform to represent
  (`OverflowError`, converted to a per-case execution failure without a
  traceback; the CLI enforces no arbitrary upper limit).
- `stdout` or `stderr` cannot be decoded as valid UTF-8 (recorded as a case
  failure without aborting remaining cases).
- Pluvy exits with a status other than `0` or `1` (for example, exit code `2`
  for invalid policy or filesystem errors).
- `stderr` contains `syntax warning:`, preventing parser recovery warnings with
  empty findings from turning into false passes or false misses.
- `stdout` is not a single valid JSON document matching `pluvy.diagnostics.Report`.
- The exit code contradicts the parsed report: status must be `1` when at least
  one finding has `severity == "error"`, and `0` otherwise (including
  warning-only reports).

Captured `stderr` attached to an error detail is trimmed and capped to its last
2,000 characters.

Any execution error excludes that case from both finding-level and case-level
metrics, sets `complete` to `false` (`Benchmark complete: no`), and makes
`python -m pluvy.benchmark` exit `1`.

## Scoring and metrics

### Closed-world matching

Scoring is closed-world over each successfully executed case using the exact
4-tuple `FindingKey(path, line, rule, severity)`—manifests and runtime
diagnostics are matched strictly on that key with no fuzzy matching or
message-based pairing. A manifest may declare repeated identical
`(path, line, rule, severity)` entries; expected and observed findings are
scored as multisets:

- Observed findings (processed in sorted `(path, line, column, rule, severity)`
  order) each consume at most one remaining `expected` entry with the same
  exact key (recorded under `matched`, counting as a finding-level **TP**);
  repeated `expected` entries remain independent items consumed one-for-one.
- Every remaining unconsumed `expected` entry is recorded under `missing`
  (finding-level **FN**).
- Every observed `Finding` with no remaining `expected` entry for its key—such
  as any finding on a `good` case, an extra finding on a `bad` case, or an
  excess duplicate finding beyond the declared multiplicity—is recorded under
  `unexpected` (finding-level **FP**).
- **Severity mismatch**: an observed finding at the right `path`, `line` and
  `rule` with the wrong `severity` does not match the expectation, so it scores
  as **1 FN (`missing`) + 1 FP (`unexpected`)** and marks a `bad` case as
  `positive_miss`.
- Finding-level true negatives are not enumerated or fabricated.

### Case-level classification

Each successfully executed case receives one `result`:

| `kind` | Condition | `result` | Metric counter |
| --- | --- | --- | --- |
| `bad` | `missing` is empty (all expected findings matched) | `positive_hit` | `positives_hit` |
| `bad` | `missing` is non-empty (at least one expected finding missed) | `positive_miss` | `positives_missed` |
| `good` | `unexpected` is empty (zero findings emitted) | `negative_pass` | `negatives_passed` (case-level TN) |
| `good` | `unexpected` is non-empty (at least one finding emitted) | `negative_false_positive` | `negatives_flagged` (case-level FP) |

If a `bad` case matches all `expected` findings and also emits an extra
unrelated finding, its case-level `result` is `positive_hit`, while the extra
finding is still reported in `unexpected` and increments finding-level
`false_positives` (reducing `precision` and `f1`).

### Aggregate metrics and zero denominators

Metrics aggregate strictly over successfully executed cases (error cases are
excluded):

- **Finding-level** (`metrics.findings`): `true_positives`, `false_positives`,
  `false_negatives`, `precision = TP / (TP + FP)`, `recall = TP / (TP + FN)` and
  `f1 = 2 * TP / (2 * TP + FP + FN)`.
- **Case-level** (`metrics.cases`): `positives_hit`, `positives_missed`,
  `negatives_passed`, `negatives_flagged`.

When a ratio's denominator is `0`, it is reported explicitly as undefined rather
than coerced to `0`:

- **JSON**: `null`
- **Text**: `undefined` (defined ratios are formatted to three decimal places)

## Output formats

Both output formats sort cases by `case` ID, `matched` and `missing` by
`(path, line, rule, severity)`, and `unexpected` by
`(path, line, column, rule, severity)`.

### Text output

```text
Benchmark corpus: /path/to/pluvy/benchmarks/corpus
imports.wildcard/bad [bad]: positive_hit
  matched: src/module.py:1 imports.wildcard [error]
imports.wildcard/good [good]: negative_pass
Findings: TP 1, FP 0, FN 0; precision 1.000, recall 1.000, F1 1.000
Cases: positives hit 1, missed 0; negatives passed 1, flagged 0
Benchmark complete: yes
```

Each case section shows locatable detail lines whenever present:

- `  matched: <path>:<line> <rule> [<severity>]`
- `  missing: <path>:<line> <rule> [<severity>]`
- `  unexpected: <path>:<line>:<column> <rule> [<severity>] <message>`
- `<case> [<kind>]: error: <detail>` (for failed cases, instead of a scored result)

### JSON output

```json
{
  "corpus": "/path/to/pluvy/benchmarks/corpus",
  "complete": true,
  "cases": [
    {
      "case": "imports.wildcard/bad",
      "kind": "bad",
      "pair": "imports.wildcard",
      "result": "positive_hit",
      "matched": [
        {
          "path": "src/module.py",
          "line": 1,
          "rule": "imports.wildcard",
          "severity": "error"
        }
      ],
      "missing": [],
      "unexpected": [],
      "error": null
    },
    {
      "case": "imports.wildcard/good",
      "kind": "good",
      "pair": "imports.wildcard",
      "result": "negative_pass",
      "matched": [],
      "missing": [],
      "unexpected": [],
      "error": null
    }
  ],
  "metrics": {
    "findings": {
      "true_positives": 1,
      "false_positives": 0,
      "false_negatives": 0,
      "precision": 1.0,
      "recall": 1.0,
      "f1": 1.0
    },
    "cases": {
      "positives_hit": 1,
      "positives_missed": 0,
      "negatives_passed": 1,
      "negatives_flagged": 0
    }
  }
}
```

In each case object, `matched` and `missing` elements use `ExpectedFinding`
(`path`, `line`, `rule`, `severity`), while each `unexpected` element is a full
`pluvy.diagnostics.Finding` preserving `column`, `message` and `scope`
(`"line"` or `"file"`):

```json
{
  "path": "src/module.py",
  "line": 1,
  "column": 1,
  "rule": "imports.wildcard",
  "message": "Import explicit supported names",
  "severity": "error",
  "scope": "line"
}
```

For a failed case, `result` is `null`, `matched`/`missing`/`unexpected` are
empty arrays, `error` holds the failure detail string, and top-level `complete`
is `false`.

## Performance benchmark

Pluvy also includes a performance and semantic-differential benchmark runner
(`python -m pluvy.benchmark.performance`) that times the real Pluvy CLI in
isolated subprocesses across deterministic workloads, measures per-child peak
RSS, fits log-log scaling exponents and optionally snapshots or compares full
semantic outputs.

From the repository root in a development checkout:

```sh
mise exec -- uv run --no-sync python -m pluvy.benchmark.performance
```

### Built-in workloads

Ten workload families are registered in `pluvy.benchmark.workload_catalog.WORKLOAD_GENERATORS`:

| Workload | Default sizes | Scale unit | Supported `--audit` modes | Description |
| --- | --- | --- | --- | --- |
| `repository` | `1` | `repositories` | `all`, `staged`, `base` | Audits `--root` directly without writing into it (supports only size `1`). |
| `go-multi` | `50, 200, 500` | `files` | `all` | Cross-package Go files with struct fields, generics and encoding calls. |
| `ts-multi` | `50, 200, 500` | `files` | `all` | Multi-file TypeScript classes with constructor parameter properties and inheritance. |
| `tsx-multi` | `50, 200, 500` | `files` | `all` | Multi-file TSX sources exercising parameter properties and JSX parsing. |
| `js-single` | `500, 1500, 3000` | `lines` | `all` | Single-file JavaScript guarded projection workload. |
| `ts-single` | `500, 1500, 3000` | `lines` | `all` | Single-file TypeScript guarded projection workload. |
| `tsx-single` | `500, 1500, 3000` | `lines` | `all` | Single-file TSX guarded projection and JSX workload. |
| `java-overloads` | `100, 300` | `lines` | `all` | Single-file Java overload families and repeated type identifiers. |
| `rust-macros` | `100, 300` | `lines` | `all` | Single-file Rust macro definitions/invocations with `let`-binding functions. |
| `git-change` | `50` | `test_files` | `staged`, `base` | Temporary Git repository with a committed test baseline and staged or working-tree changes (`git` required on `PATH`). |

### CLI options

| Option | Default | Behavior |
| --- | --- | --- |
| `--workload NAME` | `repository` | Built-in workload family to run; repeatable for multiple families (deduplicated in selection order). |
| `--sizes N[,N...]` | Workload-specific | Comma-separated positive integers (deduplicated and sorted ascending). Fails with exit code `2` if a workload cannot generate the requested scale (for example a non-`1` size for `repository` or a size below a synthetic workload's minimum generatable scale). |
| `--warmup N` | `1` | Non-negative number of warmup subprocess runs executed before measured runs and excluded from timing, RSS and semantic captures. |
| `--runs N` | `5` | Positive number of measured subprocess runs per `(workload, scale)`. |
| `--root PATH` | `.` | Repository root audited by `repository` workloads and protected against writes by `WriteBoundary`. |
| `--audit {all,staged,base}` | `all` | Audit mode passed to Pluvy (`--all`, `--staged` or `--base HEAD`). Unsupported workload/mode combinations fail with exit code `2`. |
| `--output-dir DIR` | Temporary directory | Optional directory holding generated workloads (cleaned automatically when omitted). Must resolve outside `--root`. |
| `--format {text,json}` | `text` | Deterministic human-readable text or pretty-printed JSON (`indent=2`). Emits `PerformanceReport` normally, or `SemanticComparison` with `--compare`. |
| `--timeout TIMEOUT` | `120.0` | Positive finite per-run subprocess timeout in seconds. |
| `--snapshot PATH` | `None` | Mutually exclusive with `--compare`. Writes a `SemanticBaseline` JSON snapshot (outside `--root`), logs `Semantic baseline saved: <PATH>` to `stderr`, and still emits the performance report on `stdout`. |
| `--compare PATH` | `None` | Mutually exclusive with `--snapshot`. Loads a saved `SemanticBaseline` JSON file, compares every `(workload, scale, audit)` capture against the current run, emits `SemanticComparison` instead of `PerformanceReport`, and exits `0` when identical or `1` when differences are found. |

### Metrics, semantic differential capture and exit codes

Each measured run invokes the isolated Pluvy CLI (`-P -m pluvy --root <abs> ... --format json`) and validates its report, exit status and absence of `syntax warning:` on `stderr`.

- **Per-scale metrics (`ScalePerformance`)**: `scale`, `audit`, `measured_runs`, `median_seconds`, `iqr_seconds` (inclusive quartiles; `0.0` for a single measured run), `min_seconds`, `max_seconds`, and `max_run_peak_rss_bytes` (the maximum across measured runs of each child process's independent peak RSS in bytes).
- **Per-workload summary (`WorkloadPerformance`)**: `workload`, `scale_unit`, `scaling_exponent` (least-squares slope of `log(median_seconds)` against `log(scale)`, reported as `null` in JSON and `undefined` in text when fewer than two distinct scales are measured), and `scales`.
- **Semantic snapshots and `--compare`**: For each `(workload, scale, audit)`, the first measured run's `Report`, `exit_code` and `stderr` are recorded as a `SemanticCapture`. `--compare` requires the saved and current `(workload, scale, audit)` key sets to match exactly and compares report metadata (`mode`, `scope`, `files`, `usage_files`, `disabled_checkers`), exact `Finding` multisets `(path, line, column, rule, message, severity, scope)`, `exit_code` and `stderr`.

| Exit code | Meaning |
| --- | --- |
| `0` | All selected workloads completed cleanly (and, with `--compare`, matched the saved semantic baseline identically). |
| `1` | Execution or baseline error (`Performance benchmark error:` printed to `stderr`, covering `ExecutionError` and `BaselineError`), or `--compare` found semantic differences (comparison output still printed to `stdout`). |
| `2` | Invalid command-line arguments (`argparse` usage error) or workload preparation/boundary failure (`WorkloadError`, printed to `stderr` prefixed with `Performance workload error:`). |

### Write boundary and platform requirements

- **Protected repository write boundary (`WriteBoundary`)**: `--output-dir`, `--snapshot` and every generated workload directory or file are resolved before creation and rejected with `WorkloadError` (exit code `2`) if the resolved path equals or lies inside the resolved `--root` directory, ensuring generated artifacts and baseline files never write into the audited repository.
- **POSIX `os.wait4` platform requirement**: `MeasuredRunner` relies on `os.wait4` for independent per-child peak RSS accounting (supported on POSIX platforms such as Linux and macOS). On platforms without `os.wait4`, `MeasuredRunner` fails with `ExecutionError` (exit code `1`). Linux and other POSIX systems convert `ru_maxrss` from KiB to bytes (`* 1024`), while Darwin (`sys.platform == "darwin"`) reports `ru_maxrss` directly in bytes.
