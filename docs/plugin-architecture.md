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
attaches only directly declared methods to an `impl` type, resolves `self` receivers
and associated functions (including `Self::new()`) against that `impl` type, replaces
`Self` (including nested annotations such as `&Self`, `&mut Self`, `Option<Self>`
and `Box<Self>` when the outer type is not declared in the same file, while a
locally declared outer struct keeps that outer type as owner—both outer-type
and alias-target same-file checks inspect declarations across the file—and
`type` aliases start from the annotation's enclosing scope, stop at the
innermost inline `mod` boundary (an inline `mod` neither exports its aliases to
outer annotations nor inherits parent-module names), also include in-file `use`
names whose target resolves to a type declaration in the same file (so a
block-scoped `use crate::C as Key;` shadows an outer `type Key = B;` and
attributes field reads to `C`), and follow alias chains by
resolving each hop's right-hand name in the scope that declares that alias—with
any type-namespace item (`struct`, `enum`, `trait`, `union`, `type`, `mod`) in
a scope deciding that name (following an alias or stopping at a non-alias item)
and cycle detection tracking declaration identity rather than bare name—to the
actual field owner declared in the same file, so `h: &Twice<Self>` with
`type Alias<T> = Wrap<T>; type Twice<T> = Alias<T>;` behaves identically to
`h: &Wrap<Self>`, a block-scoped `type Target = B;` does not redirect a
file-level `type Chain = Target;` away from `A`, a block-scoped `struct Key`
shadows an outer `type Key = B;`, an alias declared inside a nested `mod` does
not apply to outer annotations, a block-scoped `type X = Y;` still reaches `S`
through outer `type Y = X; type X = S;`, and associated types inside
`impl`/`trait` bodies stay with their owner rather than joining module-level
bare type names), binds pattern introducers (`let`, `for`, `while`, `loop`,
`if let`, `match` arms, closures) as lexical declarations (same-scope `let`,
`if let`, `while let`, `let`-`else`, `let` chains with binding leaves, and
`match` arms whose guard contains a `let` condition open sequential scope
regions visible only to subsequent siblings through the shared
`sequential_scope` hook—`let_chain` is a sequential node whose bindings nest in
evaluation order across later conditions and operands of the chain as well as
the guarded branch or loop body and stay hidden from
`else`, a `match_pattern` with a `let` guard sequences the arm pattern first,
then each guard operand seeing only earlier completed `let` bindings in that
guard, and finally the arm body inheriting the guard's final bindings, and
`captured_pattern` bindings such as
`let y @ Some(x) = d else { return; };` enter the same region; plain `let`
initializers stay in the enclosing scope through the sequential mechanism
itself, `scope_exterior` places `for` iterables, the first `let` value of an
`if let`/`while let` chain, `if` `else` branches and item name nodes
(`fn`, `struct`, `enum`, `trait`, `union`, `mod`) in the enclosing scope before
the node's own bindings (no longer including `match` arms) so
`crate::h` and aliases resolve to the function symbol rather than a same-named
parameter, and `hoisted` keeps inner items visible across the block; see
[`unused.parameter`](../.agents/skills/pluvy/references/checkers/unused.parameter.md)),
treats `const_item`/`static_item` in any scope as non-fields, and treats fields of
`#[derive]` items (including single-level `#[cfg_attr(..., derive(...))]`) and
non-wildcard struct pattern bindings as read.

