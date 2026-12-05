# `unused.function`

[Back to the checker index](../checkers.md)

Reports non-exported functions and methods without resolved references.

**Severity**: error.

**Languages**: every analyzer.

Declarations that keep an external-use contract are not reported as dead:

| Language | External-use contract |
| --- | --- |
| Python | public module APIs, plus recognized runtime entry points and declaration-only signatures. |
| Go, JavaScript, TypeScript and TSX | exported functions, plus recognized runtime entry points and declaration-only signatures. |
| Java | declarations that carry no modifier block, carry an annotation, are overloaded (more than one method with the same name in the enclosing type) or are not `private`, constructors included. Only a private, unannotated, unoverloaded declaration with no resolved reference is a candidate. |

Callers, closures and literal imports resolve through the selected snapshot view.
An unresolved member read or protocol dispatch defers same-named member candidates
instead of asserting they are unused. Absence of a local reference does not prove
a repository-wide unused declaration; review candidates before changing code.

#### Java

Java method references count as resolved references, and project evidence resolves
explicit class imports, same-directory package peers and `extends`/`implements`
contracts.

#### Rust

Items carrying a visibility modifier (`pub`, `pub(crate)`, `pub(super)`), any
preceding attribute (such as `#[test]`, `#[no_mangle]` or `#[tokio::main]`),
trait declarations, trait-default methods and every method of an `impl Trait for
Type` block keep external-use contracts, as does a root-level `fn main` outside
`lib.rs` (that exemption applies only to `unused.function`; `fn main` remains a
candidate under `architecture.object_model`, as in Go). Functions, methods and
named closures whose names start with `_` follow rustc's dead-code convention
and are never candidates. Only an unannotated, non-`pub` free function, inherent
`impl` method or named closure bound by a single `let` without a resolved
reference is a candidate. Inherent `impl` blocks attach only their directly
declared methods to the type; associated paths such as `Self::new()` and
`Point::new()`, method calls (`point.read()`), free generic function turbofish
calls (`decode::<User>(input)`), and bare `Self` or reference forms such as
`&Self`, `&mut Self` and `&'a Self` (wrapped forms such as `Wrap<Self>` and
`Option<&Self>` keep their outer type as written) annotations resolve through
their declaring target.

Each `.rs` file is analyzed independently: out-of-line modules (`mod child;`
and `#[path = "..."] mod name;`) are not followed into their target file (so a
private function declared in that target file—for example `fn work` in `api.rs`
included via `#[path = "api.rs"] mod internal;` from another file—can still be
reported as `unused.function` unless called within that file or exempted
there), and non-keyword external crate imports (`use api as foreign;`,
`extern crate api as foreign;`) never link to a sibling local `.rs` file of the
same name. Within a file, `crate::`, `self::`
and `super::` paths whose intermediate segments descend through inline `mod`
declarations in that file—together with keyword-rooted `use` aliases such as
`use super::h as alias` and `use crate::m::k as mk`—resolve by target
declaration identity directly into call resolution, so same-named shadowing
inside an inline module does not hijack `crate::h()`. When a keyword-rooted path
cannot be confirmed through this file's inline `mod` declarations (including
through `use` re-exports, globs such as `crate::n::work()` or `self::run_task()`,
or `super::` stepping past the file root), its final segment name stays
reachable across the file without producing `unused.return`. Explicitly absolute
`::`-prefixed paths (such as `extern crate self as api; fn work() {} pub fn go() { ::api::work(); }`)
do not receive that exemption, so an unreached local function called only
through a leading `::` path still reports `unused.function` (a known
false-positive limit). Bare calls imported through a glob do not enter
`ModuleUses.unresolved`; the shared index resolves them lexically, innermost
scope first. That usually binds correctly—for example when the glob-imported
item carries visibility
(`mod m { pub(crate) fn hidden() {} } use crate::m::*; pub fn go() { hidden(); }`)
or when a submodule calls a parent module's private function via
`use super::*;`—but when a module enclosing the call declares a same-named
private function nearer than the glob's source (whether that source is the
crate root or an inline module), the call binds to that nearer item, reporting
the actually called function in the glob's source module as a false positive
while leaving the unused nearer function unreported: in
`fn h() {} mod k { fn h() {} pub mod j { use crate::*; pub fn go() { h(); } } } pub use k::j::go;`
rustc calls the crate-root `h`, yet the crate-root `h` is reported as
`unused.function` (false positive) while the unused `k::h` is not reported
(false negative); an explicit `use crate::h;` resolves correctly (known
under-reporting also applies when two inline modules both declare
`pub fn hidden` and only one is glob-imported: the unused sibling is not
reported).

