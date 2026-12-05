# Language and rule architecture

The architecture uses a common tree-sitter context, independently
registered languages and rules, typed grammar capabilities, and application-owned
required coverage. This document records the current architecture and its
compatibility behavior.

## Ownership and interfaces

| Boundary | Owner and contract |
| --- | --- |
| Language identity | `LanguageDefinition` declares an open identity and suffixes; required rules belong to an application profile |
| Parsing | `ContextParser` produces `TreeContext` backed by a concrete tree-sitter `Tree`; `.root` exposes its root `Node` |
| Grammar interpretation | Language adapters implement the consuming domain's narrow syntax protocols |
| Rule behavior | `RuleBundle` consumes `TreeContext` and declares identity, API version, diagnostic IDs and `RuleRequirements` |
| Checker configuration | Owner-local typed fragments declare schemas and identities; `policy.models.Checkers` explicitly composes them |
| Application policy | `AnalysisProfile` specifies required diagnostic coverage and explicitly unavailable optional analysis |
| Composition | `plugins/builtins.py` connects language adapters, shared rules and language-specific checks |
| Execution | `TypedAnalyzer` validates its composition, uses the session's parse and runs enabled bundles |
| Session lifetime | `AnalysisSession` owns exact snapshot parsing, reusable semantic evidence and session-scoped adapter instances created by `for_session()` within one execution |
| Registration | Language discovery and rule ownership are registered separately; `AnalyzerRegistry` validates composed analyzers |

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
explicitly, sessions reject a different policy, and a selected source snapshot
takes precedence over a reference with the same language and path.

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
declarations in the same file, together with `use` aliases rooted at those
paths. Everything else is treated as unknown, with two conservative exits that
both suppress false positives rather than guessing:

- **Unknown keyword-rooted paths**: when a `crate::`, `self::` or `super::`
  path cannot be confirmed through this file's inline `mod` declarations (for
  example through a `use` re-export, a glob import, or `super::` stepping past
  the file root), its final segment enters `ModuleUses.unresolved` and keeps
  every same-named declaration in that file reachable (not reported). Explicitly
  absolute `::`-prefixed paths do not enter `ModuleUses.unresolved`, so an
  unreached local function called only through a leading `::` path (such as
  `::api::work()` with `extern crate self as api;`) can still be reported; bare
  identifier calls imported via a glob do not enter `ModuleUses.unresolved`
  either—the shared index resolves them lexically, innermost scope first, so a
  glob-imported call usually binds correctly, yet when an enclosing module
  declares a same-named private function nearer than the glob's source the call
  binds to that nearer item (reporting the glob's source-module function that
  is actually called—whether declared at the crate root or in an inline
  module—as a false positive and leaving the unused nearer function unreported;
  an explicit import such as `use crate::h;` resolves correctly, see limit 1
  below).
- **Unconfirmed type annotations**: `result_type` (result position) and
  `parameter_annotation` (parameter position) withhold type evidence (`None`)
  when the annotation's outer type (looking through `&`/`&mut` and generic
  wrappers such as `A<T>`) is a qualified path whose intermediate segments do
  not descend through inline `mod` declarations in this file or whose terminal
  is not a directly declared type (`struct`, `enum`, `union` or `trait`) in the
  reached inline module (a terminal provided only via `pub use` / glob
  re-export, or matched only by a same-named `fn`, `const`, `static` or `mod`,
  gives no type evidence and stays unconfirmed), confirms to a `type` alias, or
  uses a bare name declared as a `type` alias or `use … as` rename in the same
  file. Member reads on that value therefore stay unresolved by member name
  instead of binding to a same-named local type.

Conditional compilation (`#[cfg(...)]` / `#[cfg_attr(...)]`) is not evaluated:
gated items and reads count as enabled, and same-named items in one container
resolve in source order. In lexical binding lookup (`_visible_binding`), value
bindings and `use` aliases compete innermost scope first and stop at the
innermost `mod` boundary (non-alias bare calls still resolve across `mod`
through the shared index), with any `let` visible at the query point taking
precedence over same-scope hoisted items (`fn`, `const`, `static`, tuple/unit
`struct` constructors) and `use` aliases regardless of source order.
`extern crate` declarations do not bind values (`binds_value` returns `False`),
braced `struct` declarations (`struct K { x: i32 }`) alongside `type`, `enum`,
`trait`, `union` and `mod` stay in the type namespace, a `use` alias whose
in-file target resolves to a type-only item has `binds_value=False` (when a
target module declares both a type and a value under one name, value lookup
selects the value item and `use path::{self}` / `use path::{self as k}` stays
type-only), and `impl`/`trait` member lists contribute no bare names while
associated `fn` declarations have `binds_value=False`.

