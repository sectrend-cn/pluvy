# Shared analysis capabilities

Shared analyses consumed by rules registered under the
[language and rule architecture](plugin-architecture.md): alias and output
flow, guarded projections, changed-scope filtering, the run-level deletion gate
and the known limits of Rust name resolution.

## Shared alias and output analysis

`semantics/aliases.py` owns stable callable/module alias resolution and constructor
provenance. `NameSyntax` supplies transparent grammar expressions, imported-name
identity and recognized built-ins. Resolution uses the canonical semantic index;
cycles, shadowing and multiple assignments do not become guessed destinations.
For Python type markers, `languages/python/import_aliases.py` resolves `typing`
and `ast` import aliases in the scope visible at each reference site rather than
a single module-wide table.

`semantics/flow.py` owns single-assignment carrier and container forwarding. Its
`Destinations` protocol classifies a use as permitted, rejected or requiring further
traversal. Both third-party boundary evidence and serialization checks use this
same algorithm. An internal use cannot be hidden by another permitted output use.

`semantics/failure.py` owns the separate `builtin.failure` policy bundle, which
reports swallowed wide captures and coalescing chains that hide failures behind
literal defaults. It shares no traversal or evidence with `semantics/flow.py`,
whose carrier forwarding serves encoding output proof.

`EncodingRule` consumes `EncodingSyntax`, which defines `member_encoder` for
receiver-agnostic member recognition and also identifies qualified encoders,
decoders, argument consumers and actual output APIs. `GrammarEncoding` provides
the default `member_encoder` implementation backed by its `member_encoders` set.
A structural `EncodingSyntax` implementation that does not inherit
`GrammarEncoding` must define `member_encoder` itself; registration does not
validate protocol members, and a missing definition fails closed during analysis
with an `AnalysisError` such as
`Rule bundle … failed: '…' object has no attribute 'member_encoder'`. The
`argument` capability on `EncodingSyntax` returns the canonical `ParameterSlot`
for a payload;
this lets shared semantics enforce configured positional/keyword output
selectors without reading grammar fields.
`BroadTypeOptions.encoding` owns validated additive encoder, decoder and output
API declarations, including the restricted `*.member` encoder form. Explicit
decoder evidence wins over configured output matches. A decoder rejection takes precedence
over a configured library-input exemption. Grammar/API interpretation lives in
`languages/`; shared semantic code imports no concrete language or grammar and
contains no language-name dispatch.

Application composition supplies Python, Go, Java, Rust and JavaScript adapters. Their
type-rule objects receive an `EncodingRule` through their constructor
and retain ownership of their combined `type.broad` diagnostics; JavaScript
registers that rule directly. This keeps diagnostic ownership unique. Custom
construction of `PythonTypeRule`, `GoTypeRule`, `JavaTypeRule`, `RustTypeRule` or
`TypeScriptTypeRule` must supply the encoding rule explicitly. They reuse the
session's existing context and boundary index. Both boundary and encoding
analysis retain cross-file project linking (`ProjectUsage.link()`) for active
semantic languages even when no enabled consumer requests usage evidence: in
that case the session omits only usage-specific preparation (`ProjectUsage.prepare()`,
`evidence()` aggregation and `usage_evidence` attachment), leaving cross-file
boundary and converter resolution intact. During session preparation,
`analysis/configured_module_usage.py` also collects per-declared-module
`third_party_modules` match evidence through each language adapter's import
classification for full-audit liveness warnings.