Qualified type paths and alias chains resolve in three ways—to a declaration
confirmed in the same file, leaving the file (falling back to the final
segment), or stopping inside the file—so a parameter annotation gives no type
evidence, a result annotation still declares a value but gives no type evidence
for member reads of the result, and a `let` annotation still passes its written
bare name to the shared index (known limit). An explicitly absolute
`use ::name::…` (including groups such as `use ::{name::m::T}`) leaves the
file and falls back to its final segment unless the file's root declares
`extern crate self as name;`, where it resolves from the crate root. Because
the file cannot tell which namespace an external item occupies, an explicitly
absolute external `use` of a first segment that an outer item list also binds
(a declared `mod`, an `extern crate self`, a `use` that names an `extern crate`
item, or a type-binding `use`) makes the type path stop instead of leaving the
file, and so does an active glob anywhere along the same lookup, even without
such an outer binding; an outer direct `extern crate other as name;` for
another crate binds no type the file confirms, so the path keeps its external
reading. A type parameter of an outer item does not count as an outer binding
(known limit). An explicit `use` that binds a first segment only as a value,
together with an active glob `use …::*;` anywhere along the same outward
lookup, makes a type path stop, because the file never expands a glob; a glob
alone keeps the lookup going. An active `extern crate self as name;` in any
item list, blocks included, binds `name` to the crate root there, and a `use`
that names an `extern crate` item imports a type: `extern crate self` stays at
the crate root and any other crate leaves the file. An active glob in an inner
item list may bind ahead of such a crate item, so a first segment an outer item
list binds through `extern crate self`, through a `use` of an `extern crate`
item, or through an absolute alias of the file's own crate
(`use ::own_name as a;`) stops when an inner item list along the lookup imports
a glob; an outer direct `extern crate other as name;` for another crate binds
no type the file confirms, so the path keeps its external reading. When a
result annotation's alias chain stops inside the file, the function still
declares a value (discarding the result still warns and a typed converter still
counts) but its result gives no type evidence, so `make().v` and
`let t = make(); t.v` are recorded as unresolved reads instead of reads of a
same-named in-file type.