Macro bodies stay untyped token trees: `macro_rules!` definition bodies are
skipped completely by read collection (so fields or methods referenced only
inside a macro definition body still report `unused.field` or
`unused.function`), whereas `.name` and `::name` member tokens inside macro
invocation arguments record unresolved member reads inside the `"rust"` interop
group; encoder calls and broad markers written inside macro invocations are not
inspected. For any macro invocation, inline format captures `{name}` as well as named
format width and precision parameters (`{v:width$}`, `{v:.decimals$}`, requiring
the `$` marker so plain format type letters such as `{v:x}` are not reads, and
skipping a `}` fill character written before an alignment such as
`{v:}>width$}`) in string literals count as reads of the visible value binding
at the call site (without subtracting explicit `name = …` arguments); on the
serialization side, named width/precision parameters are never treated as
captures and `}`-fill skipping is not enabled, so format-spec modifiers after a
`}` fill (such as `.*` in `{:}>.*}`) are not parsed while the argument before
`:` in `{v:}>5}` is still captured. Format and print macros
(`println!`, `print!`, `eprintln!`, `eprint!`, `format!`, `format_args!`) are
recognized solely by final path segment without modeling `macro_rules!`
shadowing; macro names—both bare (`work!()`) and qualified, whether
keyword-rooted, absolute or relative at any depth (`crate::work!()`,
`crate::m::work!()`, `self::m::work!()`, `facade::log::println!()`)—stay in the
macro namespace at every path level of the macro-name field (including
intermediate prefixes such as `crate::m` in `crate::m::work!()` and
`facade::log` in `facade::log::println!()`): they match macros only, never
count as value reads, unresolved member reads or call targets and never enter
`ModuleUses.unresolved`, while reads inside macro invocation arguments remain
unaffected. Loop labels
(`'label:`) are not value reads. Files declaring an
external submodule (`mod child;`) exempt private functions and methods declared
directly at file level or inside inline `mod`/`impl`/`trait` bodies as well as
all `struct`/`union` fields (including `pub`), without exempting nested
functions or named closures inside function bodies.

Session-scoped adapter instances are created through `for_session()`.
`AnalysisSession` caches one session-scoped instance per composed adapter
instance by object identity (holding the composed instance so dataclass-derived
adapters work without custom equality handling), calling `for_session()` once
per composed adapter per session. `RustSemanticSyntax.for_session()` returns a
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

Shared semantic analysis exposes eight narrow adapter hooks with safe defaults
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
isolation); and `BindingSyntax.result_type(node, declared)` separates a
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

### Rust name-resolution known limits

Twelve known Rust name-resolution, macro and changed-scope limits apply
(user-visible entries are also documented on the affected checker pages):

1. **Single-file analysis and keyword-rooted paths.** Each `.rs` file is
   analyzed independently: out-of-line modules (`mod child;` and
   `#[path = "..."] mod name;`), cross-file
   `crate::…` paths, `pub use` re-exports, glob imports (`use m::*;`),
   `extern crate self as name;` and explicitly absolute `::name::…` paths are
   not followed. Because out-of-line modules are not followed into their target
   file, private functions declared in that target file (for example `fn work`
   in `api.rs` included via `#[path = "api.rs"] mod internal;` from another
   file) can still be reported as `unused.function` when that file itself does
   not call them or declare an out-of-line submodule; non-keyword external
   crate imports (`use api as foreign;`, `extern crate api as foreign;`) never
   link to a sibling local `.rs` file of the same name. Only keyword-rooted
   paths (`crate::`, `self::`, `super::`)
   whose intermediate segments descend through inline `mod` declarations in the
   same file resolve to their target declaration. When a keyword-rooted path
   cannot be confirmed through this file's inline `mod` items (for example
   `crate::n::work()` through `mod n { pub(crate) use crate::m::*; }`,
   `self::run_task()` inside a module with `use super::*;`,
   `crate::via::hop::work()` where `via` comes from a `use` re-export, or
   `pub(crate) use crate::a::b;` when `a::b` is not an inline item), its final
   segment name is treated as used throughout the file (not reported).
   Explicitly absolute `::`-prefixed paths do not receive that final-segment
   exemption, so an unreached local function called only through a leading `::`
   path (such as `extern crate self as api; fn work() {} pub fn go() { ::api::work(); }`)
   still reports `unused.function` (a known false-positive limit).
   Bare calls imported through a glob do not enter `ModuleUses.unresolved`; the
   shared index resolves them lexically, innermost scope first. That usually
   binds correctly—for example when the glob-imported item carries visibility
   (`mod m { pub(crate) fn hidden() {} } use crate::m::*; pub fn go() { hidden(); }`)
   or when a submodule calls a parent module's private function via
   `use super::*;`—but when a module enclosing the call declares a same-named
   private function nearer than the glob's source (whether that source is the
   crate root or an inline module), the call binds to that nearer item,
   reporting the actually called function in the glob's source module as a
   false positive while leaving the unused nearer function unreported: in
   `fn h() {} mod k { fn h() {} pub mod j { use crate::*; pub fn go() { h(); } } } pub use k::j::go;`
   rustc calls the crate-root `h`, yet the crate-root `h` is reported as
   `unused.function` (false positive) while the unused `k::h` is not reported
   (false negative); an explicit `use crate::h;` resolves correctly (known
   under-reporting also applies when two inline modules both declare
   `pub fn hidden` and only one is glob-imported: the unused sibling is not
   reported).
