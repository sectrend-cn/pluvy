# Benchmark corpus

The corpus contract and contribution rules for the benchmark described in
[Benchmark evaluation](benchmark.md). Current coverage is listed in
[Benchmark coverage](benchmark-coverage.md).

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
| `mode` | `"all" \| "base"` | Optional; defaults to `"all"`. `"all"` audits the case directory with `--all`. `"base"` declares a [change case](#change-cases) audited with `--base HEAD`. |
| `pair` | `str` | Non-empty, non-whitespace-only identifier grouping related positive and negative cases (for example `"imports.wildcard"`). Preserved in reports; the loader allows running a single case or subset without requiring both halves of a pair to be present. |
| `expected` | `list[ExpectedFinding]` | Required array. Must be empty (`[]`) when `kind` is `"good"`, and must contain at least one entry when `kind` is `"bad"`. Repeated identical `(path, line, rule, severity)` match keys are allowed and scored as a multiset (each entry is matched independently one-for-one against observed findings). |

Each `ExpectedFinding` element in `expected` accepts only:

| Field | Type | Constraints |
| --- | --- | --- |
| `path` | `str` | Normalized relative POSIX path to an existing file inside the case directory that is selected by the case's `.pluvy/pluvy.json` and the CLI analyzer registry (`pluvy.engine.registry()` + `pluvy.snapshots.selected()`). Absolute paths, backslashes (`\`), `.` or `..` segments, redundant slashes (`//`), trailing slashes, missing files and unselected files (such as `case.json` or excluded/unsupported files) are rejected as corpus errors. Two exceptions apply: a policy-file warning label in `POLICY_WARNING_RULES` (full-audit cases only) uses `.pluvy/pluvy.json` with `severity` `"warning"`; a run-level `test.deletion` label in a change case follows the deletion gate's own path globs, so its path may exist only in `before/` (see [Change cases](#change-cases)). |
| `line` | `int` | One-based line number (`>= 1`) within the UTF-8 source file's LF (`\n`) line bounds (canonically read via `pluvy.snapshots.read_disk()`), matching diagnostic coordinates: empty files have `0` lines, non-empty content without a trailing LF counts as the last line, a trailing LF does not create an extra blank line, and separators such as `U+2028`, `U+2029` or `U+0085` do not increase the diagnostic line count. Unreadable or non-UTF-8 source files and `expected` lines beyond the LF line bounds fail before execution with `CorpusError`. |
| `rule` | `str` | Non-empty diagnostic ID registered on Pluvy's built-in analyzers (`builtin_analyzers()`), a run-level diagnostic of the deletion gate (`run_level_rules()`, currently `test.deletion`) in change cases only, or a policy-file warning in `POLICY_WARNING_RULES` (currently `policy.include`, `architecture.owner`, `architecture.import`, `architecture.structure` and `architecture.object_model`) in `"all"` cases only, requiring `path` to be `.pluvy/pluvy.json` and `severity` to be `"warning"`; the warning is anchored at `line` `1`, so a label on another line is accepted by the loader but does not match. Unknown IDs, checker group keys that are not diagnostic IDs (such as `function_size`) and `test.deletion` in an `"all"` case are rejected. |
| `severity` | `"error" \| "warning"` | Optional; defaults to `"error"`. Policy-file warning labels require `"warning"`. |

### Change cases

A case with `"mode": "base"` replays one change instead of auditing a single
snapshot. Its directory holds two complete minimal projects:

```text
benchmarks/corpus/test.deletion/bad/
  case.json
  before/            committed baseline
    .pluvy/pluvy.json
    tests/test_kept.py
    tests/test_sample.py
  after/             working tree audited against the baseline
    .pluvy/pluvy.json
    tests/test_kept.py
```

- Both `before/` and `after/` are required, and `after/.pluvy/pluvy.json` is the
  audited policy. A missing tree or policy fails loading with `CorpusError`.
- The case `root` reported by `corpus_cases()` is `after/`; `baseline` is
  `before/`. Full-audit cases keep `baseline` as `null`.
- Analyzer labels address selected files in `after/`, exactly as in full-audit
  cases. Run-level labels (`test.deletion`) follow the gate's own path globs
  rather than file selection, so their `path` may exist only in `before/` (a
  deleted file). The label line is bounded by the tree that holds the file,
  `after/` first.
- At run time, `before/` is copied into a temporary directory, committed in a
  fresh Git repository, and the working tree is replaced by `after/`. Pluvy then
  runs with `--base HEAD` against that repository, and the directory is removed.
  The corpus is never modified.
- Every Git command and the Pluvy child process run with inherited `GIT_*`
  variables removed, `GIT_CONFIG_GLOBAL` set to the null device,
  `GIT_CONFIG_NOSYSTEM=1` and a fixed author, committer and date, so user hooks,
  signing, rename settings or a hook-provided `GIT_DIR` cannot change results.
- A Git failure or timeout while replaying the baseline is an execution error
  for that case (`complete: false`), never a clean pass.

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

## Contributing corpus cases

- **Single source of truth for coverage**: The evaluable diagnostic set is
  derived directly from analyzer registration, the deletion gate and policy-file
  warning rules via `pluvy.benchmark.corpus.evaluable_rules()`
  (`builtin_analyzers()`, `builtin_deletion_gate()` and
  `POLICY_WARNING_RULES`). Do not
  maintain a third, hard-coded diagnostic list in tests or scripts; update
  `benchmarks/corpus/` whenever an evaluable diagnostic is added or removed.
- **Repository pair convention vs. generic runner schema**: The runner's generic
  `case.json` schema allows arbitrary relative case directories, single-case or
  partial-pair subsets, multiple variants per diagnostic and any non-empty,
  non-whitespace-only `pair` value. Separately, the current repository corpus
  test suite (`tests/test_benchmark_corpus.py`) enforces **exactly one**
  `<diagnostic>/bad` and `<diagnostic>/good` pair per evaluable diagnostic,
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
  coverage against `evaluable_rules()`, that run-level diagnostics use change
  cases with `before/` and `after/` trees, exact `<diagnostic>/bad` and
  `<diagnostic>/good` pair layout, `case_id`/`pair` alignment with diagnostic
  IDs, strict `case.json` validation, target rule declaration on `bad` cases,
  empty `expected` on `good` cases, and reuses the production
  `CaseSources.validate()` seam for selected-source paths and in-bounds UTF-8
  line numbers. It does **not** enforce 100% detection or zero false positives.
- **Never hide real detection gaps**: False negatives (`missing`) and false
  positives (`unexpected`) produced by `python -m pluvy.benchmark` are
  measurements of checker behavior. Do not modify checkers or alter ground-truth
  `expected` entries to inflate metrics.
