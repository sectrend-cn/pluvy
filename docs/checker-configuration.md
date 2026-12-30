# Checker configuration

`.pluvy/pluvy.json` is the policy used when checking a target repository. It does
not modify application behavior or rewrite source. Error findings return exit code 1; warning-only results return 0;
invalid configuration and analysis failures return exit code 2.

Each repository commits its own policy at this default path. Start from
[the domain-oriented policy sample](../.agents/skills/pluvy/references/policy-sample.md),
a complete example organized by business domain and core object, or follow
[establishing a repository policy](getting-started.md#establishing-a-repository-policy)
to derive owners, dependency directions, object-model paths and placements from
the repository's business domains and core objects. The shorter
[`examples/.pluvy/pluvy.json`](../examples/.pluvy/pluvy.json) is a minimal syntax
illustration only: its owners follow technical layers, which is not the
recommended responsibility split. All selection and checker paths are relative to
the repository root, not `.pluvy/`.

Per-checker configuration examples are also bundled in the agent skill under
[the checker index](../.agents/skills/pluvy/references/checkers.md).

`--config` selects the policy path; it stays relative to `--root` in every mode and
must name a path inside the root. There is no automatic fallback to a root-level
policy file. Staged checks read that normalized path and any sibling
`external_semantics/*.json` profiles from the index, rejecting staged additions,
modifications or deletions to the policy file or `external_semantics/` directory
pending a full audit and review.

Checker settings belong under `checkers`; top-level checker settings are rejected.

The policy separates global file selection from checker options:

```json
{
  "version": 2,
  "include": ["src/*", "tests/*"],
  "exclude": [],
  "checkers": {
    "architecture.owner": {
      "owners": [
        {"name": "order aggregate", "paths": ["src/ordering/order.py", "src/ordering/order_state.py"]},
        {"name": "order pricing policy", "paths": ["src/ordering/pricing/*"]},
        {"name": "invoice settlement", "paths": ["src/billing/invoice.py", "src/billing/settlement.py"]},
        {"name": "verification", "paths": ["tests/*"]}
      ]
    },
    "architecture.import": {
      "boundaries": [
        {
          "name": "ordering does not depend on billing",
          "sources": ["src/ordering/*"],
          "forbidden_imports": [
            "billing",
            "billing.*",
            "src.billing",
            "src.billing.*",
            "src/billing/*"
          ]
        }
      ]
    },
    "architecture.object_model": {"paths": ["src/ordering/*", "src/billing/*"]},
    "architecture.dispatch": {"selectors": ["provider"]},
    "architecture.structure": {
      "placements": [
        {
          "name": "domain rule modules must live in one of the ordering or billing domain packages",
          "paths": ["src/*_rules.py", "src/*/rules.py"],
          "allowed_paths": ["src/ordering/*", "src/billing/*"]
        }
      ]
    },
    "function_size": {"lines": 40}
  }
}
```

This example checks supported source files under `src/` and `tests/`, gives each
core object its own owner instead of one owner per top-level directory, forbids the
`ordering` domain from importing `billing`, applies the object-model rule to the
configured domain packages, requires domain rule modules to live in one of those
domain packages, and checks dispatch on the configured `provider` field instead
of the default `language` and `rule_id` names. Other checkers retain their
defaults.

The object-model checker is enabled by default but its `paths` list defaults to an
empty list, which provides no facts to enforce: without configured paths the
check silently passes. Configure the core domain, service and extension
implementation paths rather than relying on the default, and use `exclude` to
narrow that same check. `owners`, `boundaries` and `placements` likewise enforce
nothing until configured.

The top-level `version` field is optional and defaults to `2` when omitted.
Validation is strict: `version` accepts only the JSON integer `2`; other
integers and non-integer values such as strings, floats or booleans fail
validation. An invalid policy is rejected before any check runs, printing
`Architecture gate error: ...` to stderr and exiting with status `2`. No
automatic migration exists; an older version is rejected rather than upgraded.

## Options by checker

Every checker supports a strict boolean `enabled`, defaulting to `true`. Omission
of a checker or an option preserves its default. Flags such as `"false"` or `0`
are errors. Unknown checker IDs and options are errors, including when a checker
is disabled. Each entry configures one logical checker. Some checker keys group
related diagnostics: `function_size` owns the five `size.*` IDs,
`test.integrity` owns `test.tautology` and `test.vacuous`, `flow.handling` owns
`flow.swallow` and `flow.fallback`, and `type.contract`
owns `type.nullable` and `type.union`. The run-level `test.deletion` owns its
single diagnostic outside analyzer registration. Every other checker name matches
its diagnostic ID. There is no need to write `enabled: true` or entries that contain
only default options.

| Checker ID | Additional options and defaults | What it checks |
| --- | --- | --- |
| `structure.guarded_projection` | `min_fields: 3` (integer, at least 2) | Repeated guarded field copies in every supported language |
| `function_size` | `lines: 50`, `statements: 50`, `complexity: 10`, `nesting: 3`, `parameters: 5` | All five function metrics |
| `test.integrity` | `paths`: 20 default test-file globs | Tautological assertions and tests without a meaningful assertion |
| `test.deletion` | `paths`: 20 default test-file globs, `snapshot_paths: ["*.snap", "__snapshots__/*", "*/__snapshots__/*"]`, `removed_assertions: 3` (integer, at least 0) | Removed test files, assertion erosion and changed snapshot paths in changed audits |
| `flow.handling` | `max_chain: 3` (positive integer) | Wide exception handlers without language-recognized failure propagation and long `??` chains whose defaults are all bare literals |
| `type.contract` | `max_members: 4`, `optional_fields: 3`, `null_defaults: 3` (positive integers) | Aggregated nullable declarations, bare nullish fallbacks and oversized unions in TypeScript and TSX |
| `type.annotation` | None | Broad or bare Python annotations |
| `type.signature` | None | Missing Python parameter/return annotations |
| `type.broad` | `encoding: {encoders: [], decoders: [], outputs: [], instance_outputs: []}` | Recognized broad type markers and JSON encoding outside proven output or permitted third-party inputs |
| `type.boundary` | None | Unconverted recognized third-party results and callback inputs |
| `unused.parameter` | None | Parameters without read usage |
| `unused.function` | None | Non-exported functions and methods without references |
| `unused.field` | None | Fields without reads, including write-only fields |
| `unused.return` | None | Non-failing warnings for discarded known return values |
| `type.assertion` | None | Unchecked type assertions and casts |
| `type.suppression` | None | Shared foreign suppression directives in every supported language, `NOSONAR`/`CHECKSTYLE:OFF`/`noinspection` only in Java, `#[allow]`/`#[expect]` (and `cfg_attr` applying them) only in Rust, plus malformed or unused [next-line exceptions](comment-suppressions.md) |
| `imports.wildcard` | None | Python wildcard imports |
| `architecture.owner` | `owners: []` | Exactly one responsibility owner when owners are configured |
| `architecture.structure` | `placements: []` | Selected source paths must match their configured owning locations |
| `architecture.import` | `boundaries: []` | Forbidden source-to-import dependencies |
| `architecture.dispatch` | `selectors: ["language", "rule_id"]` | Dispatch on the configured selector field names |
| `architecture.object_model` | `paths: []`, `exclude: []` | Non-underscore module-level functions in files matching `paths` and not matching `exclude` |

Metric maxima must be positive integers and are inclusive. Owners contain `name`
and `paths`. Boundaries contain `name`, `sources`, and `forbidden_imports`.
Ownership does not infer dependency permissions. All matching boundaries apply.
An empty owner list or boundary list provides no project-specific facts for that
check to enforce. `architecture.dispatch.selectors` must be non-empty, and
`architecture.object_model.paths` may be empty but then checks nothing.

The three `type.contract` maxima are also positive integers and inclusive: a
count equal to its limit passes, and only a greater count is reported.
`optional_fields` applies per object type or interface declaration,
`null_defaults` per innermost function body, and `max_members` per union
expression after `null` and `undefined` members are removed.

`flow.handling.max_chain` is also a positive integer and uses the same strict
`>`: a `??` chain with as many operators as the limit passes, and only a longer
chain is reported. A chain is reported only when every direct default is a bare
non-nullish literal; parenthesized, asserted and called defaults are not
literals, and a mixed chain stays silent.

`test.deletion.removed_assertions` is a non-negative integer using the same strict
`>`: an assertion count fall equal to the limit passes, and only a larger fall is
reported. Whole-file deletion is not subject to this threshold.

`architecture.dispatch.selectors` names the field names that identify dispatch.
It defaults to `["language", "rule_id"]`; a configured array replaces that
default as a whole instead of appending to it, must be non-empty, and every entry
must match `^[A-Za-z_$][A-Za-z0-9_$]*$`. Matching compares the text after the
last dot of the compared operand or `match`/`switch` subject (after the last
`::` or `.` in Rust) and is case-sensitive; parenthesized operands are unwrapped
symmetrically in every analyzer. Assertion calls exempt comparisons in their
arguments only when the call is a standalone statement whose direct parent is
an expression statement: Python `assert` statements and unittest `assert*`
methods including `self.assertTrue(...)`, Java `assert` statements and `assert*`
methods, JavaScript, TypeScript and TSX `assert*` calls and `expect(...)`
matcher chains such as `expect(...).toBe(...)` and `expect(...).not.toBe(...)`,
Go testify `assert.*`/`require.*` calls, and `assert`/`_assert`-prefixed
ordinary function calls in every supported grammar. A bare `expect(...)` call
without a matcher chain is not an assertion. When an assertion call's result
drives a branch or value—`if`/`return`/assignment/conditional expression—its
comparisons remain findings; Rust assertion macros form no comparison
candidates. Control flow in callbacks or branches and `match`/`switch` subjects
also remain findings, as do non-assertion comparisons in test files. To keep
Pluvy's own defaults and add a business field, write
`["language", "rule_id", "provider"]`. See
[its checker page](../.agents/skills/pluvy/references/checkers/architecture.dispatch.md).

`architecture.object_model` checks files that match `paths` and do not match
`exclude`. Both lists are repository-root-relative, default to empty and reuse
the same case-sensitive shell matching as the global selectors. An empty `paths`
list checks nothing, so an enabled checker without configured paths passes
silently; an empty `exclude` list narrows nothing. A Go repository can cover its
domain packages while skipping test files and the root entry point:

```json
{
  "checkers": {
    "architecture.object_model": {
      "paths": ["internal/*"],
      "exclude": ["*_test.go", "main.go"]
    }
  }
}
```

`*_test.go` matches at any depth, `main.go` matches only the repository-root
file, and `*main.go` would also match `domain.go`. See
[its checker page](../.agents/skills/pluvy/references/checkers/architecture.object_model.md).

Top-level `include` and `exclude` are the only global file selectors and stay
outside `checkers`. They use case-sensitive shell matching of root-relative
paths, with `*` spanning `/`. Architecture-specific paths, including
`architecture.object_model.exclude`, select where that one check applies; they
do not remove files from other checkers, and `object_model.exclude` is not a
global selector.

`test.integrity.paths` selects which files the test-integrity checker analyzes.
`test.deletion.paths` shares the same default and dialect for changed test files.
The default is `["test_*.py", "*/test_*.py", "*_test.py", "tests/*", "*/tests/*",
"*.test.js", "*.test.jsx", "*.test.ts", "*.test.tsx", "*.test.mjs", "*.test.cjs",
"*.test.mts", "*.test.cts", "*.spec.js", "*.spec.jsx", "*.spec.ts", "*.spec.tsx",
"*_test.go", "*Test.java", "*Tests.java"]`. The same `fnmatchcase` semantics
apply: matching is case-sensitive, `*` spans `/`, and `**` or brace alternation
have no special meaning. An empty list selects no files.

The schema covers 22 logical checkers, which produce 29 diagnostic IDs. Full
audits (`--all`) can also emit the run-level `policy.include` and
`policy.external_semantics` warnings, neither of which has a checker switch of
its own.
Full-audit liveness warnings also cover unmatched path patterns in
`architecture.owner`, `architecture.import`, `architecture.structure` and
`architecture.object_model`; architecture violations remain errors, only dead
path patterns warn, and warnings do not change the exit code. An unmatched
`third_party_modules` declaration similarly emits one non-blocking
`type.boundary` warning during `--all`, anchored at the policy file; an empty
list and `--base`/`--staged` runs stay silent. Matching uses each language
adapter's import classification, including Rust crate roots, and disabling
`type.boundary` also disables this warning. Unmatched project-custom external
semantic declarations emit one non-blocking `policy.external_semantics` warning
during `--all`, anchored at line 1 of the specific custom profile file, whenever
at least one supported non-`test.deletion` consumer rule for the declaration's
configured languages remains enabled (see
[External semantic profiles](#external-semantic-profiles)); declarations whose
only supported consumers are disabled or limited to `test.deletion`, built-in
profiles and `--base`/`--staged` runs stay silent. Language syntax,
region boundaries and a configuration example are documented in
[the guarded projection checker reference](../.agents/skills/pluvy/references/checkers/structure.guarded_projection.md).
Custom plugin settings continue
to belong to their typed plugin constructors; arbitrary custom checker names in
this JSON are rejected.

## Language coverage

Seven built-in analyzers cover six languages (including JSX and TSX syntax): Python (`.py`, `.pyi`), Go
(`.go`), Java (`.java`), JavaScript and JSX (`.js`, `.jsx`, `.mjs`, `.cjs`),
TypeScript (`.ts`, `.mts`, `.cts`), TSX (`.tsx`) and Rust (`.rs`). Every checker is enabled by
default for each selected file. `enabled: false` disables that checker for every
selected file: there is no `enabled` option scoped to one language or one file,
and the top-level `include` / `exclude` lists drop files from all checkers at
once, except that changed snapshot paths reported by the run-level
`test.deletion` gate follow the changed set instead (see [Run-level deletion
gate](#run-level-deletion-gate)).
Architecture `placements`, `boundaries` and object-model `paths`/`exclude` select
where that one architecture check applies rather than enabling or disabling it.
`owners` is not a scope selector: when it is configured and the checker is
enabled, every selected file must match exactly one owner. These scope rules are
described in [Options by checker](#options-by-checker).
Coverage differences therefore come only from the diagnostics an analyzer registers.

Java analysis uses the locked `tree-sitter-java` grammar and needs no JDK or build
step; Rust analysis uses the locked `tree-sitter-rust` grammar and needs no cargo or
rustc.

Every analyzer registers the same base set of 19 diagnostic IDs:

- Usage: `unused.parameter`, `unused.function`, `unused.field` and
  `unused.return`, which is always a warning and never fails the gate.
- Boundaries and directives: `type.boundary` and `type.suppression`.
- Function metrics: `size.lines`, `size.statements`, `size.complexity`,
  `size.nesting` and `size.parameters`, all configured through the single
  `function_size` checker.
- Architecture: `architecture.owner`, `architecture.structure`,
  `architecture.import`, `architecture.dispatch` and
  `architecture.object_model`.
- Structure: `structure.guarded_projection`.
- Testing: `test.tautology` and `test.vacuous`, both configured through the
  single `test.integrity` checker.

`test.deletion` is not part of that per-language set: no analyzer registers it,
and it is produced by the run-level deletion gate in `--base` and `--staged` mode.
`policy.include` and `policy.external_semantics` are not part of that set either:
both are run-level full-audit (`--all`) warnings with no checker switch.

The remaining nine diagnostic IDs are registered per language:

| Analyzer | Additional diagnostic IDs |
| --- | --- |
| Python | `type.annotation`, `type.signature`, `type.assertion`, `type.broad`, `imports.wildcard`, `flow.swallow` |
| Go | `type.broad` |
| Java | `type.assertion`, `type.broad`, `flow.swallow` |
| JavaScript and JSX | `type.broad`, `flow.swallow`, `flow.fallback` |
| TypeScript and TSX | `type.assertion`, `type.broad`, `type.nullable`, `type.union`, `flow.swallow`, `flow.fallback` |
| Rust | `type.assertion`, `type.broad` |

A registered diagnostic can only report for the analyzer that registered it:
`type.annotation`, `type.signature` and `imports.wildcard` appear in Python files
only, and `type.assertion` covers Python, Java, TypeScript, TSX and Rust but not Go
or JavaScript. Rust has no exception handlers, so it registers neither `flow.swallow`
nor `flow.fallback`.

`type.broad` recognizes different markers in each language, in addition to the
JSON encoding forms described in
[Serialization boundaries](serialization-boundaries.md):

| Language | `type.broad` markers |
| --- | --- |
| Python | `typing.Any`, `typing_extensions.Any` and `pydantic.JsonValue` references, plus internal `json.dumps`, `dump_json` and `model_dump_json` results |
| Go | `any` and empty interfaces, plus imported `encoding/json` `Marshal`/`MarshalIndent` results |
| Java | `java.lang.Object`, unbounded wildcards and recognized raw collections, plus recognized Gson/Jackson results |
| JavaScript and JSX | `JSON.stringify` results only; JavaScript has no type annotations to check |
| TypeScript and TSX | `any`, `unknown`, `object` and empty object types, plus `JSON.stringify` results |
| Rust | `dyn Any` (including `std::any::Any`/`core::any::Any`/`alloc::any::Any`) and `serde_json::Value` paths (including variant paths), plus recognized `serde_json` `to_string`/`to_string_pretty`/`to_vec`/`to_value` results |

Python broad annotation markers such as `Any` or `object` are reported by
`type.annotation`, and a `typing.Any` reference additionally triggers
`type.broad`, so one annotation can produce a finding from each checker.
Coverage of a diagnostic does not promise complete evidence for every construct:
resolution limits are described in
[Third-party boundaries and usage](serialization-boundaries.md#third-party-boundaries-and-usage) and
[Configuring encoding APIs](serialization-boundaries.md#configuring-encoding-apis).

## Run-level deletion gate

`test.deletion` is a run-level gate, not an analyzer registration. It activates
only for `--base` and `--staged`; `--all` does not run it. A deleted test file
reports one error; its message includes the baseline declaration and assertion
counts only when the baseline parses cleanly. When the baseline raises
`SyntaxFailure` or yields a recovered tree with syntax errors, the deletion is
still reported but those counts are unavailable. A surviving changed test file
is compared with its baseline: a missing declaration name in the multiset or an
assertion count fall greater than `removed_assertions` reports one error per
file. Only `SyntaxFailure` skips that comparison for a file. The built-in
tree-sitter parser warns on invalid syntax and returns a recovered tree; it
never raises `SyntaxFailure`, so the recovered tree still drives the erosion
comparison and the result may be inaccurate. When a syntax warning for a file
accompanies a `test.deletion` erosion finding for the same file, fix that
file's syntax errors and rerun. A changed path matching `snapshot_paths` reports
one warning per path. Snapshot warnings are path signals over the changed set;
global `include`/`exclude` do not filter them, so tighten `snapshot_paths` or
disable the checker instead. Exact 100% renames are excluded from both the
deletion and changed-path sets, so a partial rename still appears as a deletion.
For surviving test files, exact-name arrivals in changed or new files selected by
`test.deletion.paths` excuse removals only up to their net-new multiset count,
using direct name evidence alone; the moved declarations' baseline assertions are
excluded from erosion, while matches in unchanged files or outside those paths and
renames without an old-name arrival do not count. For nested declarations, each
moved assertion site is excluded from every baseline declaration that collected
it.

Next-line suppression is unavailable. A deleted file has no current snapshot, and
an erosion finding has no corresponding current defect node, so
`pluvy: ignore-next-line test.deletion` in a surviving file is an invalid
directive and produces `type.suppression`. Disable the checker with
`enabled: false` or tighten its globs when a reduction is intentional.

Deleted files are not analyzed inputs: `files` in a text or JSON report counts
only the current selected sources, while deletion findings are added from
baseline evidence. Every `test.deletion` finding is anchored at line 1, column 1
with `scope: "file"`. An unmerged `--staged` index and a baseline blob its
language cannot read as source text (non-UTF-8 content, except a Python source
with a PEP 263 `coding` declaration) fail closed with exit code 2.

## Disabling and shared execution

Set `enabled: false` to disable one checker across selected files. Text reports
list disabled checker names, and JSON reports include a `disabled_checkers` array.
For example, `"function_size": {"enabled": false}` disables all five function
metrics and is reported as `function_size`. Findings still use `size.lines`,
`size.statements`, `size.complexity`, `size.nesting`, and `size.parameters`.
The same source may still violate a different enabled checker. For example,
Python `typing.Any` can trigger both `type.annotation` and `type.broad`.

Fully disabled rule bundles are skipped. A bundle with enabled diagnostics may
still share traversal work across its checks; disabled diagnostics are filtered
individually. Errors and undeclared output from an executing bundle still fail
analysis. Disabling a checker does not permit broken plugin registration.

Parsing constructs the context used by enabled checks. Invalid syntax emits
warnings on stderr, including when `--format json` is selected, and checks
continue on the recovered tree. Parser warnings are recorded apart from findings
and never change defect counts or the exit status; they disclose that results may
be inaccurate. Every language uses a tree-sitter context. Rules consume the
available recovered syntax, while analyses requiring complete evidence may be
unavailable. For Java, recovered syntax produces warnings and still permits syntax
checks, while usage and boundary diagnostics require a complete parse. Parser
infrastructure and semantic preparation failures return exit 2. When every
diagnostic provided by an analyzer is disabled, parsing and bundle execution are
skipped.

`syntax.invalid` has been removed from the checker schema and rule declarations.
Remove any `checkers["syntax.invalid"]` entry from existing policies; it is now
rejected as an unknown checker. Parser warnings have no enable/disable option.

Changing enable flags is a policy change subject to the same full-audit and review
requirements as changing thresholds or boundaries. Staged-policy changes remain
blocked by the staged gate; unstaged options do not alter index-based checks.

## External semantic profiles

External framework and library contracts are modeled declaratively as JSON
profiles rather than hardcoded in language analyzers. Fourteen packaged built-in
profiles are enabled by default:

| Profile ID | Language | Built-in declarations |
| --- | --- | --- |
| `foreign-suppressions` | `python`, `go`, `java`, `javascript`, `typescript`, `tsx`, `rust` | `comment_suppression` (`channel: "comments"`): `noqa`, `pyright: ignore` (`whitespace: "around_colon"`), `mypy: ignore` (`whitespace: "around_colon"`), `eslint-disable` (`suffixes: ["-line", "-next-line"]`), `nolint`, `lint:ignore` |
| `gson` | `java` | `encoder_api`: `com.google.gson.Gson.toJson` (`argument_count: 1`); `decoder_api`: `com.google.gson.Gson.fromJson` |
| `jackson` | `java` | `encoder_api`: `com.fasterxml.jackson.databind.ObjectMapper.writeValueAsString`, `writeValueAsBytes`; `decoder_api`: `readValue`, `readTree` |
| `java-static-analysis` | `java` | `annotation_suppression`: `SuppressFBWarnings` (`evidence: "simple_name"`); `comment_suppression` (`case_sensitive: false`, `channel: "disabled_types"`): `NOSONAR`, `CHECKSTYLE: OFF` (`whitespace: "around_colon"`), `noinspection` |
| `jest` | `javascript`, `typescript`, `tsx` | `test_call_declaration`: `it`, `test`; `expectation_api`: `expect` (`equality_matchers`: `toBe`, `toEqual`, `toStrictEqual`; `always_true_matchers`: `toBeDefined`, `toBeTruthy`; `negated_throw_matchers`: `toThrow`; `snapshot_matchers`: `toMatchInlineSnapshot`, `toMatchSnapshot`) |
| `junit` | `java` | `test_annotation`: `Test` (`evidence: "simple_name"`) |
| `junit4` | `java` | `assertion_api`: `org.junit.Assert`, `junit.framework.TestCase` (`argument_count: 3`, `message_position: "first"`) |
| `junit5` | `java` | `sibling_method_reference`: `org.junit.jupiter.params.provider.MethodSource` (`argument: "value"`, `default_to_annotated_name: true`, `target: "sibling_method"`); `assertion_api`: `org.junit.jupiter.api.Assertions` (`argument_count: 3`, `message_position: "last"`); `test_annotation`: `org.junit.jupiter.params.ParameterizedTest`, `org.junit.jupiter.api.RepeatedTest`, `org.junit.jupiter.api.TestFactory`, `org.junit.jupiter.api.TestTemplate` (`evidence: "resolved"`) |
| `k8s-apimachinery` | `go` | `field_consumer`: `k8s.io/apimachinery/pkg/runtime.DefaultUnstructuredConverter.ToUnstructured` (`consumption: "json"`) |
| `pydantic` | `python` | `member_encoder`: `dump_json`, `model_dump_json`; `erased_type`: `pydantic.JsonValue` (`qualified_name`), `JsonValue` (`terminal_name`), `BaseModel` (`terminal_name`) |
| `pytest` | `python` | `test_decorator_exclusion`: `pytest.fixture` (`evidence: "simple_name"`); `raises_api`: `pytest.raises` (`evidence: "member_name"`) |
| `rust-test-attributes` | `rust` | `test_attribute`: `test` (`evidence: "suffix"`) |
| `serde-json` | `rust` | `encoder_api`: `serde_json::{to_string, to_string_pretty, to_vec, to_value}`; `decoder_api`: `serde_json::{from_str, from_slice, from_value, from_reader}`; `erased_type`: `serde_json::Value` (alias `serde_json::value::Value`) |
| `typing-extensions` | `python` | `erased_type`: `typing_extensions.Any` (`qualified_name`); `type_parameter_factory`: `typing_extensions.TypeVar`; `type_assertion_api`: `typing_extensions.cast` |

Language core and standard-library semantics remain in the language adapters.
Disabling a built-in profile does not affect entries explicitly configured by
the user under `checkers["type.broad"].encoding`, and enabling any built-in or
custom profile never implicitly expands `third_party_modules`.

The disk policy file (`pluvy.json`, whose `version` remains `2`) accepts only
`external_semantics.disable_builtin_profiles` to opt out of complete built-in
profiles by ID:

```json
{
  "version": 2,
  "external_semantics": {
    "disable_builtin_profiles": ["junit5", "gson"]
  }
}
```

Unknown built-in profile IDs fail validation with exit code 2. Inline `profiles`
in `pluvy.json` are rejected (`extra="forbid"`); project-custom profiles always
live as standalone JSON files in a sibling directory next to the policy file:
`<policy_dir>/external_semantics/<profile-id>.json` (default
`.pluvy/external_semantics/<profile-id>.json`; for `--config custom/policy.json`,
`custom/external_semantics/<profile-id>.json`; for `--config policy.json`,
`external_semantics/<profile-id>.json`).

Custom profile files share the exact schema of built-in profiles. Declarations
contain only names, fixed ASCII literals, booleans and closed enums—user-supplied
regular expressions, tree-sitter query DSLs, scripts and callbacks are rejected.
Every entry in `declarations` must specify the required discriminator field
`kind`, selecting one of seventeen declaration primitives:

| `kind` | Fields | Conflict semantic key (per language) |
| --- | --- | --- |
| `sibling_method_reference` | `annotation` (qualified `.`-separated name), `argument` (non-empty string), `default_to_annotated_name` (boolean, default `false`), `target` (`"sibling_method"`) | `(kind, annotation)` |
| `field_consumer` | `call` (qualified `.` or `::` API name), `consumption` (`"json"`) | `(kind, call)` |
| `encoder_api` | `call` (qualified API name), `argument_count` (optional non-negative integer or `null`, default `null`), `result_shape` (`"single"` default across all 7 languages, or `"payload_error"` for Go `(payload, error)` encoders only) | `(kind, call)` |
| `member_encoder` | `member_name` (identifier matching `^[A-Za-z_$][A-Za-z0-9_$]*$`; weak-evidence mode matching only the explicit terminal member name at the call site) | `(kind, member_name)` |
| `decoder_api` | `call` (qualified API name) | `(kind, call)` |
| `erased_type` | `name`, `evidence` (`"qualified_name"` default or `"terminal_name"`), `aliases` (tuple of qualified API names, default `[]`; `"qualified_name"` requires a qualified `name` and unique `aliases` not repeating `name`, whereas `"terminal_name"` requires a valid identifier `name` and empty `aliases`) | `(kind, evidence, spelling)` for `name` and each entry in `aliases` (canonical `name` and `aliases` share one compiled declaration and liveness key) |
| `type_parameter_factory` | `call` (qualified API name) | `(kind, call)` |
| `type_assertion_api` | `call` (qualified API name) | `(kind, call)` |
| `test_annotation` | `annotation` (`.`-separated identifier segments), `evidence` (`"resolved"` default, requiring ≥2 segments, or `"simple_name"`, matching the terminal segment) | `(kind, evidence, annotation)` (`simple_name` normalized to terminal segment) |
| `test_decorator_exclusion` | `decorator` (`.`-separated identifier segments), `evidence` (`"simple_name"`, default `"simple_name"`, matching decorator base name including call forms) | `(kind, evidence, terminal(decorator))` |
| `test_call_declaration` | `call` (identifier `MemberName`), `evidence` (`"global"`, default `"global"`, matching bare global callees with a valid callback) | `(kind, evidence, call)` |
| `test_attribute` | `path` (`::`-separated identifier segments), `evidence` (`"path"` default for exact normalized path or `"suffix"` for `:: + path` suffix; never matches bare core `#[test]`) | `(kind, evidence, path)` |
| `assertion_api` | `owner` (qualified API name), `evidence` (`"resolved"` default), `argument_count` (integer `3`, default `3`), `message_position` (`"first"` or `"last"`) | `(kind, owner)` |
| `raises_api` | `call` (one or more `.`/`::`-separated segments), `evidence` (`"member_name"` default, matching bare or terminal member calls) | `(kind, evidence, terminal(call))` |
| `expectation_api` | `factory` (`MemberName`), `factory_evidence` (`"global"` default), `matcher_evidence` (`"member_name"` default), `equality_matchers`, `always_true_matchers`, `negated_throw_matchers`, `snapshot_matchers` (tuples of `MemberName`, each default `[]`; names must be unique within and across all four tuples; unlisted chain matchers remain ordinary behavioral assertions) | `(kind, factory)` |
| `comment_suppression` | `marker` (non-empty ASCII literal allowing `[A-Za-z0-9_@:-]` and single spaces with fixed word/token boundaries, no regex metacharacters), `evidence` (`"token"` default), `case_sensitive` (boolean, default `true`), `whitespace` (`"exact"` default or `"around_colon"`), `suffixes` (unique non-empty `[A-Za-z0-9-]+` literals, default `[]`), `channel` (`"comments"` default or `"disabled_types"`) | `(kind, normalized_marker)` (colon whitespace normalized and casefolded; intentionally omits `channel` so one language cannot declare the same marker on both channels) |
| `annotation_suppression` | `annotation` (`.`-separated identifier segments), `evidence` (`"resolved"` default, requiring ≥2 segments, or `"simple_name"`, matching the terminal segment) | `(kind, evidence, annotation)` (`simple_name` normalized to terminal segment) |

```json
{
  "schema_version": 1,
  "id": "company-testing",
  "languages": ["java"],
  "declarations": [
    {
      "kind": "sibling_method_reference",
      "annotation": "com.example.testing.DataProvider",
      "argument": "source",
      "default_to_annotated_name": false,
      "target": "sibling_method"
    }
  ]
}
```

Validation is strict and fail-closed (exit code 2):

- The `external_semantics/` directory must be a single flat level of regular
  UTF-8 `.json` files: nested subdirectories, symlinks (on the directory, its
  ancestors or entries), non-regular files and non-`.json` entries are rejected.
- Each filename `<profile-id>.json` must match its `id` field
  (`^[a-z][a-z0-9-]*$`). `schema_version` must be the JSON integer `1`,
  `languages` must be non-empty with unique language identifiers, and
  `declarations` must be non-empty.
- Duplicate custom profile IDs, custom IDs colliding with an enabled built-in
  profile (disable the built-in in `disable_builtin_profiles` first to replace
  it) and conflicting declarations sharing the same per-language conflict
  semantic key across active profiles are rejected.
- Every active declaration is validated against each target language's declared
  capability matrix before source discovery or parsing across every execution
  entry point (`cli.main()`, `AnalyzerRegistry.analyze()`,
  `AnalyzerRegistry.analyze_sources()` and `TestDeletionGate.evaluate()`),
  including when no files are selected or the consuming checker is disabled.
  Unsupported `(language, kind, variant)` combinations fail closed with exit
  code 2 and report `origin`, `profile`, `index`, `language`, `kind`, `variant`
  and the rejection reason in `Architecture gate error: External semantic capability failure (...)`.

Supported `(kind, variant)` capabilities by built-in language and consumer rule:

| `kind` | Supported variants | Built-in languages | Consumer rules |
| --- | --- | --- | --- |
| `sibling_method_reference` | `sibling_method` | Java | `unused.function` |
| `field_consumer` | `json` | Go | `unused.field` |
| `encoder_api` | `single` | All 7 (`python`, `go`, `java`, `javascript`, `typescript`, `tsx`, `rust`) | `type.broad` |
| `encoder_api` | `payload_error` | Go | `type.broad` |
| `member_encoder` | `default` | All 7 | `type.broad` |
| `decoder_api` | `default` | All 7 | `type.broad` |
| `erased_type` | `qualified_name` | Python (`type.annotation`, `type.broad`, `type.boundary`), Rust (`type.broad`, `type.boundary`) | Listed per language |
| `erased_type` | `terminal_name` | Python | `type.annotation`, `type.boundary` |
| `type_parameter_factory` | `default` | Python | `unused.return` |
| `type_assertion_api` | `default` | Python | `type.assertion` |
| `test_annotation` | `resolved`, `simple_name` | Java | `test.tautology`, `test.vacuous`, `test.deletion` |
| `test_decorator_exclusion` | `simple_name` | Python | `test.tautology`, `test.vacuous`, `test.deletion` |
| `test_call_declaration` | `global` | JavaScript, TypeScript, TSX | `test.tautology`, `test.vacuous`, `test.deletion` |
| `test_attribute` | `path`, `suffix` | Rust | `test.tautology`, `test.vacuous`, `test.deletion` |
| `assertion_api` | `resolved+first`, `resolved+last` | Java | `test.tautology`, `test.vacuous`, `test.deletion` |
| `raises_api` | `member_name` | Python | `test.tautology`, `test.vacuous`, `test.deletion` |
| `expectation_api` | `global+member_name` | JavaScript, TypeScript, TSX | `test.tautology`, `test.vacuous`, `test.deletion` |
| `comment_suppression` | `token` × (`exact` \| `around_colon`) × (`comments` \| `disabled_types`) | All 7 | `type.suppression` |
| `annotation_suppression` | `resolved`, `simple_name` | Java | `type.suppression` |

In `--staged` mode, pluvy reads both `pluvy.json` and `external_semantics/*.json`
exclusively from the Git index (unstaged working-tree edits or new files do not
affect `--staged`) and rejects any staged addition, modification or deletion of
the policy file, the `external_semantics` path itself or any entry under
`external_semantics/` with exit code 2 until reviewed with `--all`.

During `--all`, each project-custom declaration that matches no selected source
syntax emits one non-blocking `policy.external_semantics` warning (exit code 0),
anchored at line 1, column 1 of that custom profile file, in the form
`external semantic declaration <kind> '<identity>' in profile '<profile-id>' matches no selected source syntax`
(where `<identity>` is `annotation` for `sibling_method_reference`,
`test_annotation` and `annotation_suppression`; `member_name` for
`member_encoder`; `name` for `erased_type`; `decorator` for
`test_decorator_exclusion`; `path` for `test_attribute`; `owner` for
`assertion_api`; `factory` for `expectation_api`; `marker` for
`comment_suppression`; and `call` for the remaining seven primitives). Built-in
profiles never emit `policy.external_semantics` warnings, and `--base`/`--staged`
runs stay silent. Because `--all` does not run `test.deletion`, liveness
computes each project declaration's union of supported consumers across its
declared languages, removes `test.deletion`, and removes all rules disabled by
`policy.checkers`; if no active consumer rule remains, the declaration is
skipped without emitting a dead-declaration warning. Liveness recording follows
each primitive's semantic evidence:

- Imports, profile loading and same-named syntax lacking the language's required
  evidence never record a match.
- `sibling_method_reference`, `field_consumer`, `encoder_api`, `member_encoder`,
  `erased_type` and `type_assertion_api` record a match whenever selected source
  syntax satisfies the language's matching rules—even if the resulting finding
  is exempted by an output/boundary rule or suppressed by a next-line comment.
- `decoder_api` records a match only when an already-recognized encoded value
  actually flows into that decoder call; a standalone decoder call with no
  tracked encoded input does not count as a match.
- `type_parameter_factory` records a match only when the factory actually proves
  a non-unresolved generic callback result relationship.
- `test_annotation` records a match when an annotated method becomes a
  recognized test declaration; `test_decorator_exclusion` records when the
  decorator excludes a `test_*` function; `test_call_declaration` records when a
  bare global call with a valid callback becomes a test declaration.
- `test_attribute` records a match whenever an external attribute path matches a
  Rust function item—including when it coexists with core `#[test]` (the test
  declaration is not duplicated, and bare `#[test]` never triggers
  `evidence: "suffix"`).
- `assertion_api` records a match when a call site resolves its owner to the
  declared API; `raises_api` records when a call produces a raises assertion
  inside a test declaration; `expectation_api` records whenever any matcher call
  on a matching factory chain generates a matcher assertion (including matchers
  outside the four specialized matcher tuples).
- `comment_suppression` records a match when a comment on its declared `channel`
  matches the literal marker, and `annotation_suppression` records when an
  annotation node matches—even when a finding is exempted by a boundary or
  suppressed by an approved next-line comment.

## Source structure

`architecture.structure` enforces declared source-placement conventions. A file
matching a placement's `paths` must also match at least one of its
`allowed_paths`. Each matching placement is enforced independently; an unrelated
placement does not affect the file. Patterns use the existing case-sensitive
shell matching, where `*` can span directory separators. Paths are repository
relative and pass through the same global include/exclude selection as other
checks. The checker defaults to enabled with an empty `placements` list.

For example, this repository requires language rule modules — `*_rules.py`
modules and each language's `rules.py` — to live with the language plugins:

```json
"architecture.structure": {
  "placements": [{
    "name": "language rule modules belong with language plugins",
    "paths": ["src/pluvy/*_rules.py", "src/pluvy/languages/*/rules.py"],
    "allowed_paths": ["src/pluvy/languages/*"]
  }]
}
```

`src/pluvy/python_rules.py` fails this constraint even if another policy
assigns it a valid owner. `src/pluvy/languages/python/rules.py` passes:
the `src/pluvy/languages/*/rules.py` pattern covers that path. Application
composition in `plugins/builtins.py` imports `PythonTypeRule`,
`PythonSignatureRule` and `PythonImportRule` from this module:
the language owner covers that path, and existing dependency restrictions and
object-model checks apply to it.

Placement, ownership and import restrictions have independent enable flags.
Placement diagnostics report the source path at line 1, name the constraint and
list the allowed locations. All built-in languages use the same structural
check. Changed modes apply it only to selected source files; staged checks use
index paths and index policy, including when the working tree has moved a file.
The gate never moves files itself.

This is explicit convention enforcement. It does not infer a file's domain from
its name, detect every misplaced class, or prove that a shared abstraction has
real consumers. Those remain source-structure review obligations. The configured
`*_rules.py` convention covers this project's language rule modules; other
projects should declare their own domain-specific placements.

Third-party boundary declarations (`third_party_modules`), cross-file usage
resolution, built-in serializer rules and `checkers["type.broad"].encoding`
options (`encoders`, `decoders`, `outputs` and `instance_outputs`) are
documented in [Boundaries, usage and serialization](serialization-boundaries.md).