2. **Files declaring an out-of-line module.** Whenever a file contains
   `mod child;`, private functions and methods declared at file root or inside
   inline `mod`/`impl`/`trait` bodies, as well as all `struct` and `union`
   fields (including `pub`), are not reported. Nested functions and named
   closures inside function bodies are still checked.
3. **Conditional compilation is not evaluated.** Every `#[cfg(…)]` and
   `#[cfg_attr(…)]` item (including `#[cfg(any())]`, `#[cfg(test)]` and feature
   predicates) is treated as enabled, so calls and field reads inside them still
   count (not reported). When `cfg`-gated same-named items coexist in the same
   container, all of them participate in lookup and keyword-rooted paths bind to
   the **first** declaration in source order, which can shift or add
   diagnostics: for example,
   `#[cfg(windows)] mod sys { pub fn f() -> i32 { 1 } } #[cfg(unix)] mod sys { pub fn f() {} }`
   resolves `crate::sys::f();` to the first `sys` and warns `unused.return`, and
   `mod m { #[cfg(any())] fn h() {} fn h() {} pub fn run() { self::h(); } }`
   binds to the first `h` and reports the second `h` as `unused.function`.
4. **Type aliases and unconfirmed type paths are not followed.** A parameter or
   return type annotation written with a local `type` alias (`type A = B;`
   followed by `A`), a `use … as` rename (`use crate::C as B;` followed by `B`),
   or a qualified path not confirmed to a directly declared type (`struct`,
   `enum`, `union` or `trait`) through this file's inline `mod` declarations
   (`A::L`, `other::m::T`, or `crate::api::Row` when `api` exposes `Row` only
   through `pub use crate::source::*;`—even if `api` also declares a same-named
   `fn`, `const`, `static` or `mod`, which gives no type evidence) provides no
   type evidence: member reads
   through it are not attributed to any type and stay unresolved by member name,
   so same-named fields and methods are **not reported** (and unconverted
   callback parameters annotated with qualified or renamed `serde_json::Value`
   spellings do not report `type.boundary`, while `type.broad` still reports
   them). `Self` is resolved to the `impl` type only when written as bare
   `Self` or a reference form (`&Self`, `&mut Self`, `&'a Self`, `&&Self`);
   wrapped forms such as `Wrap<Self>` and `Option<&Self>` keep their outer type
   as written.
5. **Member reads with unknown receiver type.** When a receiver's type cannot be
   determined—such as generics, trait objects, pattern bindings, or `.name` /
   `::name` tokens inside macro arguments—the member name is treated as read
   across Rust files, so same-named Rust fields and methods are not reported.
   This uncertainty **never affects files in other languages**.
6. **Same-scope value and type collisions.** Within one scope, a function shares
   a single symbol slot with a same-named `mod`, type, `extern crate` or
   type-only `use`, so the later declaration overwrites the earlier one; raw
   identifiers `r#p` and `p` are treated as distinct names; and block-local type
   items (`struct`, `enum`, `trait`, `union`, `mod`) as well as associated
   `const` items still participate in bare-name lookup.