Value bindings and `use` aliases compete innermost scope first and stop at the
innermost `mod` boundary (non-alias bare calls still resolve across `mod`
through the shared index): `let` bindings visible at the call site outrank
same-scope hoisted items (`fn`, `const`, `static`, tuple/unit `struct`
constructors) and `use` aliases regardless of source order; `extern crate`
declarations do not bind values (`binds_value=False`), braced `struct`
declarations alongside `type`, `enum`, `trait`, `union` and `mod` stay in the
type namespace, type-only `use` aliases (including `use path::{self}` and
`use path::{self as k}`) do not participate in value resolution, and associated
functions and types inside `impl` or `trait` bodies are reachable only through
`Self::`/`Type::` rather than by bare name. Guarded conditions (`if let`,
`while let`, `let` chains) and `match` arms with `let` guards scope their
bindings in evaluation order (visible to later guard operands and the guarded
branch or arm body, not to `else` branches or plain blocks within a guard).

Macro names—both bare (`work!()`) and qualified, whether keyword-rooted,
absolute or relative at any depth (`crate::work!()`, `crate::m::work!()`,
`self::m::work!()`, `facade::log::println!()`)—stay in the macro namespace at
every path level of the macro-name field (including intermediate prefixes such
as `crate::m` in `crate::m::work!()` and `facade::log` in
`facade::log::println!()`): they match macros only, never count as calls, value
reads or unresolved member reads of a same-named function or method, and never
enter the file-level unknown-path exemption (`work!()`, `crate::work!()`,
`crate::m::work!()` and `facade::log::println!()` all leave a same-named
private `fn work()`, `fn m()` or `fn log()` unused), while reads inside macro
invocation arguments remain unaffected. Unresolved
member reads inside macro invocation arguments or on unknown receivers defer
same-named Rust methods only and never affect other languages. Files declaring
an external submodule (`mod child;`) exempt private functions and methods
declared directly at file level or inside inline `mod`/`impl`/`trait` bodies,
while nested functions and named closures inside function bodies remain
candidates.

Known limits: `macro_rules!` definition bodies are skipped completely by read
collection, so functions or methods called only inside a macro definition body
are still reported as `unused.function`; `#[cfg(...)]` and `#[cfg_attr(...)]`
predicates (including `#[cfg(any())]`, `#[cfg(test)]` and features) are not
evaluated, so calls inside gated items still count as reads, and when
`cfg`-gated same-named items coexist in the same container, keyword-rooted paths
bind to the first declaration in source order (for example,
`mod m { #[cfg(any())] fn h() {} fn h() {} pub fn run() { self::h(); } }`
binds to the first `h` and reports the second `h` as `unused.function`); within
one scope, a function shares a single symbol slot with a same-named `mod`, type,
`extern crate` or type-only `use` (the later declaration overwrites the earlier
one); raw identifiers such as `r#p` do not match `p`; block-local type items
(`enum`, `trait`, braced `struct`, `union`, `mod`) and associated `const` items
still participate in bare value lookup; and in changed modes (`--base` /
`--staged`), editing any line of a direct item declared inside an `impl`,
`trait` or inline `mod` body (excluding comments and outer attributes—including
methods, functions, associated `const`/`type` items, `static` items, multi-line
`use` declarations and `struct` declarations with their fields) selects only
that item, editing the block header (through the opening `{` line and any
trailing comment on that line) selects the whole block, and adding or editing
only an outer attribute line or standalone doc-comment line above an item does
not select the item (use `--all` or edit the item itself).

## Configuration

**Options**: None beyond `enabled` (boolean, default `true`).

Correct:

```json
{
  "checkers": {
    "unused.function": {"enabled": false}
  }
}
```

Incorrect — unknown option:

```json
{
  "checkers": {
    "unused.function": {"include_private": true}
  }
}
```
