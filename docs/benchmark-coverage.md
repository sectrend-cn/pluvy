# Benchmark coverage

Current corpus coverage and scope limitations of the benchmark described in
[Benchmark evaluation](benchmark.md), whose corpus contract is in
[Benchmark corpus](benchmark-corpus.md).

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