7. **Macros.** Macro bodies are not expanded. `macro_rules!` definition
   bodies are skipped completely by read collection—tokens such as `$s.secret`
   or `Type::method(...)` inside a definition body neither count as reads nor
   contribute unresolved member reads—so fields or methods referenced only
   inside a macro definition body are **still reported** (`unused.field` /
   `unused.function`), for example `secret` in
   `macro_rules! peek { ($s:expr) => { $s.secret }; }`. Only `.name` and
   `::name` tokens inside macro **invocation arguments** contribute unresolved
   member reads under limit 5 (so `println!("{}", s.secret)` does not report
   `secret`). For any macro invocation, inline `{name}` captures and named
   format width or precision parameters (`{v:width$}`, `{v:.decimals$}`,
   requiring `$` and skipping a `}` fill character before an alignment such as
   `{v:}>width$}`) inside string literals count as reads of the visible value
   binding at the call site (on the usage-read side only: on the serialization
   side, named width/precision parameters are never treated as captures and
   `}`-fill skipping is not enabled, so format-spec modifiers after a `}` fill
   such as `.*` in `{:}>.*}` are not parsed while the argument before `:` in
   `{v:}>5}` is still captured); even when the same call passes an explicit `name = …` named
   argument, `{name}` still counts as a read, so an actually unused `p` in
   `println!("{p}", p = 7)` is **not reported** (under-reporting). Format and
   print macros are recognized solely by final path segment without
   distinguishing a locally redefined macro of the same name: its `name = …`
   argument name is not counted as a read, so a call without `{p}` in the format
   string (such as `println!("{}", p = 7)` invoking a local `println!` whose
   macro body actually reads `$v`) can still report `unused.parameter`. Macro
   names—both bare (`work!()`) and qualified, whether keyword-rooted, absolute
   or relative at any depth (`crate::work!()`, `crate::m::work!()`,
   `self::m::work!()`, `facade::log::println!()`)—stay in the macro namespace
   at every path level of the macro-name field (including intermediate prefixes
   such as `crate::m` in `crate::m::work!()` and `facade::log` in
   `facade::log::println!()`): they match macros only, never count as value
   reads or unresolved member reads, never match or consume same-named
   functions or values and never enter `ModuleUses.unresolved`, while reads
   inside macro invocation arguments remain unaffected.
8. **Assertion macro recognition.** `assert!`, `assert_eq!`, `assert_ne!`,
   `debug_assert!`, `debug_assert_eq!` and `debug_assert_ne!` are recognized by
   final path segment (`std::` and `core::` prefixes match as well); locally
   redefined macros with those names are not distinguished.
9. **`unused.return` scope.** Discarded-result warnings apply only to functions
   with a declared non-unit return type (or proven non-unit value bodies),
   judging the written return annotation without inspecting `async`,
   `#[must_use]` or type-alias targets. Two opposite limitations result:
   discarding the `Future` of an unannotated `async fn` (`async fn work() {}`
   followed by `work();`) or a value from a `#[must_use]` function without a
   return annotation is **not reported** (under-reporting), whereas a unit
   return type written through a type alias (`type U = (); fn f() -> U { () }`)
   is treated as non-unit and **still warns** `unused.return` when discarded.
10. **Callable spellings and alias depth.** Two distinct limits apply:
    parenthesized `transmute` calls (`(std::mem::transmute)(x)`) are not matched
    by the `type.assertion` callee check (which requires a direct identifier or
    path in the callee slot without unwrapping parentheses), so they are not
    reported, whereas path spelling itself unwraps parentheses so parenthesized
    serialization calls such as `(serde_json::to_string)(x).unwrap()` still
    report `type.broad` and `(std::fs::write)(…)` is still recognized as a
    permitted output; separately, value alias chains exceeding the 64-step
    path-spelling budget (counting each syntax unwrap and each alias hop) yield
    no resolved path spelling, so path-based type diagnostics (`type.broad` and
    `type.assertion`) do not report once the budget is exhausted.
11. **Extreme syntax nesting.** Deeply nested expressions or blocks (roughly
    300+ levels, such as a thousand-term `1 + 1 + …` expression) exceed the
    interpreter recursion limit and fail the run with exit code 2. This limit
    is shared across all seven built-in analyzers.
