# Language and rule architecture

The architecture uses a common tree-sitter context, independently
registered languages and rules, typed grammar capabilities, and application-owned
required coverage. This document records the current architecture and its
compatibility behavior.

## Ownership and interfaces

| Boundary | Owner and contract |
| --- | --- |
| Language identity | `LanguageDefinition` declares an open identity, suffixes and the `SourceEncoding` that turns stored bytes into snapshot UTF-8; required rules belong to an application profile |
| Parsing | `ContextParser` produces `TreeContext` backed by a concrete tree-sitter `Tree`; `.root` exposes its root `Node` |
| Grammar interpretation | Language adapters implement the consuming domain's narrow syntax protocols |
| Rule behavior | `RuleBundle` consumes `TreeContext` and declares identity, API version, diagnostic IDs and `RuleRequirements` |
| Checker configuration | Owner-local typed fragments declare schemas and identities; `policy.models.Checkers` explicitly composes them |
| Application policy | `AnalysisProfile` specifies required diagnostic coverage and explicitly unavailable optional analysis |
| Composition | `plugins/builtins.py` connects language adapters, shared rules and language-specific checks |
| Execution | `TypedAnalyzer` validates its composition, checks session policy compatibility, uses the session's parse and runs enabled bundles |
| Session lifetime | `AnalysisSession` owns exact snapshot parsing, reusable semantic evidence, optional `RunTimings` and session-scoped adapter instances created by `for_session()` within one execution |
| Switch resolution | `CheckerSelection` (`policy/selection.py`) is the single authoritative switch resolver across `preset`, explicit `enabled` flags and ordered `overrides` |
| Registration | Language discovery and rule ownership are registered separately; `AnalyzerRegistry` validates composed analyzers and policy language filters |