Macro bodies stay untyped token trees:
a member token written after `.` or `::` inside `println!`-style invocations is
recorded as an unresolved member read so same-named members are not reported, but
encoder calls written inside macros are not recognized. Standard format and print
macro identity is resolved at each call site and shared across format-label
recognition, named-argument capture override and print-output classification
(replacing the earlier whole-file scan on the output side): two-segment
`std::`, `core::` or `alloc::` paths (including leading `::` and ignoring
whitespace between segments) always keep standard macro identity, while a bare
`println!`/`print!`/`eprintln!`/`eprint!`/`format!`/`format_args!` is treated
as a custom macro only when a same-named `macro_rules!` is in textual scope at
the call site (from its definition to the end of its enclosing module or block,
including later inline submodules, or exported from a preceding
`#[macro_use] mod` recursively; definitions written after the call do not shadow
it, and macro path imports such as `use crate::custom as println;` or a local
`mod std` shadowing `std::` paths are not modeled). `package()` returns the file
path (following Python's precedent rather than Go's), and `module_names` uses the
extension-stripped file path, so paths do not link across separate snapshots. Within
a single file, inline `mod` blocks are owned scopes (so an unresolved same-named
member read defers members inside them, as in types), and `crate::`, file-root
`self::`, inline `mod` `super::`/`self::` paths (including repeated `super::` and
`mod_item.body` lookups) and `use super::name`/`use crate::name` bindings (including
groups and aliases such as `use super::h as alias` and `use crate::m::k as mk`)
resolve by target declaration identity directly into call resolution—so same-named
shadowing inside an inline `mod` does not hijack `crate::h()`; `use` resolution
inspects all same-named items in the target module by namespace—when a target
module declares both a type and a value under one name (such as
`pub type Both = u16; pub fn Both() {}`), value classification treats the import
as binding a value and type-alias lookup selects the type item regardless of
declaration order (same-scope `struct`/`enum`/`trait`/`union`/`mod` + `fn`
collisions in the shared index remain subject to the single-slot limit below),
`use path::{self as k}` (and `use path::{self}`) imports only the parent item in
the type/module namespace without binding a value, and intermediate path segments
descend only through `mod` items (so a preceding same-named `fn` does not block
resolution). A path or `use` written under a `#[cfg(any())]` item is removed
with it: it neither reaches the declaration it names nor keeps a same-named
live declaration reachable, so
`#[cfg(any())] mod off { fn go() { crate::live::work(); } }` and
`#[cfg(any())] use crate::v as a;` no longer keep `work` or `v` alive. A
keyword-rooted path whose container the file confirms but whose final segment
it does not, such as a re-export, keeps only that container's same-named
declarations reachable
(`mod a { pub type Both = u16; pub fn Both() {} } mod b { pub use crate::a::Both as k; } fn k() -> i32 { 17 } pub fn f() { use crate::b::k as m; m(); }`
reports the root `fn k` unused, as rustc does). In lexical
binding lookup (`_visible_binding`), value bindings compete innermost scope
first and stop at the innermost `mod` boundary (non-alias bare calls still
resolve across `mod` through the shared index), with any `let` visible at the
query point taking precedence over same-scope hoisted items (`fn`, `const`,
`static`, tuple/unit `struct` constructors) and `use` aliases regardless of
source order; `extern crate` declarations (with or without an `as` alias, such
as `extern crate core as k;` or `extern crate serde_json;`) do not bind values
(`binds_value` returns `False`), so bare value references (`k()`, `let _ = k`)
skip them while the shared index retains their crate symbol and `in_annotation`
treats path roots as non-value lookups so qualified paths such as
`k::ptr::null::<u8>()` and `sj::to_string(&1)` resolve to them; tuple and unit
`struct` constructors
(`struct K(i32);`, `struct K;`) live in the value namespace, whereas only
braced `struct` declarations (`struct K { x: i32 }`) alongside `type`, `enum`,
`trait`, `union` and `mod` stay in the type namespace and do not shadow value
names; a `use` alias whose in-file target resolves to a type-only item does not
participate in value resolution, and format-capture lookup uses value-namespace
lookup (`value=True`) so an inner type-only import (`use crate::Ty as p;`) does
not intercept `println!("{p}")` from an outer encoded binding; in lexical
binding competition (`_visible_binding`), type member lists (`impl` and `trait`
bodies uniformly) contribute no bare names, and in the shared index associated
`fn` (via `binds_value=False`) and associated `type` are reachable only through
`Self::`/`Type::` rather than by bare name—so bare `k()` inside an `impl` or
`trait` default method reaches a module-level `fn k` or `use` alias (for
associated `const` in the shared index, see
[Rust name-resolution known limits](#rust-name-resolution-known-limits));
guarded-condition (`if let`/`while let`) bindings stay
visible in the guarded branch and in later conditions and operands of the same
`let` chain (not in `else` branches or a condition's own initializer), while a
nested `if` expression used as a condition does not export its bindings to the
outer `if`, and a `match` arm with a `let` guard sequences the arm pattern
first, then each guard operand seeing only earlier completed `let` bindings in
that guard, and finally the arm body inheriting the guard's final bindings
while `let` bindings inside a plain block within a guard stay confined to that
block; and downstream checks such as
`unused.return` match bare and turbofish calls. Paths whose `super::` steps past the file
root (such as root-level `super::name` or `super::super::name` inside a one-level
module) stay unresolved and apply a conservative whole-file final-segment exemption
by name without producing `unused.return`. Files declaring an external submodule
(`mod child;`) exempt private functions and methods declared directly at file level
or inside inline `mod`/`impl`/`trait` bodies as well as all `struct`/`union` fields
(including `pub`), without exempting nested functions or named closures inside
function bodies. Session-scoped adapter instances are created through `for_session()`.
`AnalysisSession` caches one session-scoped instance per composed adapter
instance by object identity (holding the composed instance so dataclass-derived
adapters work without custom equality handling), calling `for_session()` once
per composed adapter per session. `RustSemanticSyntax.for_session()` returns a
fresh instance per `AnalysisSession` whose `ImportEvidence`, `ModuleUses`,
`RustTypeAliases` and expanded `use`/declaration (`_expanded`) caches are plain
dictionaries keyed by snapshot root (`context.root.id`) and released with the
session, while the composition-time instance holds no per-snapshot evidence.
Both `import_evidence` and alias evidence (`_scoped_aliases`) share that
per-snapshot expanded table, semantic alias target lookup reuses
`ImportEvidence.aliases`, and lexical binding competition
(`bindings._visible_binding`) receives the session's `ImportEvidence.values`
instead of re-expanding `use` declarations directly; `_expand_use` is held only
by `RustImports`, `RustConsumedFields` and `imports` (expanded once per snapshot
per declaration). `exported` keeps
`pub`/`pub(crate)` items, attributed items, trait impl methods and root `fn main`
outside `lib.rs`, while `implicit_use()` exempts `_`-prefixed names, matching
rustc's own dead-code conventions. Rust registers no failure-flow rule because it
has no exception handlers.

Shared semantic analysis exposes seven narrow adapter hooks with safe defaults on
`SemanticNodes` so existing languages retain unchanged behavior:
`BindingSyntax.sequential_scope(node)` defaults to `False` (when `True`, a
declaration, `let` condition/chain with binding leaves, or `match_pattern`
whose guard contains a `let` condition opens a new scope
region so its targets
become visible only to subsequent siblings and guarded branches);
`BindingSyntax.scope_exterior(node)` defaults to `()` (subtrees inside a
scope-owning node placed in the enclosing scope before the node's own bindings,
including in Rust `for`
iterables, the first `let` value of an `if let`/`while let` chain, `if` `else`
branches and item name nodes);
`BindingSyntax.hoisted(node)` defaults to `False` (items declared in the
enclosing block scope across sequential regions);
`BindingSyntax.binds_value(node)` defaults to `True` (a declared name is
visible to bare value references; Rust returns `False` for associated functions
inside `impl`/`trait` bodies, for `extern crate` declarations—with or without
an alias—and for `use` imports whose in-file target is
type-only, so `SemanticIndex.lookup(name, scope, value=True)` skips them for
value references while type references and path roots via `in_annotation` still
resolve, with
`tests/test_value_binding_names.py` guarding unchanged behavior across the six
other languages);
`SemanticSyntax.configured_import(entry, context)` defaults to exact module
matching (`entry.module in context.policy.third_party_modules`), letting Rust
keep keyword roots (`crate`, `self`, `super`, including whole-root aliases)
internal while extending a configured external crate root to its imported
sub-items; `SemanticSyntax.for_session()` defaults to returning `self` for
stateless adapters while letting stateful adapters keep per-snapshot caches
inside the active `AnalysisSession`, cached by composed adapter instance
identity; and `BindingSyntax.result_type(node, declared)` separates a function's
declared result from its type evidence.

`BindingSyntax.result_type(node, declared)` defaults to returning `declared`
itself. A function's `Symbol.annotation`/`annotation_text` keep the result it
declares, which the result contracts (`has_result`, `call_result`,
`concrete_result`, the typed-converter reading in boundary evidence, and
`unused.return`) read as proof that a call yields a value;
`Symbol.result_type` is the evidence the index derives the function's
`type_name` and `class_scope` from, and `Symbol.type_evidence()` returns it for
a function and `annotation` for every other declaration. The index calls the
hook only when a result is declared, so an undeclared result never has type
evidence. Rust returns `None` when the result's alias chain stops inside the
file, so a member read of that result stays unresolved instead of binding to a
same-named in-file type, while the discarded-result warning and the
typed-converter reading stay unchanged; `tests/test_result_type_evidence.py`
guards unchanged behavior across the six other languages.

### Rust name-resolution known limits

Twenty known Rust name-resolution limits, scope boundaries and verification
gaps apply (the first three share the same underlying `SemanticIndex`
constraints, and user-visible entries are also documented on the affected
checker pages):

1. **Raw identifiers**: the shared `SemanticIndex` keys declarations and
   references by source spelling without stripping `r#`, so `r#p` and `p` do
   not match across value reads, format captures or parameter checks (producing
   both false positives and false negatives; raw-identifier format labels
   `r#name = ...` are already normalized to `name`).
2. **Same-scope value and type collisions**: each `Scope.symbols` maps one name
   to a single symbol slot regardless of namespace, so when a function coexists
   in the same scope with a type-only `use` alias, `mod`, braced `struct`,
   `enum`, `trait`, `union` or `extern crate` of the same name, bare-call
   attribution depends on declaration order (the later declaration overwrites
   the slot). Likewise, path roots use non-value (`in_annotation`) lookup so
   they can reach `binds_value=False` entries such as `extern crate` without
   counting as value reads, but non-value lookup returns the innermost symbol
   of that name rather than skipping value-only symbols, so a same-named value
   in an inner scope or declared after `extern crate` in the same scope can
   still shadow the path root.
3. **Block-local type-namespace items and associated `const`**: `enum`,
   `trait`, braced `struct`, `union` and `mod` declarations directly inside a
   block, as well as associated `const` items inside `impl` or `trait` bodies,
   remain bound with `binds_value=True` in the shared index and still
   participate in bare value lookups (including bare `fn` calls and format
   captures).
4. **Conditional compilation (`cfg`)**: only an empty `cfg(any())` (an outer
   attribute, or an inner `#![cfg(any())]` that starts a module) marks an item
   as never enabled; every other predicate, including `not(...)`, `all()` and
   features, is not evaluated, and the item counts as enabled.
5. **Out-of-line module files as crate roots**: each file is analysed as its
   own crate root, so `extern crate self as name;` in an out-of-line module
   file (`mod part;` → `part.rs`) makes the following start at that file's root
   instead of the real crate root: a bare `name::…` or `::name::…` path, and
   the imports `use ::name::local as binding;`,
   `use ::name::{local as binding};`, `use ::{name::local as binding};`,
   `use ::name as binding;`, a block-local `extern crate self as binding;`, and
   `extern crate self as own; use self::own as binding;`.
6. **Nested `extern crate self` prelude lookup**: a root
   `extern crate self as name;` makes `::name::…` and the root's own `name::…`
   start at the crate root, but a plain `name::…` written inside a nested
   module that does not declare it is treated as leaving the file, although
   Rust also finds it through the extern prelude.
7. **Re-exports in qualified paths**: a `use` re-export in the middle of a
   keyword-rooted qualified value path (`crate::via::hop::work()`) leaves the
   container unconfirmed, so the final name stays reachable across the file; a
   plain-rooted path (`via::hop::work()`) is not read as module evidence and
   reports the root function. A `use` re-export as the final segment of a path
   whose container the file confirms confines the name to that container. A
   type path stops at a middle re-export and at a chained or unconfirmed final
   re-export; a single in-file `use` re-export at the final segment is followed
   (`struct L { v: bool } struct R { v: i32 } mod via { pub(crate) use crate::R as L; } pub fn read(x: &crate::via::L) -> i32 { x.v }`
   reads `R.v`).
8. **Glob imports**: glob imports are never expanded or followed: a glob alone
   binds no type first segment; together with a value-only explicit import of
   the same name along the lookup it makes the path stop; an inner glob makes
   an outer crate-item binding (`extern crate self`, a `use` of an
   `extern crate` item, or an absolute alias of the file's own crate) stop,
   while a direct `extern crate other as name;` for another crate keeps its
   external reading; and a value path whose confirmed container
   imports a glob still keeps only that container's same-named declarations
   reachable, so the function the glob actually reaches can be reported unused
   although it is called. Representative shapes include:
   `fn run_task(){} mod portal{use super::*; pub fn go(){self::run_task()}} pub fn entry(){portal::go()}`;
   `fn run_task(){} mod portal{pub(super) use super::*;} pub fn entry(){crate::portal::run_task()}`;
   `mod area{fn run_task(){} pub mod portal{use super::*; pub fn go(){self::run_task()}}} pub fn entry(){area::portal::go()}`;
   `fn run_task(){} mod portal{pub(super) use super::*;} mod second{pub fn go(){super::portal::run_task()}} pub fn entry(){second::go()}`;
   `fn k() -> i32 { 1 } mod b { pub use super::*; } pub fn f() -> i32 { crate::b::k() }`;
   the same with `pub(crate) use super::*;` reached through
   `use crate::b::k as m; m()`, through a sibling module's `super::b::k()`,
   from a nested module's `self::b::k()`, or beside a second, really dead
   `fn j` that is still reported; a glob chain or a re-export inside the glob's
   target
   (`fn run_task() {} mod mid { use super::*; pub(super) mod portal { use super::*; use live::*; mod live { fn run_task() {} } pub(crate) fn go() { self::run_task() } } } pub fn entry() { mid::portal::go() }`);
   a glob rooted at a `use` alias or an `extern crate self` name; an external
   glob beside an in-file `use crate::*` chain; and an explicit type-only
   import of the name beside the glob. A function that is really dead behind
   such a glob is still reported (and when the only caller itself is dead, as
   in
   `fn run_task(){} mod portal{pub(super) use super::*;} mod second{pub fn go(){super::portal::run_task()}}`,
   reporting the root `run_task` matches rustc while `pub fn go` is not a
   candidate).
9. **Relative `use` classification**: a relative `use` is classified, not
   resolved: when rooted at an inline `mod` visible at the `use`, it stops;
   when rooted at any other name, including one that another `use` brought in,
   it is treated as leaving the file and falls back to its final segment.
10. **Aliases inside generic wrappers or tuples**: an alias written inside a
    generic wrapper or a tuple (`Box<Alias>`, `(&Alias, i32)`) is not followed;
    the shared index binds the bare inner name to a same-named type anywhere in
    the file.
11. **Stopped `let` annotations**: when the alias chain of a `let` annotation
    stops, the written bare name still goes to the shared index, which can bind
    it to a same-named type elsewhere in the file (result annotations no longer
    do).
12. **Inner glob vs. outer non-crate bindings**: an inner active glob does not
    shadow an outer declared `mod`, keyword-rooted `use` of a regular `mod`
    (`use crate::b as a;`) or whole-root alias (`use crate as a;`) of the same
    name: the path keeps resolving through the outer binding, although Rust
    lets the glob's item answer first (a `use` that names an `extern crate`
    item does stop under an inner glob).
13. **Disabled `use` and bare `type` aliases**: a disabled `use` still enters
    the shared import and alias tables (`#[cfg(any())] use crate::m::T as Who;`),
    and in the same module a disabled bare `type` alias written after a live
    alias of the same name replaces it; so a qualified terminal that skipped a
    disabled `type` can be answered by that alias again.
14. **Disabled `cfg(any())` symbols and struct patterns**: the shared index
    still builds class and import symbols for `cfg(any())` items (the
    `binds_value` family of limit 3), and a disabled struct pattern still
    counts the fields it names as read.
15. **Unit-type aliases in results**: a result written through a unit alias
    (`type U = (); fn act() -> U`) is read as returning a value, so discarding
    `act()` reports `unused.return`.
16. **Tuple-pattern parameters and outer type parameters**: member reads
    through a tuple-pattern parameter are attributed by bare name and can bind
    to a same-named in-file type, so the real owner's field is reported unread.
    An inner explicitly absolute external `use` that binds only the value
    namespace, when the imported name coincides with an outer item's type
    parameter (`use ::core::mem::drop as A;` followed by a path such as
    `A::L`), keeps the external reading and falls back to its final segment,
    although Rust resolves the path to the outer type parameter.
17. **Grouped keyword-rooted alias into a glob container**: a keyword-rooted
    grouped alias such as `use crate::portal::{run_task as k}; k()` still
    reports a same-named root function the container's glob would re-export
    (pre-existing).
18. **Bodiless trait signatures and associated `type` items**: a trait method
    signature without a body (`function_signature_item`) does not see the
    method's own type parameters (their first segment is looked up as a module
    name in the enclosing item lists), while the enclosing `trait`'s type
    parameters remain visible; an associated `type` declaration inside a trait
    body (`associated_type`) does not see its own type parameters while the
    enclosing trait's type parameters remain visible, whereas an associated
    `type` inside an `impl` body (`type_item`) sees its own type parameters but
    not the enclosing `impl`'s.
19. **Outer-binding scope boundaries (existing behavior)**: when an outer item
    list binds a first segment through another explicitly absolute external
    import, a direct `extern crate other as name;` for another crate, or a
    direct `type` alias, an inner explicitly absolute external `use` does not
    enter the outer-binding competition branch and keeps its external fallback
    (whereas an outer explicitly absolute import of the file's own crate, such
    as `use ::home::inner as a;` or `use ::home as a;`, enters the competition
    branch and stops); likewise, an absolute import of a submodule of the
    file's own crate (`use ::home::original as a;` and its grouped forms) is
    not a crate item, so an inner active glob does not shadow it and the path
    keeps resolving through that submodule instead of stopping, although Rust
    lets the glob's item answer first (as in limit 12).
20. **Verification gaps**: bodiless trait method signatures
    (`function_signature_item`) and external `extern crate other as name;`
    declarations (crates other than `self`) have no compiled regression
    fixtures; 183 Go files under `moejs@v0.1.0/engine` in the fixed corpus were
    not indexed due to the recursion limit; and the absolute-external
    competition and crate-item glob refinements produce no observable diff on
    the 1,620-file Rust corpus, so their effectiveness is proven by regression
    fixtures.

Addressing these limits cleanly requires narrow adapter hooks (normalizing raw
identifiers and returning `binds_value=False` for block-local type-only items
and associated `const`) and splitting `Scope.symbols` by value/type namespace
for same-scope collisions and path-root resolution. Result annotations already
separate the declared result from its type evidence
(`BindingSyntax.result_type`); `let` annotations still need an alias-aware
hook.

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
`RustPathNames` and treats unshadowed `println!`/`print!`/`eprintln!`/`eprint!`
arguments (including inline format captures and explicit named arguments),
receiver-proven `std::io::stdout()`/`stderr()` and `std::fs::File::create`
writers (including single-assignment locals, `(&mut io::stdout()).write_all`,
and `std::io::Write::write_all`/`write` with a proven receiver argument), and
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
changed snapshots, including deletion anchors. Built-in analyzers receive a
`ScopeSyntax` adapter through `TypedAnalyzer.scopes`. The shared `AffectedScopes`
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
