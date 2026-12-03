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
This document covers only the benchmark runner, corpus contract, current
coverage, contribution rules, scoring rules, report schema and scope
limitations.

## Running the benchmark

From the repository root in a development checkout (where `benchmarks/corpus/`
is present):

```sh
uv run --no-sync python -m pluvy.benchmark
```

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

## Corpus layout and `case.json` contract

Every directory containing a `case.json` file under `--corpus` is an
independent minimal Pluvy project:

```text
benchmarks/corpus/
  imports.wildcard/
    bad/
      case.json
      .pluvy/pluvy.json
      src/module.py
    good/
      case.json
      .pluvy/pluvy.json
      src/module.py
```

- **Minimal project requirements**: Each case directory must contain
  `case.json`, `.pluvy/pluvy.json` and the minimal source files selected by that
  policy. During corpus loading (`corpus_cases()`), each case's
  `.pluvy/pluvy.json` is canonically read (`pluvy.snapshots.read_disk()`) and
  strictly parsed (`Policy.model_validate_json()`), and every `expected` entry
  is validated against the CLI analyzer registry (`pluvy.engine.registry()`) and
  `pluvy.snapshots.selected()` as well as the UTF-8 source's LF (`\n`) line
  bounds matching diagnostic coordinates (empty files have `0` lines, a
  non-empty file without a trailing LF counts its final content as the last
  line, a trailing LF does not add an extra blank line, and separators such as
  `U+2028`, `U+2029` or `U+0085` do not increment the diagnostic line count).
  Missing, unreadable or invalid `.pluvy/pluvy.json` files, unselected
  `expected` paths, `expected` lines beyond those LF line bounds, unreadable or
  non-UTF-8 manifests or expected source files, a non-directory corpus root, a
  corpus root with no `case.json` files, or directory enumeration errors while
  traversing `--corpus` (for example an unreadable subdirectory) all fail
  loading as a `CorpusError` before any case runs (`Benchmark corpus error:` on
  `stderr`, exit code `1`, with no report or metrics emitted) rather than
  silently skipping cases or scoring invalid labels.
- **Stable case ID**: A case's identifier is its directory path relative to the
  corpus root in POSIX format—for example `imports.wildcard/bad` and
  `imports.wildcard/good`. Discovery resolves the corpus root to an absolute
  path against the caller's working directory and sorts `case.json` paths
  deterministically.
- **Repository isolation**: `benchmarks/corpus/` stays outside this repository's
  own `.pluvy/pluvy.json` `include` globs (`src/*`, `tests/*`), `mypy`, `ruff`
  and `pytest` discovery so deliberate policy violations in corpus projects do
  not interfere with repository gates.

### Strict `case.json` schema

`case.json` is validated strictly (`extra="forbid"`, `strict=True`): unknown
fields are rejected and JSON values must already have their declared types (no
implicit string-to-integer coercion).

| Field | Type | Constraints |
| --- | --- | --- |
| `version` | `int` | Must equal `1`. |
| `kind` | `"good" \| "bad"` | Declares whether the case is a clean negative (`good`) or a defect-bearing positive (`bad`). |
| `pair` | `str` | Non-empty, non-whitespace-only identifier grouping related positive and negative cases (for example `"imports.wildcard"`). Preserved in reports; the loader allows running a single case or subset without requiring both halves of a pair to be present. |
| `expected` | `list[ExpectedFinding]` | Required array. Must be empty (`[]`) when `kind` is `"good"`, and must contain at least one entry when `kind` is `"bad"`. Duplicate `(path, line, rule, severity)` match keys within `expected` are rejected. |

Each `ExpectedFinding` element in `expected` accepts only:

| Field | Type | Constraints |
| --- | --- | --- |
| `path` | `str` | Normalized relative POSIX path to an existing file inside the case directory that is selected by the case's `.pluvy/pluvy.json` and the CLI analyzer registry (`pluvy.engine.registry()` + `pluvy.snapshots.selected()`). Absolute paths, backslashes (`\`), `.` or `..` segments, redundant slashes (`//`), trailing slashes, missing files and unselected files (such as `case.json` or excluded/unsupported files) are rejected as corpus errors. |
| `line` | `int` | One-based line number (`>= 1`) within the UTF-8 source file's LF (`\n`) line bounds (canonically read via `pluvy.snapshots.read_disk()`), matching diagnostic coordinates: empty files have `0` lines, non-empty content without a trailing LF counts as the last line, a trailing LF does not create an extra blank line, and separators such as `U+2028`, `U+2029` or `U+0085` do not increase the diagnostic line count. Unreadable or non-UTF-8 source files and `expected` lines beyond the LF line bounds fail before execution with `CorpusError`. |
| `rule` | `str` | Non-empty diagnostic ID registered on Pluvy's built-in analyzers (`builtin_analyzers()`). Unknown IDs, checker group keys that are not diagnostic IDs (such as `function_size`) and the run-level `test.deletion` diagnostic are rejected. |
| `severity` | `"error" \| "warning"` | Optional; defaults to `"error"`. |