12. **Changed-mode diagnostic scope (`--base` / `--staged`).** In changed modes,
    every direct item declared inside an `impl`, `trait` or inline `mod` body
    (excluding comments and outer attributes)—including methods, functions,
    associated `const`/`type` items, `static` items, multi-line `use`
    declarations and `struct` declarations with their fields—is an independent
    incremental unit, so editing any line of one direct item selects only that
    item (without treating arbitrary nested expressions as separate units);
    editing a block header (from its keyword through the line containing its
    opening `{`, including any trailing comment on that line) selects the whole
    block; adding or editing only an outer attribute line (such as `#[test]` or
    `#[repr(C)]`) or a standalone doc-comment line above an item does not select
    the item (its diagnostics appear under `--all` or when the item itself is
    edited); and top-level items outside those blocks follow the shared
    root-statement and header rules.

Unscheduled architectural follow-ups: isolating the six other built-in
analyzers into per-family interop groups (`python`, `go`, `java`, and
`ecmascript` for JS/TS/TSX) alongside `"rust"`; replacing recursion in shared
`semantics/aliases.py` with a fixed step budget; making shared
`semantics/index.py` declaration traversal iterative to lift limit 11; and
adding a shared scope hook separating match range from selected extent so
outer-attribute and block-header edits in Rust (limit 12) can be scoped
independently.

Offline verification and corpus boundaries: Pluvy runs offline on tree-sitter
grammars without invoking `rustc`, `cargo` or external crate registries. Real
third-party crate corpora are obtained externally outside the repository and
analyzed offline against static source snapshots, and regression fixtures that
reference external crates or unstable syntax cannot be compiled standalone
without those dependencies. In the offline audit snapshot (not a permanent
fixture count), collecting unique `Source(..., Language.RUST)` snapshots across
the repository's test suite yielded 1,027 snapshots; compiling them offline
with `rustc 1.91.1 --edition 2024 --test --emit=metadata` (so `#[test]` bodies
are type-checked rather than skipped) compiled 624 cleanly (including 45/45
snapshots containing a literal `#[test]` attribute) and classified the
remaining 403 failures as 310 external-environment-only observable diagnostics
(meaning only missing external crate or import diagnostics were observed
offline, without promising that those snapshots would compile once real
dependencies are supplied), 0 positive-fixture errors, and 93 intentionally
invalid, unstable-syntax (`if let` match guards on stable rustc 1.91.1),
single-file modeling (such as standalone out-of-line `mod` fixtures) or
syntax-recovery fixtures. A supplementary stub-backed check (840 passing / 187
failing, with 91 remaining independent stub diagnostics classified as 53
stub-signature mismatches, 37 deliberate fixtures, 1 stub-shape boundary and 0
positive-fixture errors) is bounded to those synthetic stubs rather than real
dependency compilation: the `serde_json` stub omits `Serialize`/`Deserialize`
trait bounds (so bare `struct User;` fixtures are not type-checked against real
derives), and `vendor_api` is a fictional crate whose fixtures assume
conflicting return signatures. That offline audit does not claim that all 1,027
snapshots compile standalone or under full real dependencies.

## Shared alias and output analysis

`semantics/aliases.py` owns stable callable/module alias resolution and constructor
provenance. `NameSyntax` supplies transparent grammar expressions, imported-name
identity and recognized built-ins. Resolution uses the canonical semantic index;
cycles, shadowing and multiple assignments do not become guessed destinations.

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
session's existing context and boundary index.