Current serializer adapters cover Python `json.dumps` plus pydantic
`dump_json`/`model_dump_json` member names, JavaScript/TypeScript/TSX
`JSON.stringify`, imported Go JSON Marshal/MarshalIndent, selected imported
Gson/Jackson Java serializers and Rust `serde_json` `to_string`/`to_string_pretty`/
`to_vec`/`to_value` paths (spelled through `use` aliases or directly). Exact scoped
instance outputs are available in Python, Go, Java, JavaScript, TypeScript and TSX;
Rust does not recognize instance outputs. Java interprets invocation nodes and functional-interface fields; Go supplies
the proven first payload binding of a byte/error result; Rust spells qualified
paths through `RustPathNames` and recognizes `println!`/`print!`/`eprintln!`/
`eprint!` arguments, receiver-proven `std::io::stdout()`/`stderr()` and
`Result`-unwrapped `std::fs::File::create(...)` `write_all`/`write` calls, and
`std::fs::write` payloads as terminal outputs without treating arbitrary `Write`
calls, memory buffers, containers or derived values as outputs. Shared flow
checks that binding's every read and leaves sibling error results independent.
Exact supported signatures and conservative limits are documented in
[Serialization boundaries](serialization-boundaries.md#source-owned-instance-output-callbacks).

## Shared guarded projection analysis

`GuardedProjectionRule` consumes the language-owned `ProjectionSyntax` capability
and existing session semantic index. `semantics/projection/` owns checker options,
binding identity, candidate evidence and consecutive-region clustering.
`languages/projection_syntax.py` shares the grammar operations, and each language
supplies its predicate and construction interpretation through `ProjectionSyntax`.
On each `GuardedProjectionRule.check(context)` call, the rule calls
`self.syntax.for_file(index)` once to obtain a read-only, single-file
`ProjectionSyntax` view for `ProjectionMatcher` and discards it when that file's
check completes—for example, `JavaScriptProjection.for_file(index)` returns a
`JavaScriptProjectionEvidence` indexing the snapshot's hoisted `var`
declarations by name and enclosing function/root owner id, whereas stateless
adapters inheriting `GrammarProjection` automatically inherit the default
`for_file(index)` returning `self`. A structural `ProjectionSyntax`
implementation that does not inherit `GrammarProjection` must define
`for_file(index)` itself; registration does not validate `ProjectionSyntax`
protocol members, so a missing definition fails closed during analysis with an
`AnalysisError`.
Language code cannot import the projection rule implementation; shared matching
imports no language implementation and selects no language identity. Built-in
composition requires this diagnostic for Python, Go, Java, JS, TS, TSX and Rust, and a
new language must supply equivalent adapters and behavioral tests before claiming
coverage. Exact syntax coverage and conservative limits are documented in
[the guarded projection checker reference](../.agents/skills/pluvy/references/checkers/structure.guarded_projection.md).

## Changed-scope capability

`Source.changed_lines` is `None` for a full audit and a concrete frozen set for
changed snapshots, including deletion anchors. For tracked changed files,
`snapshots.py` computes `changed_lines` through batched zero-context `git diff`
invocations (`--no-ext-diff --no-textconv --no-renames --diff-filter=ACMT
--src-prefix=a/ --dst-prefix=b/ --text --no-color --unified=0`) chunked into
byte-bounded literal pathspec batches (`:(literal)<path>`), excluding deletions
with `--diff-filter=ACMT` so removed baseline files under a matching pathspec
never enter the current changed view; untracked files in `--base` mode retain
`changed_lines=None`. In `--staged` mode, `cli.py` protects the staged policy
contract by enumerating all staged changed paths without pathspecs via
`git diff --cached --name-only --no-renames -z` and checking exact UTF-8 byte
membership of the normalized POSIX policy path (`Path(path).as_posix()`) in the
NUL-delimited output, rejecting staged policy edits regardless of pathspec
characters, environment variables or renames. Built-in analyzers receive a
`ScopeSyntax` adapter through `TypedAnalyzer.scopes`
(Rust registers `RustScopes` in `languages/rust/change_scopes.py`, overriding
`definition` and `header_end` for direct items inside `impl`/`trait`/inline `mod`
bodies; see
[Rust name-resolution known limits](#rust-name-resolution-known-limits)
limit 12). The shared `AffectedScopes`
consumer expands edits using grammar-owned definition extents and class headers,
then filters emitted diagnostics. It never truncates the parsed snapshot or
semantic evidence. Rules declare file-level obligations with `Finding.scope="file"`;
the default is `"line"`. Ownership and placement use file scope, without rule-ID
dispatch in the shared filter.
Custom `TypedAnalyzer` compositions must supply this capability for changed-scope
runs; missing capability fails visibly instead of silently claiming scoped checks.
Full-source library calls remain compatible with the default `Source` constructor.

## Run-level deletion gate

`TestDeletionGate` in `semantics/testing/gate.py` is a run-level execution shape,
not a `RuleBundle`. It consumes the baseline evidence ports supplied by the CLI
and the narrow `BaselineParsing` protocol, whose `TestBinding` pairs a
`ContextParser` with the same `TestSyntax` used by `TestIntegrityRule` (which
attributes each `test.tautology` assertion site to the nearest enclosing
declaration that recognizes it while keeping full assertion counts per
declaration). The gate
itself imports no snapshot, language or plugin module: reading baseline blobs
belongs to `snapshots.py`, and parser/syntax assembly belongs to application
composition.

`plugins/builtins.py` exposes `builtin_deletion_gate()`, which composes
`TestDeletionGate(builtin_registry())`. `builtin_registry()` iterates
`builtin_languages()`, pairs each plugin's parser with its matching `TestSyntax`
into a `TestBinding`, and registers it alongside the analyzer via
`AnalyzerRegistry.register(analyzer, test_binding)`; TypeScript and TSX reuse
`JavaScriptTestSyntax`, and Rust binds `RustTestSyntax`, whose candidates are
`#[test]` (and `*::test`) functions whose file matches the shared test paths (the
default globs cover `tests/*` and `*/tests/*`, so inline `#[cfg(test)] mod tests`
modules under `src/` are not checked by `test.integrity` or `test.deletion` unless
those source paths are added to `paths`). `AnalyzerRegistry` structurally
implements `BaselineParsing` via `binding_for(language)`, with no private
parallel bindings container, so a custom `AnalyzerRegistry` passed to
`main(..., analyzers=...)` participates directly in the deletion gate. When a
selected deleted, modified, added or untracked test path matching
`test.deletion.paths` belongs to a language without a registered `TestBinding`,
the gate emits a fixed unavailable diagnostic (`rule="test.deletion"`,
`severity="error"`, `scope="file"`, `line=1`, `column=1`), causing the CLI to
exit with code 1; path filtering and disabling the checker (`enabled: false`)
still take precedence. The gate is not registered by any analyzer, so
`AnalysisProfile.required_rules` does not apply to it; this is a deliberate,
documented exception for run-level checks. Its single diagnostic remains part of
the policy switch, and `enabled: false` skips the gate.

`cli.py` invokes the gate only for `--base` and `--staged`, creating one
`AnalysisSession` shared across `AnalyzerRegistry.analyze_sources()` and the
registry-backed `TestDeletionGate(analyzers, session=session)`. It
reads changed paths, asks `candidates()` for current changed test sources that
match `test.deletion.paths` and have a registered `TestBinding` so baseline
blobs are read only for languages with bindings, collects deleted-file
baselines, then merges the returned findings with analyzer findings under the
same sort key. Selected changed, added, untracked or deleted test targets
without a `TestBinding` enter the explicit unavailable diagnostic rather than
being skipped silently. For each current changed test snapshot with a binding,
`TestDeletionGate` obtains its `TreeContext` through the shared session rather
than reparsing it—so a current snapshot with syntax errors is neither reparsed
nor reported with duplicate syntax warnings—while baseline and deleted snapshots
are parsed independently outside the session cache. Across the changed set, the
gate pairs removed baseline declarations with net-new exact-name declarations in
other changed or new candidate test files as moves and deducts moved baseline
assertion sites from every declaration that collected them.
`--all` never activates the gate.
Deleted files are not analyzed inputs, so report `files` counts current selected
sources only; deletion findings are file-scoped and anchored at line 1, column 1.
Infrastructure failures such as an unmerged staged index or a baseline blob its
language cannot read as source text fail closed through the existing CLI error path.

## Rust name-resolution known limits

Twelve known Rust name-resolution, macro and changed-scope limits apply
(user-visible entries are also summarized in the skill checker index and on
affected checker pages):

1. **Single-file analysis and keyword-rooted paths.** Each `.rs` file is
   analyzed independently: out-of-line modules (`mod child;`,
   `#[path = "..."] mod name;`), cross-file `crate::…` paths, `pub use`
   re-exports, glob imports (`use m::*;`), `extern crate self as name;` and
   leading `::` absolute paths are not followed across files, and non-keyword
   external crate imports never link to sibling local `.rs` files. Only
   keyword-rooted paths (`crate::`, `self::`, `super::`) descending through
   inline `mod` declarations in the same file resolve to their target
   declaration; unconfirmed keyword-rooted paths place their final segment in
   `ModuleUses.unresolved` (keeping same-named declarations reachable). Leading
   `::`-prefixed paths do not receive that exemption (false-positive limit for
   `::api::work()` under `extern crate self as api;`). Bare calls imported via a
   glob resolve lexically innermost-scope-first rather than entering
   `ModuleUses.unresolved`: if an enclosing module declares a same-named private
   function nearer than the glob's source, the call binds to the nearer item
   (false positive on the glob source, false negative on the nearer item; an
   explicit `use` resolves accurately, and unused siblings across multiple
   modules declaring `pub fn hidden` are not reported).
2. **Files declaring an out-of-line module.** Whenever a file contains
   `mod child;`, private functions and methods declared at file root or inside
   inline `mod`/`impl`/`trait` bodies, as well as all `struct` and `union`
   fields (including `pub`), are not reported. Nested functions and named
   closures inside function bodies remain candidates.
3. **Conditional compilation is not evaluated.** Every `#[cfg(…)]` and
   `#[cfg_attr(…)]` item (including `#[cfg(any())]`, `#[cfg(test)]` and feature
   predicates) is treated as enabled, and nested
   `#[cfg_attr(..., cfg_attr(...))]` attributes are not expanded recursively.
   When `cfg`-gated same-named items coexist in one container, keyword-rooted
   paths bind to the **first** declaration in source order (which can shift
   `unused.function` or `unused.return` findings).
4. **Type aliases and unconfirmed type paths are not followed.** Parameter or
   return annotations written with a local `type` alias, a `use … as` rename, or
   a qualified path not confirmed to a directly declared type (`struct`, `enum`,
   `union`, `trait`) through this file's inline `mod` declarations (including
   re-exported terminals or terminals matched only by a same-named
   `fn`/`const`/`static`/`mod`) provide no type evidence (`None`): member reads
   stay unresolved by member name rather than mis-binding (and qualified or
   renamed `serde_json::Value` callback parameters do not report `type.boundary`,
   while `type.broad` still reports them). `Self` resolves to the `impl` type
   only for bare `Self` and reference forms (`&Self`, `&mut Self`, `&'a Self`,
   `&&Self`), leaving wrapped forms such as `Option<&Self>` as written.
5. **Member reads with unknown receiver type.** When a receiver's type cannot be
   determined (generics, trait objects, pattern bindings, or `.name`/`::name`
   tokens inside macro arguments), the member name is treated as read across
   Rust files only and **never affects files in other languages**.
6. **Same-scope value and type collisions.** Within one scope, a function shares
   a single symbol slot with a same-named `mod`, type, `extern crate` or
   type-only `use` (later overwrites earlier); raw identifiers `r#p` and `p` are
   distinct names; and block-local type items (`struct`, `enum`, `trait`,
   `union`, `mod`) plus associated `const` items still participate in bare-name
   lookup.
7. **Macros.** Macro bodies are not expanded. `macro_rules!` definition bodies
   are skipped completely by read collection (so fields or functions referenced
   only inside a definition body can still be reported), whereas `.name` and
   `::name` tokens inside macro invocation arguments contribute unresolved
   member reads under limit 5. For any macro invocation, inline `{name}`
   captures and named format width/precision parameters (`{v:width$}`,
   `{v:.decimals$}`, skipping `}` fill before alignment) count as reads of the
   visible value binding without subtracting explicit `name = …` arguments
   (under-reporting an unused `p` in `println!("{p}", p = 7)`); on the
   serialization side, named width/precision parameters are not captures and
   `}`-fill skipping is not enabled. Format and print macros (`println!`,
   `print!`, `eprintln!`, `eprint!`, `format!`, `format_args!`) are matched
   solely by final path segment without modeling `macro_rules!` shadowing (their
   `name = …` labels are not counted as reads). Macro names—bare or qualified at
   any depth—stay in the macro namespace at every path segment and never count
   as value reads, unresolved member reads, call targets or
   `ModuleUses.unresolved`, while reads inside macro arguments stay unaffected.
8. **Assertion macro recognition.** `assert!`, `assert_eq!`, `assert_ne!`,
   `debug_assert!`, `debug_assert_eq!` and `debug_assert_ne!` are recognized by
   final path segment (`std::` and `core::` prefixes match as well); locally
   redefined macros with those names are not distinguished. Mirrored-operand
   detection classifies call operands at the token level so an operand that is
   exactly one call expression is not treated as mirrored.
9. **`unused.return` scope.** Discarded-result warnings inspect only the written
   return annotation (or proven value body) without modeling `async`,
   `#[must_use]` or type-alias targets: discarding an unannotated `async fn`
   `Future` or unannotated `#[must_use]` result is not reported, whereas a unit
   return written through a type alias (`type U = (); fn f() -> U`) still warns.
10. **Callable spellings and alias depth.** Parenthesized `transmute` calls
    (`(std::mem::transmute)(x)`) are not matched by `type.assertion` (which
    requires a direct identifier or path callee), whereas path spelling unwraps
    parentheses for serialization checks. Separately, value alias chains
    exceeding the 64-step path-spelling budget (counting each syntax unwrap and
    alias hop) yield no resolved path spelling, so path-based `type.broad` and
    `type.assertion` findings stop reporting once the budget is exhausted.
11. **Extreme syntax nesting.** Deeply nested expressions or blocks (roughly
    300+ levels) exceed the interpreter recursion limit and fail the run with
    exit code 2. This limit is shared across all seven built-in analyzers.
12. **Changed-mode diagnostic scope (`--base` / `--staged`).** Every direct item
    declared inside an `impl`, `trait` or inline `mod` body (excluding comments
    and outer attributes—including methods, functions, associated
    `const`/`type`, `static`, multi-line `use` and `struct` declarations) is an
    independent incremental unit; editing a block header (through its opening
    `{` line and trailing comment) selects the whole block; editing only an
    outer attribute line (such as `#[test]` or `#[repr(C)]`) or standalone
    doc-comment line above an item does not select the item (use `--all` or edit
    the item itself); top-level items outside those blocks follow the shared
    root-statement and header rules.

Offline verification and corpus boundaries: Pluvy runs offline on tree-sitter
grammars without invoking `rustc`, `cargo` or external crate registries; real
third-party crate corpora are analyzed offline against static source snapshots,
and fixtures referencing external crates or unstable syntax cannot be compiled
standalone.