### `good` and `bad` pairing semantics

Cases are organized in `good` / `bad` pairs linked by a shared `pair` value:

- **`bad` (positive case)**: Contains code that violates the target rule under
  its `.pluvy/pluvy.json` and declares every finding Pluvy is expected to emit.
- **`good` (negative case)**: Contains compliant counterpart code sharing the
  same `pair` value that must emit zero findings (`"expected": []`).

Example `bad` manifest (`benchmarks/corpus/imports.wildcard/bad/case.json`):

```json
{
  "version": 1,
  "kind": "bad",
  "pair": "imports.wildcard",
  "expected": [
    {
      "path": "src/module.py",
      "line": 1,
      "rule": "imports.wildcard",
      "severity": "error"
    }
  ]
}
```

Example `good` manifest (`benchmarks/corpus/imports.wildcard/good/case.json`):

```json
{
  "version": 1,
  "kind": "good",
  "pair": "imports.wildcard",
  "expected": []
}
```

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
```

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
4-tuple `(path, line, rule, severity)`:

- Each `expected` entry matches at most one observed `Finding` (recorded under
  `matched`, counting as a finding-level **TP**).
- Every `expected` entry without an exact match is recorded under `missing`
  (finding-level **FN**).
- Every observed `Finding` that does not match a remaining `expected` entry—such
  as any finding on a `good` case, an extra finding on a `bad` case, or a
  duplicate finding beyond a single expectation—is recorded under `unexpected`
  (finding-level **FP**).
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

## Current coverage and limitations

`benchmarks/corpus/` currently covers all **28** diagnostic IDs registered on
Pluvy's built-in analyzers (`pluvy.benchmark.corpus.registered_rules()`), with
**28** `good` / `bad` pairs (**56** cases total): **25** Python pairs and **3**
TypeScript pairs (`flow.fallback`, `type.nullable`, `type.union`).

Each registered diagnostic currently has **one minimal single-language variant**
(one `bad` case and one `good` case). This establishes end-to-end coverage of
every `--all`-evaluable diagnostic ID, but it is **not** a full
diagnostic × language matrix across all six analyzers: Go, Java,
JavaScript/JSX and TSX have no corpus cases yet, and language-specific variants
beyond the selected language are not yet represented. Rule semantics, per-language
availability and options remain owned by the linked checker reference pages.

### Coverage matrix

Pair paths (`bad` / `good`) below are relative to `benchmarks/corpus/`; source
file paths are relative to each case directory. Each `bad` case declares a
single closed-world expectation for its diagnostic (`severity: "warning"` for
`unused.return`, and `severity: "error"` for the remaining 27 diagnostics,
matching their checker specifications); each `good` case declares
`"expected": []`.

| Diagnostic | Language | Pair (`bad` / `good`) | Source file | Checker reference |
| --- | --- | --- | --- | --- |
| `architecture.dispatch` | Python | `architecture.dispatch/bad`, `architecture.dispatch/good` | `src/module.py` | [`architecture.dispatch`](../.agents/skills/pluvy/references/checkers/architecture.dispatch.md) |
| `architecture.import` | Python | `architecture.import/bad`, `architecture.import/good` | `src/domain/service.py` | [`architecture.import`](../.agents/skills/pluvy/references/checkers/architecture.import.md) |
| `architecture.object_model` | Python | `architecture.object_model/bad`, `architecture.object_model/good` | `src/module.py` | [`architecture.object_model`](../.agents/skills/pluvy/references/checkers/architecture.object_model.md) |
| `architecture.owner` | Python | `architecture.owner/bad`, `architecture.owner/good` | `src/module.py` | [`architecture.owner`](../.agents/skills/pluvy/references/checkers/architecture.owner.md) |
| `architecture.structure` | Python | `architecture.structure/bad`, `architecture.structure/good` | `src/module.py` | [`architecture.structure`](../.agents/skills/pluvy/references/checkers/architecture.structure.md) |
| `flow.fallback` | TypeScript | `flow.fallback/bad`, `flow.fallback/good` | `src/module.ts` | [`flow.handling`](../.agents/skills/pluvy/references/checkers/flow.handling.md) |
| `flow.swallow` | Python | `flow.swallow/bad`, `flow.swallow/good` | `src/module.py` | [`flow.handling`](../.agents/skills/pluvy/references/checkers/flow.handling.md) |
| `imports.wildcard` | Python | `imports.wildcard/bad`, `imports.wildcard/good` | `src/module.py` | [`imports.wildcard`](../.agents/skills/pluvy/references/checkers/imports.wildcard.md) |
| `size.complexity` | Python | `size.complexity/bad`, `size.complexity/good` | `src/module.py` | [`function_size`](../.agents/skills/pluvy/references/checkers/function_size.md) |
| `size.lines` | Python | `size.lines/bad`, `size.lines/good` | `src/module.py` | [`function_size`](../.agents/skills/pluvy/references/checkers/function_size.md) |
| `size.nesting` | Python | `size.nesting/bad`, `size.nesting/good` | `src/module.py` | [`function_size`](../.agents/skills/pluvy/references/checkers/function_size.md) |
| `size.parameters` | Python | `size.parameters/bad`, `size.parameters/good` | `src/module.py` | [`function_size`](../.agents/skills/pluvy/references/checkers/function_size.md) |
| `size.statements` | Python | `size.statements/bad`, `size.statements/good` | `src/module.py` | [`function_size`](../.agents/skills/pluvy/references/checkers/function_size.md) |
| `structure.guarded_projection` | Python | `structure.guarded_projection/bad`, `structure.guarded_projection/good` | `src/module.py` | [`structure.guarded_projection`](../.agents/skills/pluvy/references/checkers/structure.guarded_projection.md) |
| `test.tautology` | Python | `test.tautology/bad`, `test.tautology/good` | `tests/test_sample.py` | [`test.integrity`](../.agents/skills/pluvy/references/checkers/test.integrity.md) |
| `test.vacuous` | Python | `test.vacuous/bad`, `test.vacuous/good` | `tests/test_sample.py` | [`test.integrity`](../.agents/skills/pluvy/references/checkers/test.integrity.md) |
| `type.annotation` | Python | `type.annotation/bad`, `type.annotation/good` | `src/module.py` | [`type.annotation`](../.agents/skills/pluvy/references/checkers/type.annotation.md) |
| `type.assertion` | Python | `type.assertion/bad`, `type.assertion/good` | `src/module.py` | [`type.assertion`](../.agents/skills/pluvy/references/checkers/type.assertion.md) |
| `type.boundary` | Python | `type.boundary/bad`, `type.boundary/good` | `src/module.py` | [`type.boundary`](../.agents/skills/pluvy/references/checkers/type.boundary.md) |
| `type.broad` | Python | `type.broad/bad`, `type.broad/good` | `src/module.py` | [`type.broad`](../.agents/skills/pluvy/references/checkers/type.broad.md) |
| `type.nullable` | TypeScript | `type.nullable/bad`, `type.nullable/good` | `src/module.ts` | [`type.contract`](../.agents/skills/pluvy/references/checkers/type.contract.md) |
| `type.signature` | Python | `type.signature/bad`, `type.signature/good` | `src/module.py` | [`type.signature`](../.agents/skills/pluvy/references/checkers/type.signature.md) |
| `type.suppression` | Python | `type.suppression/bad`, `type.suppression/good` | `src/module.py` | [`type.suppression`](../.agents/skills/pluvy/references/checkers/type.suppression.md) |
| `type.union` | TypeScript | `type.union/bad`, `type.union/good` | `src/module.ts` | [`type.contract`](../.agents/skills/pluvy/references/checkers/type.contract.md) |
| `unused.field` | Python | `unused.field/bad`, `unused.field/good` | `src/module.py` | [`unused.field`](../.agents/skills/pluvy/references/checkers/unused.field.md) |
| `unused.function` | Python | `unused.function/bad`, `unused.function/good` | `src/module.py` | [`unused.function`](../.agents/skills/pluvy/references/checkers/unused.function.md) |
| `unused.parameter` | Python | `unused.parameter/bad`, `unused.parameter/good` | `src/module.py` | [`unused.parameter`](../.agents/skills/pluvy/references/checkers/unused.parameter.md) |
| `unused.return` | Python | `unused.return/bad`, `unused.return/good` | `src/module.py` | [`unused.return`](../.agents/skills/pluvy/references/checkers/unused.return.md) |

### Scope limitations

- **Single minimal variant per diagnostic**: Each of the 28 registered
  diagnostics currently has one Python or TypeScript pair rather than full
  diagnostic × language coverage across Python, Go, Java, JavaScript/JSX,
  TypeScript and TSX.
- **`test.deletion` is not covered**:
  [`test.deletion`](../.agents/skills/pluvy/references/checkers/test.deletion.md)
  is a run-level gate active only in changed-audit modes (`--base` and
  `--staged`) against Git history; it is outside analyzer registration
  (`builtin_analyzers()` / `registered_rules()`) and cannot be evaluated by the
  `--all` single-project harness (naming `test.deletion` in `case.json` fails
  manifest validation).
- **No `--base`, `--staged` or Git-history modes**: The runner always executes
  `pluvy --all` against standalone case directories.
- **No baseline storage or regression diffing**: Each invocation reports the
  current run's findings and metrics without persisting or comparing historical
  baselines.
- **No CI pass/fail threshold**: Detection misses and false positives do not
  return a non-zero exit code; exit code `1` indicates only corpus contract
  errors or incomplete execution.
- **Sequential execution**: Cases execute one at a time in sorted corpus order
  with no parallel worker pool.
- **Platform verification scope**: End-to-end benchmark execution and test
  suites have been verified on Linux; real Windows environments have not been
  verified. In `tests/test_benchmark.py`, the POSIX unreadable-directory
  enumeration test is conditionally skipped on Windows (`os.name == "nt"`, and
  under privileged `os.geteuid() == 0` runs), and the real platform timeout
  overflow test is conditionally skipped outside Linux
  (`sys.platform != "linux"`), so Windows-related coverage relies only on
  simulated behavior rather than live Windows verification.
- **Corpus not packaged for distribution**: `benchmarks/corpus/` is not included
  in wheel or sdist artifacts defined in `pyproject.toml`, and `pluvy.benchmark`
  is not exposed as a standalone console script entry point. Running
  `python -m pluvy.benchmark` from an installed distribution requires passing an
  available external `--corpus` directory, and running the repository corpus
  coverage tests (`tests/test_benchmark_corpus.py`, as well as repository-corpus
  smoke tests) requires a source repository checkout rather than an unpacked
  sdist.

## Contributing corpus cases

- **Single source of truth for coverage**: The evaluable diagnostic set is
  derived directly from analyzer registration via
  `pluvy.benchmark.corpus.registered_rules()` (`builtin_analyzers()`). Do not
  maintain a third, hard-coded diagnostic list in tests or scripts; update
  `benchmarks/corpus/` whenever a registered diagnostic is added or removed.
- **Repository pair convention vs. generic runner schema**: The runner's generic
  `case.json` schema allows arbitrary relative case directories, single-case or
  partial-pair subsets, multiple variants per diagnostic and any non-empty,
  non-whitespace-only `pair` value. Separately, the current repository corpus
  test suite (`tests/test_benchmark_corpus.py`) enforces **exactly one**
  `<diagnostic>/bad` and `<diagnostic>/good` pair per registered diagnostic,
  with `pair` equal to the diagnostic ID and `case_id` equal to
  `<diagnostic>/<kind>`, and each case containing `case.json`,
  `.pluvy/pluvy.json` and minimal selected source files. Adding multiple
  variants per diagnostic in the future (for example additional languages or
  variant subdirectories) requires extending `tests/test_benchmark_corpus.py`
  in lockstep rather than changing the runner schema.
- **Author ground truth from specifications, never from tool output**: Write
  `expected` by hand from the authoritative checker documentation
  ([Checker configuration](checker-configuration.md),
  [Shared engineering standards](engineering-standards.md#automated-gate) and
  [the checker reference index](../.agents/skills/pluvy/references/checkers.md))
  and the case's `.pluvy/pluvy.json`. Never record or copy current Pluvy output
  into `expected`.
- **Closed-world expectations**: Every `bad` case must declare its target
  diagnostic and every finding that should be emitted under its policy; every
  `good` case must declare `"expected": []`. Keep source snippets minimal so
  unrelated rules do not obscure the target behavior.
- **Structural corpus tests only**: `tests/test_benchmark_corpus.py` checks
  coverage against `registered_rules()`, exact `<diagnostic>/bad` and
  `<diagnostic>/good` pair layout, `case_id`/`pair` alignment with diagnostic
  IDs, strict `case.json` validation, target rule declaration on `bad` cases,
  empty `expected` on `good` cases, and reuses the production
  `CaseSources.validate()` seam for selected-source paths and in-bounds UTF-8
  line numbers. It does **not** enforce 100% detection or zero false positives.
- **Never hide real detection gaps**: False negatives (`missing`) and false
  positives (`unexpected`) produced by `python -m pluvy.benchmark` are
  measurements of checker behavior. Do not modify checkers or alter ground-truth
  `expected` entries to inflate metrics.
