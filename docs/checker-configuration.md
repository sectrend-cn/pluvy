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

`--config` selects the policy path; by default it is `.pluvy/pluvy.json`
resolved relative to `--root`. In `--all` mode only, `--config` also accepts an
absolute path to a read-only policy file outside `--root` (still rejecting `..`
path segments), disclosed as `Policy: <path> (read-only input).` in text output
and `"external_policy": "<path>"` in JSON output. `--staged` and `--base`
require a reviewed path inside `--root` and reject absolute paths and `..`.
There is no automatic fallback to a root-level policy file. Staged checks read
that exact path from the index and reject staged policy changes pending a full
audit and review.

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

## Options by checker

Switch resolution follows three ordered layers from lowest to highest precedence:

1. **Top-level `preset`**: `"all"` (default, preserves each registered checker's
   default—`true` for every built-in checker) or `"minimal"` (enables only
   `architecture.import`, `architecture.owner`, `architecture.structure`,
   `architecture.object_model` and `imports.wildcard`). Writing options for a
   checker without an explicit `enabled` field does not enable it.
2. **Explicit `enabled` under `checkers`**: every checker supports a strict
   boolean `enabled` (`true` or `false`). Omitting `enabled` leaves the preset
   baseline in place; flags such as `"false"` or `0` are errors.
3. **Top-level `overrides`**: an ordered list of switch blocks applied in
   written order (later blocks win). Each block accepts `enable` (list of
   checker IDs), `disable` (list of checker IDs), optional `languages` (list of
   registered language identifiers), and optional `paths` (list of root-relative
   globs matching with `fnmatchcase`, where `*` spans `/`). An override only
   flips switches (never thresholds) and can re-enable a globally disabled
   checker for specific paths or languages. Omitting `languages` or `paths`
   matches all languages or all paths respectively.

Validation fails closed (exit code 2) on empty entries, an override block with
neither `enable` nor `disable`, a checker listed in both `enable` and `disable`
in the same block, unknown checker IDs (including when disabled or inside
`overrides`), invalid language identifiers (each must satisfy
`str.isidentifier()`), and language filters not matching a registered analyzer
(checked before reading sources and on public analyzer entry points).

When writing a `Policy` programmatically while preserving `preset` semantics,
use `policy.model_dump_json(by_alias=True)` (or `model_dump(mode="json",
by_alias=True)`) without requiring `exclude_unset=True`: JSON-mode
serialization omits implicit `enabled` switches while preserving explicit
`true`/`false`, and JSON-mode output should be read back with
`Policy.model_validate_json()`. Python-mode `model_dump()` does not omit
implicit `enabled`, so re-validating that full dictionary as a `Policy` (via
`model_validate()` or manual `json.dumps` to disk) turns defaults into explicit
switches and does not preserve `preset: "minimal"`.

Unknown options are errors, including when a checker is disabled. Each entry
configures one logical checker. Some checker keys group related diagnostics:
`function_size` owns the five `size.*` IDs, `test.integrity` owns
`test.tautology` and `test.vacuous`, `flow.handling` owns `flow.swallow` and
`flow.fallback`, and `type.contract` owns `type.nullable` and `type.union`. The
run-level `test.deletion` owns its single diagnostic outside analyzer
registration. Every other checker name matches its diagnostic ID. Under the
default `all` preset there is no need to write `enabled: true` or entries that
contain only default options.

