# Language and rule architecture

The architecture uses a common tree-sitter context, independently
registered languages and rules, typed grammar capabilities, and application-owned
required coverage. This document records the current architecture and its
compatibility behavior.

## Ownership and interfaces

| Boundary | Owner and contract |
| --- | --- |
| Language identity | `LanguageDefinition` declares an open identity, suffixes and the `SourceEncoding` that turns stored bytes into snapshot UTF-8; required rules belong to an application profile |
| Parsing | `ContextParser` produces `TreeContext` backed by a concrete tree-sitter `Tree`; `.root` exposes its root `Node` and `.nodes` lazily materializes an immutable document-preorder `tuple[Node, ...]` of named nodes once per snapshot, released with the context and its `AnalysisSession` |
| Grammar interpretation | Language adapters implement the consuming domain's narrow syntax protocols |
| Rule behavior | `RuleBundle` consumes `TreeContext` and declares identity, API version, diagnostic IDs and `RuleRequirements` |
| Checker configuration | Owner-local typed fragments declare schemas and identities; `policy.models.Checkers` explicitly composes them; `PolicyDocument` and `Policy` share `_PolicySettings` to separate disk policy schema from runtime profiles |
| External semantics | `external_semantics/` (`declarations.py`, `capabilities.py`, `views.py`, `catalog.py`, `selection.py`, `profiles/*.json`) defines the 17 typed declaration primitives discriminated by `kind`, the 100% language-independent capability contracts (`DeclarationCapability`, `ExternalSemanticCapabilities`), loads 14 packaged JSON profiles via `importlib.resources` and compiles immutable `ExternalSemantics` views (`IndexedDeclaration` + `MappingProxyType` O(1) lookup maps in `views.py`, re-exported by `selection.py`) indexed by open `Language` identity alongside mutable `ExternalSemanticUsage` |
| Project policy loading | `ProjectPolicy` (`project_policy.py`) validates disk or index `PolicyDocument` settings with sibling `external_semantics/*.json` profiles, enforces `--staged` freeze protection and assembles `Policy` via `PolicyDocument.with_profiles()` |
| Application policy | `AnalysisProfile` specifies required diagnostic coverage and explicitly unavailable optional analysis |
| Composition | `plugins/builtins.py`, `plugins/capabilities.py` and `plugins/test_bindings.py` connect language adapters, shared rules, the built-in 7-language external semantic capability matrix, test syntax bindings and language-specific checks |
| Execution | `TypedAnalyzer` validates its composition, declares optional `external_semantic_capabilities`, uses the session's parse, prepares `SuppressionEvidence` for its `DirectiveSyntax` instance and runs enabled bundles |
| Session lifetime | `AnalysisSession` compiles `ExternalSemantics` once from `policy`, owns `ExternalSemanticUsage` (attaching both to each `TreeContext`), owns exact snapshot parsing (including cached `SyntaxFailure` outcomes), reusable semantic evidence and session-scoped adapter instances created by `for_session()` within one execution, shared by the CLI across `AnalyzerRegistry.analyze_sources()` and `TestDeletionGate` |
| Registration | Language discovery and rule ownership are registered separately; `AnalyzerRegistry` validates composed analyzers, checks `test_binding.parser is analyzer.parser`, validates declared external semantic consumer rules against `analyzer.rule_ids` (stripping `test.deletion` when `test_binding is None`), exposes an immutable capability map (`MappingProxyType`) and enforces fail-closed pre-parse validation via `validate_external_semantics(policy)` before publishing state |