Current serializer adapters cover Python `json.dumps` plus pydantic
`dump_json`/`model_dump_json` member names, JavaScript/TypeScript/TSX
`JSON.stringify`, imported Go JSON Marshal/MarshalIndent, selected imported
Gson/Jackson Java serializers and Rust `serde_json` `to_string`/`to_string_pretty`/
`to_vec`/`to_value` paths (spelled through `use` aliases or directly). Exact scoped
instance outputs are available in Python, Go, Java, JavaScript, TypeScript and TSX;
Rust does not recognize instance outputs. Java interprets
invocation nodes and functional-interface fields; Go supplies the proven first
payload binding of a byte/error result; Rust spells qualified paths through
`RustPathNames` and treats `println!`/`print!`/`eprintln!`/`eprint!`
arguments (matched by final path segment, including inline format captures and
explicit named arguments), receiver-proven `std::io::stdout()`/`stderr()`
(including single-assignment locals, `(&mut io::stdout()).write_all`, and
`std::io::Write::write_all`/`write` when argument `0` is a proven
`stdout()`/`stderr()` receiver, optionally `.lock()`) and
`std::fs::File::create(...)` `write_all`/`write` writers (after unwrapping the
`Result`, such as `std::fs::File::create("event.json")?.write_all(...)` or
`std::fs::File::create("event.json").unwrap().write_all(...)`, including
single-assignment local handles, but not as `std::io::Write::write_all`/`write`
trait receivers), and
`std::fs::write` payload slots as terminal outputs, following a carrier directly
through `?`, `.await`, zero-argument `.unwrap()`, single-argument `.expect(...)`
(calls with other argument counts such as `.unwrap(1)`, `.expect()` or
`.expect(a, b)` are not transparent, including inside macro arguments where
top-level argument groups decide arity, so `p.expect(msg())` is permitted;
`.map_err(...)` is also not transparent), borrows, parentheses and `as`
conversions
without treating arbitrary `Write` calls, memory buffers, `OpenOptions`,
`tokio::fs::*`, literal containers or derived values as outputs.
Shared flow checks that binding's every read and leaves sibling error results
independent. Exact supported signatures and conservative limits are documented in
[Serialization boundaries](serialization-boundaries.md#source-owned-instance-output-callbacks).

## Shared guarded projection analysis

`GuardedProjectionRule` consumes the language-owned `ProjectionSyntax` capability
and existing session semantic index. `semantics/projection/` owns checker options,
binding identity, candidate evidence and consecutive-region clustering.
`languages/projection_syntax.py` shares the grammar operations, and each language
supplies its predicate and construction interpretation through `ProjectionSyntax`.
Language code cannot import the projection rule implementation; shared matching
imports no language implementation and selects no language identity. Built-in
composition requires this diagnostic for Python, Go, Java, JS, TS, TSX and Rust, and a
new language must supply equivalent adapters and behavioral tests before claiming
coverage. Exact syntax coverage and conservative limits are documented in
[the guarded projection checker reference](../.agents/skills/pluvy/references/checkers/structure.guarded_projection.md).

## Changed-scope capability

`Source.changed_lines` is `None` for a full audit and a concrete frozen set for
changed snapshots, including deletion anchors. Built-in analyzers receive a `ScopeSyntax` adapter through
`TypedAnalyzer.scopes` (Rust registers `RustScopes` in `languages/rust/change_scopes.py`,
overriding `definition` and `header_end` so every direct item inside an
`impl_item`, `trait_item` or inline `mod_item`—excluding comments and outer
attributes—forms an independent incremental unit, `header_end` ends on the line
containing the opening `{` so block-header edits through that line and any
trailing comment select the whole block while blank lines or comments on later
lines inside the body do not, and standalone outer-attribute or doc-comment
edits do not select the following item; see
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
`ContextParser` with the same `TestSyntax` used by `TestIntegrityRule`. The gate
itself imports no snapshot, language or plugin module: reading baseline blobs
belongs to `snapshots.py`, and parser/syntax assembly belongs to application
composition.

`plugins/builtins.py` exposes `builtin_deletion_gate()`, symmetric with
`builtin_registry()`. It iterates `builtin_languages()`, attaches each plugin's
parser, and selects the matching `TestSyntax`; TypeScript and TSX reuse
`JavaScriptTestSyntax`, and Rust binds `RustTestSyntax`, whose candidates are
`#[test]` (and `*::test`) functions whose file matches the shared test paths (the
default globs cover `tests/*` and `*/tests/*`, so inline `#[cfg(test)] mod tests`
modules under `src/` are not checked by `test.integrity` or `test.deletion` unless
those source paths are added to `paths`). The private bindings container implements
`BaselineParsing`. Gate bindings are fixed to the built-in language set: a custom
`AnalyzerRegistry` passed to `main(..., analyzers=...)` does not participate in
gate composition, so a deleted file in a language outside that set is selected
from the diff but has no binding and is skipped silently. The gate is not
registered by any analyzer, so
`AnalysisProfile.required_rules` does not apply to it; this is a deliberate,
documented exception for run-level checks. Its single diagnostic remains part of
the policy switch, and `enabled: false` skips the gate.

`cli.py` invokes the gate only for `--base` and `--staged`. It reads changed
paths, asks the gate for current changed test candidates, reads their baseline
blobs, collects deleted-file baselines, then merges the returned findings with
analyzer findings under the same sort key. `--all` never activates the gate.
Deleted files are not analyzed inputs, so report `files` counts current selected
sources only; deletion findings are file-scoped and anchored at line 1, column 1.
Infrastructure failures such as an unmerged staged index or a non-UTF-8 baseline
blob fail closed through the existing CLI error path.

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