| Checker ID | Additional options and defaults | What it checks |
| --- | --- | --- |
| `structure.guarded_projection` | `min_fields: 3` (integer, at least 2) | Repeated guarded field copies in every supported language |
| `function_size` | `lines: 50`, `statements: 50`, `complexity: 10`, `nesting: 3`, `parameters: 5` | All five function metrics |
| `test.integrity` | `paths`: 20 default test-file globs | Tautological assertions and tests without a meaningful assertion |
| `test.deletion` | `paths`: 20 default test-file globs, `snapshot_paths: ["*.snap", "__snapshots__/*", "*/__snapshots__/*"]`, `removed_assertions: 3` (integer, at least 0), `severity: "error"` (`"error"` or `"warning"`) | Removed test files, assertion erosion and changed snapshot paths in changed audits |
| `flow.handling` | `max_chain: 3` (positive integer) | Swallowed exception handlers and long `??` chains whose defaults are all bare literals |
| `type.contract` | `max_members: 4`, `optional_fields: 3`, `null_defaults: 3` (positive integers) | Aggregated nullable declarations, bare nullish fallbacks and oversized unions in TypeScript and TSX |
| `type.annotation` | None | Broad or bare Python annotations |
| `type.signature` | None | Missing Python parameter/return annotations |
| `type.broad` | `encoding: {encoders: [], decoders: [], outputs: [], instance_outputs: []}` | Recognized broad type markers and JSON encoding outside proven output or permitted third-party inputs |
| `type.boundary` | None | Unconverted recognized third-party results and callback inputs |
| `unused.parameter` | None | Parameters without read usage |
| `unused.function` | None | Non-exported functions and methods without references |
| `unused.field` | None | Fields without reads, including write-only fields (Go exported struct fields are exempt) |
| `unused.return` | None | Non-failing warnings for discarded known return values |
| `type.assertion` | None | Unchecked type assertions and casts |
| `type.suppression` | `external_directives: []` | Shared foreign suppression directives not allowlisted in `external_directives`, `NOSONAR`/`CHECKSTYLE:OFF`/`noinspection` only in Java, `#[allow]`/`#[expect]` (and `cfg_attr` applying them) only in Rust, Python `no_type_check` markers, plus malformed or unused [next-line exceptions](comment-suppressions.md) |
| `imports.wildcard` | None | Python wildcard imports |
| `architecture.owner` | `owners: []` | Exactly one responsibility owner when owners are configured |
| `architecture.structure` | `placements: []` | Selected source paths must match their configured owning locations |
| `architecture.import` | `boundaries: []` | Forbidden source-to-import dependencies |
| `architecture.dispatch` | `selectors: ["language", "rule_id"]` | Dispatch on the configured selector field names |
| `architecture.object_model` | `paths: []`, `exclude: []` | Exported (uppercase-initial) package-level functions in Go, and non-underscore module-level functions in other supported languages, in files matching `paths` and not matching `exclude` |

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
`test.deletion.severity` selects `"error"` (default) or `"warning"` for deleted
test files and assertion erosion; `"warning"` keeps the finding in reports
without failing the gate, while changed snapshot paths are always `"warning"`.

`type.suppression.external_directives` is an optional allowlist of shared
external-tool suppression directives (default `[]`). Leaving it empty preserves
the default behavior unchanged, reporting one finding at the start of any
comment containing a recognized foreign directive. Entries are normalized by
trimming and collapsing internal whitespace to a single space, matched
case-sensitively and exactly against each recognized shared directive
(`type: ignore`, `noqa`, `pyright: ignore`, `mypy: ignore`, `@ts-ignore`,
`@ts-nocheck`, `@ts-expect-error`, `eslint-disable`,
`eslint-disable-next-line`, `eslint-disable-line`, `nolint`, `lint:ignore`).
Empty or whitespace-only entries fail configuration validation. When
`external_directives` is non-empty, each disallowed directive in a comment is
reported at its own start line and column (including across multi-line block
comments), so a comment mixing allowed and disallowed directives still fails.
`pluvy:` directives are unaffected (existing behavior: a `pluvy:` candidate
comment skips external-directive scanning), and writing language-owned markers
(Java `NOSONAR`/`CHECKSTYLE:OFF`/`noinspection`/`@SuppressWarnings`/`@SuppressFBWarnings`,
Rust `#[allow]`/`#[expect]`, Python `no_type_check`) into `external_directives`
is accepted if non-blank but has no exempting effect.

`architecture.dispatch.selectors` names the field names that identify dispatch.
It defaults to `["language", "rule_id"]`; a configured array replaces that
default as a whole instead of appending to it, must be non-empty, and every entry
must match `^[A-Za-z_$][A-Za-z0-9_$]*$`. Matching compares the text after the
last dot of the compared operand or `match`/`switch` subject and is
case-sensitive. To keep Pluvy's own defaults and add a business field, write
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

The schema covers 22 logical checkers, which produce 29 built-in diagnostic IDs.
Language syntax, region boundaries and a configuration example are documented in
[the guarded projection checker reference](../.agents/skills/pluvy/references/checkers/structure.guarded_projection.md).
Custom plugin settings continue
to belong to their typed plugin constructors; arbitrary custom checker names in
this JSON are rejected.

## Language coverage