Checker configuration and its compatibility contract are described in
[Checker-owned registration](#checker-owned-registration).

`TreeContext.nodes` (`analysis/context.py`, with `walk` re-exported from
`parsing/treesitter.py`) lazily materializes an immutable document-preorder
`tuple[Node, ...]` of named syntax nodes on first access, caches it once per
snapshot context, and releases it together with that context and its
`AnalysisSession`. When `TypedAnalyzer` is composed with a `DirectiveSyntax`, it
prepares `SuppressionEvidence` on `context.suppression_evidence` before running
enabled bundles; both `SuppressionRule` and `CommentSuppressions.parse()` reuse
those prepared candidates only when `evidence.syntax is syntax` (isolated by
exact `DirectiveSyntax` instance identity) and otherwise fall back to
`syntax.candidates(context)`. In changed modes (`--base` and `--staged`),
sharing one `AnalysisSession` parses each current changed snapshot once, though
`TestIntegrityRule` and `TestDeletionGate` still each call
`TestSyntax.declarations()` once on that current tree.

Required capabilities are explicit. A rule declares its evidence needs through
`RuleRequirements` at two levels: `semantic_evidence` (semantic indexes, project
linking and boundary evidence) and `usage_evidence` (project-wide usage
evidence, which implies semantic indexing and linking), exposed together via the
derived `requires_semantics` property (`semantic_evidence or usage_evidence`).
Metrics and architecture rules receive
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
construction and dispatches on no language identity; the CLI, snapshot,
project-policy loading and Git-blob infrastructure (`cli.py`, `snapshots.py`,
`project_policy.py`, `git_blobs.py`) stay outside domain analysis.
Declarative external semantics live in their dedicated `external_semantics/`
domain: `declarations.py` defines seventeen strict `Contract` primitives
(`SiblingMethodReference`, `FieldConsumer`, `EncoderApi`, `MemberEncoder`,
`DecoderApi`, `ErasedType`, `TypeParameterFactory`, `TypeAssertionApi`,
`TestAnnotation`, `TestDecoratorExclusion`, `TestCallDeclaration`,
`TestAttribute`, `AssertionApi`, `RaisesApi`, `ExpectationApi`,
`CommentSuppression` and `AnnotationSuppression`)
united under `ExternalDeclaration` (discriminated by `kind`) while staying
independent of tree-sitter, language plugins, parsing, analysis and semantics;
`capabilities.py` defines the 100% language-independent capability contracts
(`DeclarationKind`, `DeclarationVariant`, `ConsumerCapability`,
`DeclarationCapability`, `ExternalSemanticCapabilities` with `variants_of()`,
`consumers_for()` and `without_consumers()`, and `ExternalSemanticCapabilityMap`),
importing only `external_semantics.declarations` and `pluvy.source.Language` and
never hardcoding concrete language enum values or importing `languages/*`,
`analysis/*`, `plugins/*`, `policy/*` or `semantics/*`;
`plugins/capabilities.py` is the sole composition-layer owner of the built-in
seven-language capability matrix (`builtin_external_semantic_capabilities()`),
injected into each built-in `TypedAnalyzer` by `plugins/builtins.py`;
`catalog.py` loads the 14 packaged `profiles/*.json` through `importlib.resources`
without hardcoding profile names; `views.py` defines `DeclarationKey`,
`IndexedDeclaration[DeclarationT: ExternalDeclaration]`
(preserving `type IndexedSiblingMethodReference = IndexedDeclaration[SiblingMethodReference]`)
and the immutable `LanguageExternalSemantics` read-only view with
`MappingProxyType`-backed O(1) per-kind lookup maps (`field_consumers`,
`encoder_apis`, `member_encoders`, `decoder_apis`, `erased_types`,
`erased_type_names`, `type_parameter_factories`, `type_assertion_apis`,
`test_annotations`, `test_annotation_names`, `test_decorator_exclusions`,
`test_call_declarations`, `test_attributes`, `test_attribute_suffixes`,
`assertion_apis`, `raises_apis`, `expectation_apis`,
`annotation_suppressions`, `annotation_suppression_names`) and immutable tuples
(`sibling_method_references`, `comment_suppressions`,
`disabled_type_comment_suppressions`) so hot paths avoid branching on `kind`;
and `selection.py` (which re-exports `DeclarationKey`, `IndexedDeclaration`,
`IndexedSiblingMethodReference` and `LanguageExternalSemantics` for
compatibility) owns compilation, conflict validation, activation into
`ExternalSemantics` keyed by open `Language` identity, and project-owned
declaration match tracking in `ExternalSemanticUsage`. Neither
`policy/*` nor `languages/*` imports `external_semantics.catalog`, and
`policy/*` does not import `importlib.resources`. In `policy/models.py`,
`PolicyDocument` and `Policy` share `_PolicySettings`: disk `PolicyDocument`
accepts only `ExternalSemanticsDocument` (`disable_builtin_profiles`), while
runtime `Policy` holds `ExternalSemanticsOptions` (`disable_builtin_profiles`
plus `profiles` excluded from serialization), assembled through
`PolicyDocument.with_profiles()` without serialization round trips.
`AnalysisSession.__init__()` compiles `ExternalSemantics.from_policy(policy)`
once and creates `ExternalSemanticUsage()`, attaching both to every parsed
`TreeContext` (which exposes `require_external_semantics()` and
`record_external_semantic_match()`); `ConfiguredModuleUsage._narrowed_policy()`
uses `model_copy(update=...)` so `external_semantics` is preserved across
narrowed checks. In shared serialization analysis (`semantics/encoding.py`),
`EncodingSyntax` exposes `payload_result(node, names) -> Node | None`
(defaulting to `None` on `GrammarEncoding` and implemented by
`GoEncodingSyntax` to return the payload target of Go `(payload, error)`
bindings), `_EncoderHit` carries `result_shape: Literal["single", "payload_error"] = "single"`,
and `EncodingRule` composes encoders, member encoders and decoders as the union
of language standard-library syntax (`EncodingSyntax`), the active language's
`LanguageExternalSemantics` view and user-configured `EncodingOptions`
(verifying `EncoderApi.argument_count` via `index.syntax.arguments(node)`
excluding `is_extra` nodes, routing `payload_error` hits through
`payload_result()` + `outputs.binding_permitted()`, and keeping
`EncodingDestinations.classify()`'s decoder-rejection-first order without
expanding `third_party_modules`);
`ValueFlow.binding_permitted()` and `ValueFlow._forwarded()` (`semantics/flow.py`)
evaluate every read eagerly so an earlier failed read does not short-circuit
`decoder_api` liveness recording. Snapshot identity includes content
and grammar, so staged and working-tree sources never share stale evidence.
Conflicting contents for one semantic module within one execution are rejected
explicitly, sessions reject a different policy, and a selected source snapshot
takes precedence over a reference with the same language and path.

Python follows the same composition under `languages/python/`.
`languages/python/annotation_syntax.py` owns Python annotation syntax traversal
and broad-annotation evidence (depending only on `type_syntax.py` and
`import_aliases.py`), while `languages/python/rules.py` splits Python type
orchestration into two cohesive rule bundles alongside pure-syntax
`PythonImportRule`: semantic `PythonTypeRule` (`builtin.types.python`,
`rule_ids=(type.annotation, type.assertion, type.broad)`,
`RuleRequirements(semantic_evidence=True)`, owning
`EncodingRule(PythonEncodingSyntax())`) and pure-syntax `PythonSignatureRule`
(`builtin.signature.python`, `type.signature`, `RuleRequirements()`).
`PythonExternalTypes` (`languages/python/type_syntax.py`) binds the active
language's `erased_types`, `erased_type_names` and `type_assertion_apis` views
with liveness recording, and `PythonTypeRule` executes external declaration
matching before filtering findings through `boundary.contains(...)` in a single
`check()` pass so boundary exemptions do not suppress liveness evidence. `PythonResultSyntax`
(`languages/python/result_syntax.py`) queries `type_parameter_factories`
alongside standard `typing.TypeVar` without short-circuiting custom liveness,
recording a match only when inference produces a non-`UNRESOLVED` result, and
filters `is_extra` inline comment nodes via `_significant_children()` inside
`_callable_return()` and `_argument_result()`.
`PythonSemanticSyntax.arguments()` (`languages/python/semantic_syntax.py`)
overrides `SemanticNodes.arguments()` so an unparenthesized
`generator_expression` argument (`codec.encode(x for x in items)`) is returned
as a single argument `(arguments,)`, while regular argument lists filter out
`is_extra` inline comment nodes (preserving `keyword_argument` fallback to
`ResultKind.UNRESOLVED` and keeping `EncoderApi.argument_count` accurate).

Java is registered through the same composition. Its grammar interpretation
and type policy live in `languages/java/`; shared engines never import that
package. `JavaAnnotationResolution` (`languages/java/annotation_resolution.py`,
backed by `JavaImports`) is the single canonical resolver for Java annotation
names against compilation-unit imports and enclosing member-type shadowing,
shared by `languages/java/annotation_references.py`, `languages/java/rules.py`
and `languages/java/external_test_syntax.py`. `JavaOverloadEvidence`
(`languages/java/overload_evidence.py`) proves from literal argument syntax alone
whether a same-name method declared by an enclosing type can no longer bind a
call's arguments through invocation conversion, so `JavaExternalTestSyntax` lets
such a declaration displace inherited assertion APIs and static imports for bare
and `this.` three-argument calls—climbing outward only through plain enclosing
classes that neither declare nor inherit the name—while keeping valid overloads
such as `assertEquals(int, int, int)` under the inherited interpretation.
`JavaSemanticSyntax.for_session()`
shallow-copies (`copy.copy`) the composed adapter—preserving subclasses and
instance configuration—and resets both an independent session-scoped
`_overload_tables` cache (grouped by snapshot root `context.root.id` and
enclosing class-body `parent.id`) and an independent `JavaAnnotationReferences`
instance (`languages/java/annotation_references.py`, via `for_session()`),
keeping overload counting and sibling annotation reference tables isolated to
the active `AnalysisSession`. `JavaAnnotationReferences` contains no hardcoded
JUnit package names: it reads active `sibling_method_references` from
`context.require_external_semantics().for_language(Language.JAVA)`, caches
resolved container reference tables by `(context.root.id, parent.id)`, records
matched project-owned declaration keys through
`context.record_external_semantic_match()`, and answers `is_referenced()` for
`private` methods in `JavaSemanticSyntax.exported()`. `JavaTypeChecks` (used by
`JavaTypeRule`) reuses `SemanticIndex.import_entries()` from the prepared
context instead of constructing a fresh semantic adapter per type node.
`BindingSyntax.inherited_types` returns `tuple[Node, ...]` so a language
can expose multiple independent inheritance clauses. Custom semantic adapters
must return an empty tuple when there are no bases. Java's checked scope and
resolution limits follow the shared per-checker coverage in
[checker configuration](checker-configuration.md).

Rust follows the same composition under `languages/rust/`. Its composed semantic
adapter `RustSemanticSyntax` (`languages/rust/semantic_syntax.py`) uses
cooperative multiple inheritance to combine six capability modules:
`binding_syntax.py` (`RustBindingSyntax`), `reference_syntax.py`
(`RustReferenceSyntax`), `type_evidence.py` (`RustTypeEvidence`),
`flow_syntax.py` (`RustFlowSyntax`), `project_evidence.py`
(`RustProjectEvidence`) and `session_evidence.py` (`RustSessionEvidence`). It
analyzes each `.rs` file independently (`package()` returns the file path,
`module_names` uses the extension-stripped file path, `import_target()` links
only keyword-rooted imports to file-level declarations in the same file rather
than linking non-keyword external crate imports to a sibling local `.rs` file,
and `interop_group()` returns `"rust"`, isolating Rust from other languages'
unresolved member reads, module names, same-package lookups and the
constructor parameter-property overlay). Within a single file, it attaches only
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
per composed adapter per session. `RustSessionEvidence`
(`languages/rust/session_evidence.py`) owns `for_session()` (returning `Self`)
and the lifecycle of six independent plain-dictionary caches keyed by snapshot
root (`context.root.id` / `root.id`) and released with the session—shallow-copying
(`copy.copy`) the composed adapter per `AnalysisSession` and resetting
`_module_evidence` (`ModuleUses`, carrying `RustModuleItems`), `_imports`
(`ImportEvidence`), `_renamed` (renamed/aliased type names), `_expanded`
(expanded `use` and `extern crate` declarations), `_captures`
(`RustCaptureEvidence`) and `_names` (`RustScopeNames`), while the
composition-time instance holds no per-snapshot evidence; the composed
`RustSemanticSyntax.for_session()` remains the public session-isolation entry
point.
`RustCaptureEvidence` (`languages/rust/captures.py`) indexes macro invocations
per enclosing function/root scope and caches internal non-print capture targets;
`RustModuleItems` (`languages/rust/modules.py`) lazily indexes each module
container's direct named items in source order; and `RustScopeNames`
(`languages/rust/bindings.py`) lazily indexes each lexical scope's candidate
binding children by name. Downstream Rust consumers access those session caches
through three narrow `@runtime_checkable` protocols with standalone fallback
paths for foreign syntax adapters: `CaptureEvidenceOwner` (`capture_evidence` in
`languages/rust/captures.py`, falling back to a fresh `RustCaptureEvidence`),
`ModuleItemsOwner` (`module_items` in `languages/rust/modules.py`, falling back
to a fresh `RustModuleItems`) and `ImportedEntryOwner` (`imported_entry` in
`languages/rust/paths.py`, falling back to scanning
`SemanticIndex.import_entries()`). `ImportEvidence` and `ImportNamespaces` live
canonically in `languages/rust/imports.py`: `RustProjectEvidence`
(`languages/rust/project_evidence.py`) computes each declaration's value/type
namespaces using `RustModuleItems` and passes that `ImportNamespaces` map into
`imports._import_evidence()` to assemble `ImportEvidence` (stored in the session
caches owned by `RustSessionEvidence`); `ImportEvidence.primary`
retains the first `ImportedName` declared for each binding `node.id` so path
resolution selects the same primary binding as linear lookup.
`GoSemanticSyntax.for_session()` likewise returns an independent session-scoped
instance that caches `GoProjectValues` keyed by the exact full-project root set
(`GoProjectValues.root_identity(index)`), confining project-level Go value
evidence to the active `AnalysisSession` while keeping the composed instance
stateless. Semantic alias target lookup reuses `ImportEvidence.aliases`, and
lexical binding competition (`bindings._visible_binding`) receives the session's
`ImportEvidence.values` and `RustScopeNames` instead of re-expanding `use`
declarations directly. `_expand_use` is held only by
`languages/rust/imports.py` (snapshot-cached declaration expansion),
`languages/rust/consumed_fields.py` (`RustConsumedFields`) and
`languages/rust/syntax.py` (`RustImports`), expanded once per snapshot per
holder; `languages/rust/modules.py` and `languages/rust/semantic_syntax.py` do
not hold or call `_expand_use`. `exported` keeps `pub`/`pub(crate)`/`pub(super)`
items, attributed items, trait and trait-impl methods, root `fn main` outside
`lib.rs`, and `ModuleUses` reachability, while `implicit_use()` exempts
`_`-prefixed names, matching rustc's dead-code conventions. Both
`languages/rust/type_syntax.py` (`RustTypeChecks` and `_erased_type()`) and
`languages/rust/type_evidence.py` (`RustTypeEvidence.dictionary()`) share
the compiled `erased_types` lookup from `LanguageExternalSemantics`, where a
declaration's canonical `name` and each of its `aliases` (such as
`serde_json::Value` and `serde_json::value::Value`) resolve to the same
`IndexedDeclaration` and liveness key. Rust registers no
failure-flow rule because it has no exception handlers.