Checker configuration and its compatibility contract are described in
[Checker-owned registration](#checker-owned-registration).

Required capabilities are explicit. A rule that consumes semantic evidence
requires it through `RuleRequirements`; metrics and architecture rules receive
their grammar contracts through typed construction. Registration and execution
validate availability without inspecting rule identities or concrete rule classes.
Validation runs before enable flags can skip analysis, and rules added after
analyzer construction cannot bypass capability checks.

All language-specific node interpretation stays with language adapters or specific
language rules. Shared algorithms retain concrete domain contracts and tree nodes;
there are no generic payload dictionaries, casts or secondary Python ASTs.
Python annotations and forward annotation expressions are handled with its
registered tree-sitter grammar. Parser warnings disclose recovery limitations;
infrastructure and required capability failures remain analysis errors.

Package placement follows behavior ownership. Shared rules sit with the policy
that executes them: metrics in `metrics/`, dependency checks in `architecture/`,
and usage and boundary checks in `semantics/`. Language-specific rules live beside
the grammar they interpret, and there is no root-level catch-all rule package.
Language plugins do not assemble analyzers or select shared rule sets, and shared
analysis and rules do not import concrete language plugins. Application
composition imports concrete languages and rules, binds them through typed
construction and dispatches on no language identity; the CLI and snapshot
infrastructure stay outside domain analysis. Snapshot identity includes content
and grammar, so staged and working-tree sources never share stale evidence.
Conflicting contents for one semantic module within one execution are rejected
explicitly, sessions reject a different policy (comparing both Pydantic value
equality and effective `disabled_everywhere()` switches so two value-equal
policies with different explicit switches cannot share a session), and a
selected source snapshot takes precedence over a reference with the same
language and path.

`ObjectDesignRule` (`architecture/design.py`) delegates module-function
publicity to the narrow `PublicFunctionSyntax` protocol
(`architecture/design_contracts.py`), defaulting to `UnderscoreVisibility` while
Go composition binds `GoDesignVisibility` (`languages/go/syntax.py`, exported
uppercase-initial package-level functions) through `_Capabilities.visibility` in
`plugins/builtins.py`. Neither `ObjectDesignRule` nor `ArchitectureRule` checks
`.enabled` internally; `CheckerSelection` supplies per-source disabled rules
uniformly to `BundleRegistry.run` (bundle skip and per-finding filtering) and
`TypedAnalyzer._findings`.

Java is registered through the same composition. Its grammar interpretation
and type policy live in `languages/java/`; shared engines never import that
package. `BindingSyntax.inherited_types` returns `tuple[Node, ...]` so a language
can expose multiple independent inheritance clauses. Custom semantic adapters
must return an empty tuple when there are no bases. Java's checked scope and
resolution limits follow the shared per-checker coverage in
[checker configuration](checker-configuration.md).

Rust follows the same composition under `languages/rust/`. Its semantic adapter
analyzes each `.rs` file independently (`package()` returns the file path,
`module_names` uses the extension-stripped file path, `import_target()` links
only keyword-rooted imports to file-level declarations in the same file rather
than linking non-keyword external crate imports to a sibling local `.rs` file,
and `interop_group()` returns `"rust"`, isolating Rust from other languages'
unresolved member reads, module names, same-package lookups and
parameter-property auxiliary indexing). Within a single file, it attaches only
directly declared inherent methods to an `impl` type, resolves `self` receivers
and associated functions (including `Self::new()`) against that `impl` type, and
replaces `Self` only when an annotation spells bare `Self` or a reference form
such as `&Self`, `&mut Self` or `&'a Self` (wrapped forms such as `Wrap<Self>`
and `Option<&Self>` keep their outer type as written). It
binds pattern introducers (`let`, `for`, `while`, `loop`, `if let`, `match`
arms, closures) as lexical declarations through the shared `sequential_scope`,
`scope_exterior` and `hoisted` hooks: same-scope `let`, `if let`, `while let`,
`let`-`else`, `let` chains with binding leaves, and `match` arms whose guard
contains a `let` condition open sequential scope regions visible only to
subsequent siblings and guarded branches (with `captured_pattern` bindings such
as `let y @ Some(x) = d else { return; };` entering the same region and plain
`let` initializers staying in the enclosing scope); `scope_exterior` places
`for` iterables, the first `let` value of an `if let`/`while let` chain, `if`
`else` branches and item name nodes (`fn`, `struct`, `enum`, `trait`, `union`,
`mod`) in the enclosing scope before the node's own bindings so `crate::h` and
aliases resolve to the function symbol rather than a same-named parameter; and
`hoisted` keeps inner items visible across the block (see
[`unused.parameter`](../.agents/skills/pluvy/references/checkers/unused.parameter.md)).
It treats `const_item`/`static_item` in any scope as non-fields, and counts
fields of `#[derive]` items (including single-level
`#[cfg_attr(..., derive(...))]`), fields whose declared type's final path segment
is `PhantomData`, and non-wildcard struct pattern bindings as read.

Single-file name resolution resolves only keyword-rooted paths (`crate::`,
`self::`, `super::`) whose intermediate segments descend through inline `mod`
declarations in the same file, plus `use` aliases rooted at those paths.
Unconfirmed keyword-rooted paths fall back to `ModuleUses.unresolved` (keeping
same-named declarations reachable), and unconfirmed type annotations withhold
type evidence (`None`) so member reads stay unresolved rather than mis-binding
to a same-named local type. In lexical lookup (`_visible_binding`), value
bindings and `use` aliases compete innermost scope first up to the innermost
`mod` boundary, with visible `let` bindings outranking hoisted items and `use`
aliases, while type-only items (`struct` with braces, `type`, `enum`, `trait`,
`union`, `mod`), `extern crate`, type-only `use` aliases and `impl`/`trait`
associated `fn` declarations stay out of value resolution (`binds_value=False`).
Conditional compilation (`#[cfg]`) is not evaluated and macro bodies remain
untyped token trees; exact resolution boundaries and conservative fallbacks are
recorded in
[Rust name-resolution known limits](analysis-capabilities.md#rust-name-resolution-known-limits).

Session-scoped adapter instances are created through `for_session()`.
`AnalysisSession` caches one session-scoped instance per composed adapter
instance by object identity (holding the composed instance so dataclass-derived
adapters work without custom equality handling), calling `for_session()` once
per composed adapter per session.

`GoSemanticSyntax.for_session()` returns a fresh per-session instance that
caches interpreted import tables (`_import_specs_by_root`) and package clauses
(`_package_clauses_by_root`) keyed by `context.root.id`, together with a
session-scoped `GoFieldEvidence` (`languages/go/consumed_fields.py`).
`GoValueOrigins` reads imports on demand through `index.syntax.imports(index.context)`
instead of eagerly parsing every peer snapshot's imports, and `ProjectUsage`
computes same-package groups once during construction. During `ProjectUsage.evidence()`,
`GoFieldEvidence` proves the prepared Go snapshots once with one shared
`(scope.node.id, mode)` `visited` expansion set across all snapshots owned by
that session's syntax instance, records only each snapshot's own traversal
reads, releases `visited` when the proof finishes, and retains the per-snapshot
contributions bound by object identity (`is`) to the `snapshot_indexes` mapping
instance published by `ProjectUsage.prepare()`. Re-preparing a session publishes
a new `snapshot_indexes` mapping and triggers a fresh proof; this relies on the
published mapping not being mutated in place. Individual snapshot contributions
depend on traversal order, while the project-wide union and reported findings
remain unchanged.

Inside `SemanticIndex`, outermost `resolve(node)` and `value_scope(value)` calls
open a private `_ResolutionQuery` instance that memoizes symbol and value-scope
answers (including unresolved `None` results) keyed by `(root.id, node.id)` and
clears `_resolution_query` in a `finally` block. When resolution forwards across
snapshots to another owning `SemanticIndex`, the caller saves and restores the
owner's active `_resolution_query` around the call so cross-snapshot recursion
reuses the same query without leaking state. No global, module-level or
persistent cache is kept across calls, `refresh()` passes or sessions.

Measured verification on this caching design: a 13-segment member chain across
Java, Go and Python dropped from 8,191 to 13 `member_parts` calls in a single
`resolve`, and a synthetic 80 / 160 / 320-file Go benchmark dropped from
1.53s / 3.62s / 11.14s to 1.34s / 2.39s / 4.01s with unchanged findings (apart
from intentional exported-field exemptions). A real 331-file repository and the
reported 45s runtime issue were not reproduced or verified.

`RustSemanticSyntax.for_session()` returns a
fresh instance per `AnalysisSession` whose `ModuleUses`, `ImportEvidence`,
renamed/aliased type-name (`_renamed`) and expanded `use`/declaration
(`_expanded`) caches are plain dictionaries keyed by snapshot root
(`context.root.id`) and released with the session, while the composition-time
instance holds no per-snapshot evidence. Semantic alias target lookup reuses
`ImportEvidence.aliases`, and lexical binding competition
(`bindings._visible_binding`) receives the session's `ImportEvidence.values`
instead of re-expanding `use` declarations directly. `_expand_use` is held only
by `languages/rust/imports.py` (snapshot-cached declaration expansion),
`languages/rust/consumed_fields.py` (`RustConsumedFields`) and
`languages/rust/syntax.py` (`RustImports`), expanded once per snapshot per
holder; `languages/rust/modules.py` and `languages/rust/semantic_syntax.py` do
not hold or call `_expand_use`. `exported` keeps `pub`/`pub(crate)`/`pub(super)`
items, attributed items, trait and trait-impl methods, root `fn main` outside
`lib.rs`, and `ModuleUses` reachability, while `implicit_use()` exempts
`_`-prefixed names, matching rustc's dead-code conventions. Rust registers no
failure-flow rule because it has no exception handlers.

Shared semantic analysis exposes nine narrow adapter hooks with safe defaults
on `SemanticNodes` so existing languages retain unchanged behavior:
`BindingSyntax.sequential_scope(node)` defaults to `False` (when `True`, a
declaration, `let` condition/chain with binding leaves, or `match_pattern`
whose guard contains a `let` condition opens a new scope region so its targets
become visible only to subsequent siblings and guarded branches);
`BindingSyntax.scope_exterior(node)` defaults to `()` (subtrees inside a
scope-owning node placed in the enclosing scope before the node's own bindings,
including in Rust `for` iterables, the first `let` value of an
`if let`/`while let` chain, `if` `else` branches and item name nodes);
`BindingSyntax.hoisted(node)` defaults to `False` (items declared in the
enclosing block scope across sequential regions);
`BindingSyntax.binds_value(node)` defaults to `True` (a declared name is
visible to bare value references; Rust returns `False` for associated functions
inside `impl`/`trait` bodies, for `extern crate` declarations—with or without
an alias—and for `use` imports whose in-file target is type-only, so
`SemanticIndex.lookup(name, scope, value=True)` skips them for value references
while type references and path roots via `in_annotation` still resolve, with
`tests/test_value_binding_names.py` guarding unchanged behavior across the six
other built-in analyzers);
`SemanticSyntax.configured_import(entry, context)` defaults to exact module
matching (`entry.module in context.policy.third_party_modules`), letting Rust
keep keyword roots (`crate`, `self`, `super`, including whole-root aliases)
internal while extending a configured external crate root to its imported
sub-items;
`SemanticSyntax.for_session()` defaults to returning `self` for stateless
adapters while letting stateful adapters keep per-snapshot caches inside the
active `AnalysisSession`, cached by composed adapter instance identity;
`SemanticSyntax.interop_group()` defaults to `""` (sharing the legacy
cross-snapshot namespace so Python, Go, Java, JavaScript, TypeScript and TSX
retain unchanged behavior, keeping JS, TS and TSX interoperable across relative
imports and member reads in one group), while Rust returns `"rust"` so
`ProjectUsage.modules` (keyed by `(group, name)`), same-package peer lookups,
`UsageEvidence.unresolved` (`evidence.uncertain(group)`) and parameter-property
auxiliary indexing (constructed per `interop_group()` only for groups that
have a `parameter_property_syntax()` provider, namely the default `""` group
when a TypeScript/TSX snapshot is present, while skipping `"rust"`) never cross between
Rust and any other language (`tests/test_interop_groups.py` guards this
isolation); `SemanticSyntax.field_exported(name)` defaults to `False` (keeping
all other languages unchanged) while `GoSemanticSyntax` returns
`name[:1].isupper()`, exempting exported Go struct fields from `unused.field`
without affecting unexported fields; and `BindingSyntax.result_type(node, declared)` separates a
function's declared result from its type evidence.

`BindingSyntax.result_type(node, declared)` defaults to returning `declared`
itself. A function's `Symbol.annotation`/`annotation_text` keep the result it
declares, which the result contracts (`has_result`, `call_result`,
`concrete_result`, the typed-converter reading in boundary evidence, and
`unused.return`) read as proof that a call yields a value;
`Symbol.result_type` is the evidence the index derives the function's
`type_name` and `class_scope` from, and `Symbol.type_evidence()` returns it for
a function and `annotation` for every other declaration. The index calls the
hook only when a result is declared, so an undeclared result never has type
evidence. Rust does not follow type alias chains: it returns `None` when the
declared result's outer type (looking through `&`/`&mut` and generic wrappers)
is a qualified path that cannot be confirmed to a directly declared type
(`struct`, `enum`, `union` or `trait`) through this file's inline `mod`
declarations (a terminal supplied only through a `pub use` / glob re-export, or
matched only by a same-named `fn`, `const`, `static` or `mod`, gives no type
evidence and stays unconfirmed), confirms to a `type` alias, or uses a bare
name declared as a `type` alias or `use … as` rename in the same file (`Self`
is substituted only for bare `Self` and reference forms such as `&Self`,
`&mut Self` and `&'a Self`, leaving wrapped forms such as `Wrap<Self>` and
`Option<&Self>` as written).
Member reads on such a result stay unresolved instead of binding to a same-named
in-file type, while discarded-result warnings and typed-converter classification
remain unchanged; `tests/test_result_type_evidence.py` guards unchanged behavior
across the six other built-in analyzers.

Rust name-resolution known limits are recorded in
[Shared analysis capabilities](analysis-capabilities.md#rust-name-resolution-known-limits).

Shared alias and output flow, guarded projections, changed-scope filtering and
the run-level deletion gate are recorded in
[Shared analysis capabilities](analysis-capabilities.md).

## Extending the application

A shared rule consumes the same concrete context regardless of source language:

```python
@dataclass(frozen=True)
class ModuleSizeRule:
    name: str = "project.module_size"
    api_version: int = 2
    requirements: RuleRequirements = RuleRequirements()
    rule_ids: tuple[str, ...] = ("project.module_size",)

    def check(self, context: TreeContext) -> tuple[Finding, ...]:
        if context.root.named_child_count <= 100:
            return ()
        return (Finding(path=context.source.path, line=1, column=1,
                        rule="project.module_size", message="Split module responsibilities"),)
```

This example bounds top-level named syntax nodes; their meaning is grammar-defined.
A rule requiring a normalized concept such as executable statements must consume
the appropriate typed syntax capability instead of assuming identical node shapes.

`builtin_analyzers()` returns concrete `TypedAnalyzer` objects. Extend their
`bundles` before registering them in an `AnalyzerRegistry`. Use `builtin_registry()`
for the standard application composition. Pass the same registry to discovery and
execution; `cli.main(arguments, analyzers=registry)` provides that integration.
Rules do not declare a list of language identities. Applicability and grammar
capability bindings belong to application composition.

For a new language, declare its identity, suffixes, grammar and adapters; build an
application profile and compatible rule bundle registry; then compose and register
its analyzer. The count-dialect
fixture in `tests/test_extensions.py` uses a registered tree-sitter grammar and
verifies discovery, CLI findings, source selection and session lifetime through
the same public extension path.

## Compatibility and failure behavior

Extension contracts are defined over the common tree context rather than a
language-specific one:

- Extensions consume the shared `TreeContext`.
- `ContextParser`, `RuleBundle`, `BundleRegistry` and `TypedAnalyzer` take no
  arbitrary context type parameters.
- Rules declare capabilities through explicit requirements; applicability and
  grammar capability bindings belong to application composition.
- Language plugins do not assemble analyzers; built-in assembly is
  application-owned.
- `AnalysisProfile.required_rules` declares required diagnostic coverage.
- Custom analyzers provide `validate()`, `needs_semantics(policy)` and accept an
  optional execution session; they expose a typed optional `semantic_binding`,
  which registration attaches automatically, and remain responsible for their
  declared contract and failures.

The configuration schema and the extension API are separate compatibility
boundaries. Registration rejects legacy-shaped extension objects, ambiguous
suffixes, invalid identities, missing required coverage and conflicting rule
ownership.
Undeclared findings and executing plugin failures still fail closed. Disabled
bundles do not execute; disabling all rules avoids parsing after composition
validation. Required coverage remains independent of checker enable flags.

Analysis runs on tree-sitter recovery and checks over the available syntax. A
custom parser that raises `SyntaxFailure` supplies `tuple[ParseWarning, ...]` and
must explain in its warnings which dependent checks are unavailable. Recovery
differences must remain tested and documented. Source selection stays
snapshot-based and gate execution stays read-only.

Every `Source` carries UTF-8 content. Snapshot reading converts each current,
unchanged-evidence, baseline and deleted blob through its language's
`SourceEncoding`; `Utf8Encoding`, the default, accepts only valid UTF-8 unchanged.
Python registers `PythonSourceEncoding`, which follows PEP 263 through
`tokenize.detect_encoding`: UTF-8 sources, with or without a byte order mark, are
unchanged, and a source with a `coding` declaration on its first or second line is
decoded strictly and re-encoded as UTF-8 with the same line breaks, so diagnostic
lines match the stored file. Columns count bytes of the UTF-8 content. Bytes that
the language cannot read, including undeclared non-UTF-8 content and unknown or
contradicted declarations, fail the run with exit code 2 and name the path.

## Checker-owned registration

`Checkers` explicitly composes typed configuration fragments. It declares no
checker fields or checker-name list itself. Owners declare their concrete options,
configuration key and diagnostic mapping beside the associated checker contracts:

| Owner | Configuration |
| --- | --- |
| Function measurements | `metrics/options.py` |
| Architecture checks | `architecture/options.py` |
| Serialization checks | `semantics/encoding_options.py` |
| Boundary and usage checks | `semantics/options.py` |
| Shared type and syntax switches | `policy/type_options.py` |

`policy/contracts.py` owns strict, frozen base contracts and `CheckerDefinition`.
Each fragment declares concrete Pydantic fields, derives JSON aliases from its
checker definitions, and contributes `CheckerState` values through cooperative
`checker_states()` composition. A state contains only identity, diagnostic mapping
and an enable flag. Option payloads remain in their original concrete fields;
there is no heterogeneous option store, cast, dynamic model or serialization step.

`CheckerSelection` (`policy/selection.py`) is the single authoritative switch
resolver over `CheckerConfiguration.checker_states()`. It composes ordered
switch layers from lowest to highest precedence:

1. **`preset` baseline**: `"all"` initializes every registered checker from its
   `CheckerState.enabled` default (preserving extension checkers that default to
   `False`), whereas `"minimal"` enables only `architecture.import`,
   `architecture.owner`, `architecture.structure`, `architecture.object_model`
   and `imports.wildcard`.
2. **Explicit `enabled` switches**: `CheckerConfiguration.explicit_states()`
   reads each option model's `model_fields_set` (via `_options()`, which narrows
   the dynamic attribute with `isinstance(..., CheckerOptions)` and raises
   `TypeError` on non-conforming custom subclasses) so writing thresholds or
   paths never implicitly enables a checker.
3. **Ordered `overrides`**: each `CheckerOverride` applies `enable` and
   `disable` in written order (later blocks win; overrides only flip switches
   and never carry thresholds) using `policy.paths.matches` and registered
   language identities (`str.isidentifier()` validated on `CheckerOverride`,
   registered membership validated by `AnalyzerRegistry.validate_policy_languages`).

`CheckerSelection` exposes four exact projections (`disabled_for(source)`,
`disabled_for_path(path)`, `disabled_for_language(language)`,
`disabled_everywhere()`), two optimistic projections (`optimistic_disabled()`
and `optimistic_disabled_for_language(language)`, always a subset of the
corresponding exact projection and used strictly for prechecks and semantic
evidence preparation so path- or language-scoped enables never lose required
evidence), and `disabled_checkers(sources, reported)` for report disclosure
(including only checkers disabled everywhere, disabled on every audited source,
and not responsible for any diagnostic ID in `reported`, so reports never
contradict their own findings). `AnalyzerRegistry.analyze_sources` queries each
analyzer's protocol method `needs_semantics(policy)` without a source, which
evaluates `optimistic_disabled_for_language` (preparing conservatively—possibly
extra, never missing—while `TypedAnalyzer.analyze` / `_context` evaluates exact
`disabled_for(source)`).

`function_size` declares its five diagnostic IDs at its owner; it needs no special
branch in shared policy code. Rule implementations and built-in requirement
profiles reference the same definitions. Validation rejects duplicate names,
empty/duplicate diagnostic IDs, overlapping diagnostic ownership and differences
between registered checker names and the composed schema's field aliases.

To preserve `preset` semantics across JSON round trips, `CheckerOptions`
registers `@model_serializer(mode="wrap", when_used="json")`: when `"enabled"`
is not in `model_fields_set`, JSON-mode serialization omits only the single
effective output key according to three-state `SerializationInfo.by_alias`
(`True` drops `serialization_alias or "enabled"`, `False` drops `"enabled"`, and
`None` falls back to `bool(model_config.get("serialize_by_alias", False))`),
keeping explicit `true`/`false` and any neighboring fields intact.

Known serialization and runtime limits:

- Python-mode `model_dump()` does not run the JSON-mode serializer, so
  re-validating that full dictionary as a `Policy` (via `model_validate()` or
  manual `json.dumps` to disk) turns default switches into explicit switches and
  does not preserve `preset: "minimal"`. Use `model_dump_json(by_alias=True)` or
  `model_dump(mode="json")` when preserving presets, and read JSON-mode output
  back with `model_validate_json()` (`strict=True`).
- `serialize_by_alias` config-driven fallback is supported by Pydantic 2.11+
  (verified on Pydantic 2.13.5); Pydantic 2.10 compatibility for that fallback
  is unverified and may emit warnings, whereas explicit `by_alias=True`/`False`
  does not depend on it.
- `CheckerConfiguration._options()` raises `TypeError` for non-`CheckerOptions`
  custom attributes; CLI `main()` does not catch `TypeError` (unreachable for
  built-in schemas).
- Execution timing is passed explicitly without global state: `RunTimings`
  (`analysis/timings.py`) flows through `AnalysisSession.timings` and
  `BundleRegistry.run`, emitting deterministic `StageTiming` entries inside
  `TimingReport` (`diagnostics.py`) on `Report.timings` (`prepare` / `project`
  and `bundle.<name>` per language). `Report.timings` and `Report.external_policy`
  are `None` when not enabled and omitted from JSON via `exclude_none=True`.
- Unverified areas: real 331-file repositories, non-Linux platforms, Python
  full-repository hotspots, large-repository JSON serialization performance, and
  end-to-end third-party extension runs.

A new checker contributes a typed fragment and adds that fragment to the explicit
application composition. Its schema, defaults and disabled-diagnostic expansion
then participate automatically. Runtime discovery of arbitrary checker schemas is
outside this API. Each overriding `checker_states()` must include
`super().checker_states()`; the field-registration invariant rejects omissions.

Policy JSON, the Python option constructors (for example
`BroadTypeOptions(encoding=EncodingOptions(...))` inside `Checkers(type_broad=...)`
and `CheckerOptions` for checkers without extra settings) and imports from
`policy.models` are supported. That module owns composition and re-exports
canonical option classes rather than defining them. Package-level `MetricRule`
and `ArchitectureRule` exports load their concrete implementations lazily, so
importing checker contracts does not create an execution-to-policy import cycle.

`policy/contracts.py` holds the leaf contracts and imports no application modules.
The composition module imports owner contracts, and runtime checkers consume their
owner's definitions and concrete policy fields.