Seven built-in analyzers cover six languages (including JSX and TSX syntax): Python (`.py`, `.pyi`), Go
(`.go`), Java (`.java`), JavaScript and JSX (`.js`, `.jsx`, `.mjs`, `.cjs`),
TypeScript (`.ts`, `.mts`, `.cts`), TSX (`.tsx`) and Rust (`.rs`). Under the
default `all` preset every built-in checker is enabled for each selected file;
`preset: "minimal"` starts with only `architecture.import`, `architecture.owner`,
`architecture.structure`, `architecture.object_model` and `imports.wildcard`.
`enabled: false` disables a checker globally unless a later `overrides` block
re-enables it for matching `languages` or `paths`, and `overrides` can enable
or disable any registered checker per language or path. Top-level `include` /
`exclude` lists drop files from all checkers at once, except that changed
snapshot paths reported by the run-level `test.deletion` gate follow the
changed set instead (see [Run-level deletion gate](#run-level-deletion-gate)).
Architecture `placements`, `boundaries` and object-model `paths`/`exclude` select
where that one architecture check applies rather than enabling or disabling it.
`owners` is not a scope selector: when it is configured and the checker is
enabled, every selected file must match exactly one owner. These scope rules are
described in [Options by checker](#options-by-checker).
Beyond policy selection, coverage differences come from the diagnostics an
analyzer registers.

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

Python broad markers in type positions interpreted by `type.annotation`
(parameter, return and variable annotations, the payload type `T` of
`Annotated[T, ...]`, `Optional[Any]`, `dict[str, Any]`, and subscripted broad
bases such as `Any[int]`) are reported only by `type.annotation` and are not
duplicated as `type.broad`. `Annotated` runtime metadata (arguments after the
payload type) and `Literal[...]` arguments are not deduplicated merely for
appearing inside an annotation subtree, and references outside annotations
(such as type-alias assignments, `cast` arguments, `return` values or defaults)
remain reported by `type.broad`; `type.assertion` is unchanged.
Coverage of a diagnostic does not promise complete evidence for every construct:
resolution limits are described in
[Third-party boundaries and usage](serialization-boundaries.md#third-party-boundaries-and-usage) and
[Configuring encoding APIs](serialization-boundaries.md#configuring-encoding-apis).

## Run-level deletion gate

`test.deletion` is a run-level gate, not an analyzer registration. It activates
only for `--base` and `--staged`; `--all` does not run it. A deleted test file
reports one finding (severity `"error"` by default, or `"warning"` when
`severity: "warning"` is configured) with its baseline declaration and assertion
counts. A surviving changed test file is compared with its baseline: a missing
declaration name in the multiset or an assertion count fall greater than
`removed_assertions` reports one finding per file at the configured `severity`.
A changed path matching `snapshot_paths` always reports one warning per path.
Snapshot warnings are path signals over the changed set; global
`include`/`exclude` do not filter them, so tighten `snapshot_paths` or disable the
checker instead. Exact 100% renames are excluded from both the deletion and
changed-path sets, so a partial rename still appears as a deletion.

Next-line suppression is unavailable. A deleted file has no current snapshot, and
an erosion finding has no corresponding current defect node, so
`pluvy: ignore-next-line test.deletion` in a surviving file is an invalid
directive and produces `type.suppression`. Disable the checker with
`enabled: false` (or an override) or tighten its globs when a reduction is
intentional. When `test.deletion` is disabled across every possible scope (no
override can enable it), the CLI skips Git diff and baseline reads; a path- or
language-filtered disable does not guarantee avoiding baseline reads, so a
deleted baseline blob its language cannot read as source text still fails
closed with exit code 2.

Deleted files are not analyzed inputs: `files` in a text or JSON report counts
only the current selected sources, while deletion findings are added from
baseline evidence. Every `test.deletion` finding is anchored at line 1, column 1
with `scope: "file"`. An unmerged `--staged` index and a baseline blob its
language cannot read as source text (non-UTF-8 content, except a Python source
with a PEP 263 `coding` declaration) fail closed with exit code 2.

## Disabling and shared execution

Use `preset`, explicit `enabled: false`, or `overrides` to disable checkers
globally or for specific languages and paths. Text reports list disabled
checker names, and JSON reports include a `disabled_checkers` array. A checker
is disclosed as disabled only when it is disabled everywhere, disabled on every
audited source, and produced no finding in that run—so a report never lists a
checker in `disabled_checkers` while also emitting one of its findings (for
example, from a path- or language-scoped override or a run-level `test.deletion`
finding). For example, `"function_size": {"enabled": false}` (with no enabling
override) disables all five function metrics and is reported as `function_size`.
Findings still use `size.lines`, `size.statements`, `size.complexity`,
`size.nesting`, and `size.parameters`.
The same source may still violate a different enabled checker—for example, a
Python `cast(Any, raw)` call triggers `type.assertion` on the cast and
`type.broad` on the non-annotation `Any` argument.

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

Changing `preset`, `overrides` or `enabled` flags is a policy change subject to
the same full-audit and review requirements as changing thresholds or boundaries.
Staged-policy changes remain blocked by the staged gate; unstaged options do not
alter index-based checks.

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
composition in `plugins/builtins.py` imports `PythonTypeRule` from this module:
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