Shared semantic analysis exposes eleven narrow adapter hooks with safe defaults
on `SemanticNodes` (which inherits reusable function-signature and
parameter-slot interpretation from `SemanticSignatures` in
`languages/semantic_signatures.py`) so existing languages retain unchanged
behavior:
`BindingSyntax.sequential_scope(node)` defaults to `False` (when `True`, a
declaration, `let` condition/chain with binding leaves, or `match_pattern`
whose guard contains a `let` condition opens a new scope region so its targets
become visible only to subsequent siblings and guarded branches; in Go,
`type_switch_statement` guards, `short_var_declaration` outside a type-switch
initializer, `for_clause`, `labeled_statement`, and `:=` forms of `range_clause`
and `receive_statement` open sequential regions);
`BindingSyntax.scope_exterior(node)` defaults to `()` (subtrees inside a
scope-owning node placed in the enclosing scope before the node's own bindings,
including in Rust `for` iterables, the first `let` value of an
`if let`/`while let` chain, `if` `else` branches and item name nodes, and in Go
the `right` expression of a `type_switch_statement`'s `short_var_declaration`
initializer as well as the type annotations of function `receiver`, `parameters`
and `result` clauses—excluding `type_parameters`—so signature types resolve in
the enclosing lexical scope rather than being shadowed by same-named parameters
or named results);
`BindingSyntax.hoisted(node)` defaults to `False` (items declared in the
enclosing block scope across sequential regions, and in Go a
`type_switch_statement`'s asserted `value` expression so it evaluates before the
type-switch guard binds);
`BindingSyntax.named_results(node)` defaults to `()` on `SemanticSignatures`
(Go returns the `name` nodes of `parameter_declaration` entries inside a
`parameter_list` `result`, which `ScopeDeclarations._function()` binds as typed
`"variable"` symbols in the function's own scope);
`BindingSyntax.declares_unresolved(node)` defaults to `True` (controlling
whether an unresolved assignment target creates a new symbol in
`SemanticIndex._declares()`; Go returns `True` only for `name` fields of
`var_spec`/`const_spec` declarations and local short-declaration/type-switch
guard targets, so plain `=`, `range =` and `receive =` assignments do not
declare new symbols);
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
`UsageEvidence.unresolved` (`evidence.uncertain(group)`) and the constructor
parameter-property overlay (`ParameterPropertyEvidence`, constructed per
`interop_group()` over the linked main indexes only for groups that have a
`parameter_property_syntax()` provider—the default `""` group when a
TypeScript/TSX snapshot is present, skipping `"rust"`—without building a second
`SemanticIndex` or mutating the main semantic graph; split across three
collaborators: `ParameterPropertyReplay` in
`semantics/parameter_property_replay.py` owning overlay property tables,
visibility, extra bindings, symbol state and stage replay,
`ParameterPropertyResolution` in `semantics/parameter_properties.py` owning
connection phase, per-index `ResolutionCache` instances and overlay resolution
where symbols without overlay state never reuse the main graph's post-link
inference as an initial fact, and `ParameterPropertyDeclarationEvidence` in
`semantics/parameter_property_evidence.py` seeding declaration-phase evidence
from original annotations before imports connect and only filling missing
evidence fields on later passes) never cross between Rust and any other
language (`tests/test_interop_groups.py` guards this isolation);
`SemanticSyntax.semantic_peers()` defaults to `frozenset()` and
declares sibling languages that must join the selected semantic-binding closure
whenever one language in the family requires semantics—distinct from
`interop_group()`, which partitions cross-snapshot module namespaces,
same-package lookup, `UsageEvidence.unresolved` and the parameter-property
overlay (so `JavaScriptSemanticSyntax.semantic_peers()` returns JavaScript,
TypeScript and TSX, inherited by TypeScript and TSX, keeping binding selection
language-scoped without pulling unrelated languages from the shared `""` interop
group); and `BindingSyntax.result_type(node, declared)` separates a
function's declared result from its type evidence.

In `SemanticIndex`, `_write_value()` and `_refresh_assignment_type()` preserve
prior evidence only for a non-declaring write (`not declares_unresolved(target)`)
that supplies neither a value nor an annotation (`value is None` and
`annotation is None`): such a write keeps `symbol.value`, skips type
recomputation when `symbol.annotation` is absent, and still recomputes type
evidence from an existing `symbol.annotation` when one is present. Declaring
writes and other languages' default paths continue to clear and recompute value
and type evidence as before. In Go, `iteration()` supplies element/received-value
type evidence only for `:=` `range_clause` (second target of a two-target range)
and `:=` `receive_statement` (first target) bindings; multi-name `var_spec` and
`const_spec` declarations bind each `name` individually with `value=None` so a
multi-result call or expression list is not misattributed to every name (leaving
per-name initializer type evidence unknown as a known limit).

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
`bundles` before registering them in an `AnalyzerRegistry` via
`AnalyzerRegistry.register(analyzer, test_binding=None)`. When `test_binding` is
supplied, `AnalyzerRegistry.register()` verifies that `analyzer` exposes a
`parser` and that `test_binding.parser is analyzer.parser` before publishing any
registration state, raising `AnalysisError` on mismatch. `TestSyntax` keeps its
four-method core contract unchanged while `semantics/testing/contracts.py` adds
`ExternalTestSyntax` (`declarations(context, core)` and
`assertions(context, declaration)`); `TestBinding(parser, syntax, external=None)`
pairs core and optional external test syntax and exposes `evidence() -> TestEvidence`.
`TestEvidence` (`semantics/testing/evidence.py`) merges core and external
declarations (deduplicated by `Node.id` and ordered by `start_byte`) and
assertions (with external results overriding matching core `Node.id` sites) and
is shared by `TestIntegrityRule` and `TestDeletionGate` (which delegates
snapshot parsing with session-owned external semantics to
`TestSnapshotContexts` in `semantics/testing/contexts.py` and erosion accounting
to `semantics/testing/erosion.py`). `plugins/test_bindings.py`
(`builtin_test_bindings()`) composes the seven built-in `TestBinding` instances
(sharing `JavaScriptTestSyntax` and `JavaScriptExternalTestSyntax` across
JavaScript, TypeScript and TSX; keeping Go core-only). `AnalyzerRegistry`
structurally implements `BaselineParsing` through `binding_for(language)` and
`validate_external_semantics(policy)`, so a
custom language obtains baseline test parsing only when registered with a
`TestBinding`. Use `builtin_registry()` for the standard application
composition. Pass the same registry to discovery and execution;
`cli.main(arguments, analyzers=registry)` provides that integration. Rules do
not declare a list of language identities. Applicability and grammar capability
bindings belong to application composition.

`AnalyzerRegistry.analyze_sources()` scopes semantic preparation by language
rather than activating every registered semantic adapter when one rule needs
semantics. It aggregates per-language `RuleRequirements` from selected source
files, uses those source requirements alone to decide whether full usage
evidence is needed (`prepare_usage`), and seeds semantic bindings from languages
with `requires_semantics`. In incremental runs where at least one selected
source language enables a usage consumer, any unselected reference language not
already in the source requirements that itself declares `usage_evidence=True`
also enters the binding seeds so cross-language unresolved member reads remain
accurate; when no selected source language consumes usage evidence, references
do not expand semantic bindings. From those seeds, `AnalyzerRegistry` expands
only through each binding's `semantic_peers()` closure. `AnalysisSession.prepare`
then executes in two phases: if no selected bindings produce indexes, it returns
immediately without constructing `ProjectUsage`; when `prepare_usage=False`, it
calls `ProjectUsage.link()` (connecting imports, packages and refreshed
references) and attaches `BoundaryEvidence` while skipping full
`ProjectUsage.prepare()`, `evidence()` aggregation and `usage_evidence`
attachment; when `prepare_usage=True`, it runs `ProjectUsage.prepare()`,
attaches `BoundaryEvidence`, computes `evidence()` and attaches `usage_evidence`.
Within `ProjectUsage.link()`, selected indexes run at most two `refresh()`
passes: a complete immutable project snapshot (`_ProjectSnapshot`, capturing
every refresh-writable scope, base, symbol, uncaptured function, attached
member, declaration and unresolved-read field while excluding memoization
caches) is compared itemwise before and after the first `refresh()`, and the
second pass is skipped when nothing changed. After the final `refresh()`,
`ProjectUsage.link()` freezes every index's `ResolutionCache`
(`index.freeze_resolution()`) so rule-stage reads reuse memoized node
resolutions across top-level queries (`ProjectUsage.evidence()` clears
preparation-probe entries via `index.clear_resolution()` while staying frozen),
and any later `index.refresh()` calls `ResolutionCache.reset()` to clear
entries and reopen transient query-scoped resolution.
The CLI creates a single `AnalysisSession` per run and shares it across
`AnalyzerRegistry.analyze_sources(inputs, policy, evidence, session)` (which
accepts an optional `session` and creates one when omitted) and, in changed
modes, `TestDeletionGate(analyzers, session=session)`. That lets
`TestDeletionGate` reuse each current changed snapshot's cached `TreeContext`
(and cached `SyntaxFailure`) from the session while parsing baseline and deleted
snapshots independently outside the session cache. The CLI also reuses `AnalyzerRegistry.needs_usage(sources, policy)`
(which inspects selected sources only) to decide whether to read unchanged usage
reference snapshots. In built-in composition, Python registers
`type.signature` (`PythonSignatureRule`) and `imports.wildcard`
(`PythonImportRule`) as separate pure-syntax bundles (`RuleRequirements()`)
alongside semantic `PythonTypeRule`, so
enabling only `type.signature` or `imports.wildcard` triggers no semantic
indexing.

For a new language, declare its identity, suffixes, grammar and adapters; build an
application profile and compatible rule bundle registry; then compose and register
its analyzer, optionally supplying a `TestBinding` alongside it. When a language
has no registered `TestBinding` and a changed or deleted path matches
`test.deletion.paths`, `TestDeletionGate` emits an explicit unavailable error
rather than skipping the path silently. The count-dialect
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
- Custom analyzers provide `validate()`, `requirements(policy)` and accept an
  optional execution session; `requirements(policy)` is the sole protocol source
  of truth for semantic needs (`TypedAnalyzer.needs_semantics(policy)` and
  `BundleRegistry.needs_semantics(disabled)` remain concrete derived convenience
  methods, while `AnalyzerRegistry` and the CLI consume only
  `requirements(policy)`). Analyzers expose a typed optional `semantic_binding`
  whose `syntax` must provide `semantic_peers()`, which registration attaches
  automatically, and remain responsible for their declared contract and
  failures.
- `ProjectionSyntax` (`semantics/projection/contracts.py`) requires
  `for_file(index: SemanticIndex) -> ProjectionSyntax`. Adapters inheriting
  `GrammarProjection` (`languages/projection_syntax.py`) automatically inherit
  the default `for_file(index)` returning `self`; third-party structural
  implementations that do not inherit `GrammarProjection` must define
  `for_file(index)` themselves (registration does not inspect `ProjectionSyntax`
  protocol members, so omitting it fails closed during
  `GuardedProjectionRule.check()` with an `AnalysisError`).

The configuration schema and the extension API are separate compatibility
boundaries. Registration resolves required capabilities (`requirements(policy)`
on the analyzer, and `semantic_peers()` on `semantic_binding.syntax` when a
semantic binding is present) directly on the registered instance—accepting
instance-bound callables and class-level methods equally, without invoking those
methods during registration. Missing attributes, inherited protocol stubs (both
explicit aliases and unoverridden empty protocol bodies), and directly exposed
unbound or bound protocol stubs are all rejected at registration with
`AnalysisError`, before any analyzer name, language definition, suffix or
semantic binding state is published. Registration does not fabricate default
capabilities, and declaring `api_version = 2` does not substitute for capability
validation: legacy-shaped extension objects that omit required capabilities are
still rejected alongside ambiguous suffixes, invalid identities, missing
required coverage and conflicting rule ownership.
Undeclared findings and executing plugin failures still fail closed. Across all
three host boundaries—`AnalyzerRegistry.register()`, `analyze()` and
`analyze_sources()`—any non-`AnalysisError` exception raised by
`analyzer.validate()` is normalized into an `AnalysisError` carrying the
analyzer identity and original exception chain (`__cause__`), while an
`AnalysisError` raised directly propagates unchanged; validation failure during
`register()` publishes no partial registration state, and the CLI exits with
code 2. External semantic capability validation follows the same fail-closed
contract across four pre-parse entry points: `cli.main()` (after
`ProjectPolicy.load()` and before `sources()`), `AnalyzerRegistry.analyze()`,
`AnalyzerRegistry.analyze_sources()` (including empty `sources=()`) and
`TestDeletionGate.evaluate()` (before its disabled-rule early return and before
any baseline/current parsing). When an analyzer declares
`external_semantic_capabilities` (on `TypedAnalyzer` or a custom analyzer
satisfying the optional `_ExternalSemanticsAnalyzer` protocol), `register()`
verifies that every declared consumer other than `test.deletion` is in
`analyzer.rule_ids` before publishing state and strips `test.deletion` when
`test_binding is None`; `AnalyzerRegistry.external_semantic_capabilities()`
exposes the resulting map as a read-only `MappingProxyType`. A legacy custom
`Analyzer` that omits `external_semantic_capabilities` or sets it to `None`
remains registrable and skips built-in profile capability checks so default
built-in profiles do not break custom extensions, while any project-custom
profile targeting that language fails closed with `AnalysisError` reporting that
the analyzer declares no external semantic capabilities. Disabled bundles do not
execute; disabling all rules avoids parsing after composition and capability
validation. Required coverage remains independent of checker enable flags.

Analysis runs on tree-sitter recovery and checks over the available syntax. A
custom parser that raises `SyntaxFailure` supplies `tuple[ParseWarning, ...]` and
must explain in its warnings which dependent checks are unavailable. Recovery
differences must remain tested and documented. Source selection stays
snapshot-based and gate execution stays read-only.

Every `Source` carries UTF-8 content. Snapshot reading converts each current,
unchanged-evidence, baseline and deleted blob through its language's
`SourceEncoding`; `Utf8Encoding`, the default, accepts only valid UTF-8 unchanged.
For Git-backed reads (`read_index`, staged `sources` and `usage_sources`,
`baseline_sources` and `deleted_sources`), `snapshots.py` loads index or tree
entries once (`git ls-files --stage -z` or `git ls-tree -r -z`) and streams
exact blob bytes through `GitBlobReader` (`git_blobs.py`). `GitBlobReader`
lazily starts a single `git cat-file --batch` subprocess on the first `read()`,
routes child stderr to a reader-owned `tempfile.TemporaryFile()` to avoid
pipe-buffer deadlock while retaining diagnostics, validates each response header
and trailing newline, and closes stdin, reaps the subprocess and closes its
temporary stderr file on context exit (raising `GateError` on a non-zero exit
when no earlier exception is active).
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

`disabled_checkers()` and `disabled_rules()` consume those states uniformly.
`function_size` declares its five diagnostic IDs at its owner; it needs no special
branch in shared policy code. Rule implementations and built-in requirement
profiles reference the same definitions. Validation rejects duplicate names,
empty/duplicate diagnostic IDs, overlapping diagnostic ownership and differences
between registered checker names and the composed schema's field aliases.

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
