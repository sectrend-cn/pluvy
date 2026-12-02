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
calls (`decode::<User>(input)`), `Self` return values and nested `Self`
annotations (such as `&Self`) resolve through their declaring target. Within a
single file, `crate::`, file-root `self::`, inline `mod` `super::`/`self::`
paths (including repeated `super::`, with `self::h()` targeting that inline
module's own `h`) and `use super::name`/`use crate::name` bindings (including
groups, aliases such as `use super::h as alias`, `use super::m::{h as alias}`
and `use crate::m::k as mk`, and block-scoped aliases such as
`use crate::h as k;`) resolve by the binding visible at the call site and link
by target declaration identity directly to their target declarations—so inside
an inline module that also defines a same-named `fn h()`, `crate::h()` marks the
root `h` used and leaves the inner `h` unused, value bindings and `use` aliases
compete innermost scope first with `let` bindings visible by position and local
value items (`fn`, `const`, `static`, tuple/unit `struct` constructors) plus
`use` aliases hoisted across their block—with any `let` visible at the query
point taking precedence over same-scope hoisted items and `use` aliases
regardless of source order (so `let k = || (); use crate::h as k; k();`
resolves to the `let` binding), while `extern crate` declarations (with or
without an alias, such as `extern crate core as k;` or
`extern crate serde_json;`) do not bind values—bare value references (`k()`,
`let _ = k`) skip them, while qualified path roots (`k::ptr::null::<u8>()`,
`sj::to_string(&1)`) resolve to them in module/type position—so a module-level
alias shadowed at the
call site by a local closure
(`let k = || {}; k();`), a parameter (`fn go(k: fn()) { k(); }`), a local item
anywhere in the block (`fn k() {} k();`, hoisted `k(); fn k() {}`, or tuple/unit
`struct K(i32);` / `struct K;`) or a
pattern binding inside the guarded branch, in a later condition or operand of
the same `let` chain (such as
`if let Some(k) = None::<fn()> && { k(); true } {}`), or in a `match` arm with
a `let` guard (which forms one binding sequence: the arm pattern binds first,
each guard operand sees only earlier completed `let` bindings in that guard,
and the arm body inherits the guard's final bindings, such as
`match x { Some(t) if let Some(k) = t && { k(); true } => { k(); } _ => {} }`)
resolves to that
lexical binding rather than the shadowed function (and therefore does not emit
`unused.return`), whereas a `let` inside a plain block within a `match` guard
(`match x { Some(_) if { let k = || (); k(); true } => { k(); } _ => {} }`)
stays confined to that block
and a nested `if` expression used as a condition
(`if if let Some(k) = None::<fn()> { true } else { false } { k(); }`) does not
export its bindings to the outer `if`;
a block-scoped `use crate::h as k; k();` outranks a module-level `fn k() {}`
(leaving the module-level `fn k` unused and reporting `unused.return` when `h`
returns a value), when an in-file `use` target module declares both a type and
a value under one name (such as `pub type Both = u16; pub fn Both() -> i32 { 1 }`),
value lookup selects the value item regardless of declaration order,
`use path::{self as k}` (and `use path::{self}`) imports only the parent item
in the type/module namespace without binding a value, intermediate path
segments descend only through `mod` items (so a preceding same-named `fn` does
not interrupt path resolution), only braced `struct` declarations (`struct K { _x: i32 }`)
alongside `type`, `enum`, `trait`, `union` and `mod` stay in the type namespace
and do not shadow value names (so `type k = i32; k();` and braced
`struct K { _x: i32 } K();` still resolve to `use crate::h as k;` / `K`), a
`use` alias whose in-file target is type-only (`use crate::Ty as k;` for
`trait Ty` or `enum Ty`) does not participate in value resolution, associated
functions and associated types inside `impl` or `trait` bodies are reachable
only through `Self::`/`Type::` rather than by bare name (so bare `k()` inside
an `impl` method or `trait` default method still resolves to a module-level
`fn k` or `use` alias, and an associated `const` likewise does not shadow a
module-level `use` alias), in
`if let Some(k) = opt { k(); } else { k(); }` only the `else` call reaches the
alias (emitting `unused.return` when `h` returns a value), and alias resolution
stops at the innermost `mod` boundary so an inline `mod` does not inherit an
enclosing module's `use` aliases—a target function's
own same-named parameter (`fn h(h: i32) -> i32 { h }`) does not interfere with
`crate::h(h)` or alias `k(1)` resolution, and downstream rules such as
`unused.return` match bare and turbofish calls.
Paths whose `super::` steps past the file root
(such as a root-level `use super::h as g; g();` or `super::super::h()` inside a
single-level inline module) stay unresolved and do not match an in-file `h` or
emit `unused.return`, instead applying a conservative whole-file final-segment
exemption by name. Files declaring an external submodule (`mod child;`) exempt
private functions and methods declared directly at file level or inside inline
`mod`/`impl`/`trait` bodies, while nested functions and named closures inside
function bodies remain candidates; cross-file `use crate::...` or `super::...`
references do not link across separate snapshots. Methods whose only call sites
appear inside macro bodies are recorded as uncertain rather than resolved.
A path or `use` written under a `#[cfg(any())]` item is removed with it: it
neither reaches the declaration it names nor keeps a same-named live
declaration reachable, so
`#[cfg(any())] mod off { fn go() { crate::live::work(); } }` and
`#[cfg(any())] use crate::v as a;` no longer keep `work` or `v` alive. A
keyword-rooted path whose container the file confirms but whose final segment
it does not, such as a re-export, keeps only that container's same-named
declarations reachable
(`mod a { pub type Both = u16; pub fn Both() {} } mod b { pub use crate::a::Both as k; } fn k() -> i32 { 17 } pub fn f() { use crate::b::k as m; m(); }`
reports the root `fn k` unused, as rustc does).
Known limits: when a function shares the same scope and name with a type-only
`use` alias, `mod`, braced `struct`, `enum`, `trait`, `union` or `extern crate`,
bare-call attribution depends on declaration order (for example,
`trait Ty {} fn k() -> i32 { 1 } use crate::Ty as k; pub fn f() { k(); }`
reports nothing instead of `unused.return`, whereas placing `use` before `fn`
reports `unused.return`; likewise, a same-named value declared after
`extern crate` in the same scope or in an inner scope still shadows a qualified
path root); an `enum`, `trait`, braced `struct`, `union` or `mod` declared
directly inside a block, or an associated `const` inside an `impl` or `trait`
body, still participates in bare value lookup against a module-level `fn` (so
`fn k() -> i32 { 1 } pub fn f() { enum k { A } k(); }` reports
`unused.function` on `k` instead of `unused.return` at the call, and
`fn h() -> i32 { 1 } struct S; impl S { const h: i32 = 1; fn m(&self) { let _ = h; } } pub fn f() { S.m(); }`
reports `unused.function` on `h`); only an empty `cfg(any())` (an outer
attribute, or an inner `#![cfg(any())]` that starts a module) marks an item as
never enabled, while every other predicate, including `not(...)`, `all()` and
features, is not evaluated and counts as enabled; a `use` re-export in the
middle of a keyword-rooted qualified value path (`crate::via::hop::work()`)
leaves the container unconfirmed, so the final name stays reachable across the
file, while a plain-rooted path (`via::hop::work()`) is not read as module
evidence and reports the root function, and a `use` re-export as the final
segment of a path whose container the file confirms confines the name to that
container; the file
never follows a glob of that container, so the same holds when the container
imports a glob that brings the name in from elsewhere (directly as
`use super::*;`, through a chain of globs, through a re-export inside the
glob's target, or through an external or alias-rooted glob), and the function
the glob actually reaches can be reported unused although it is called
(`fn run_task(){} mod portal{use super::*; pub fn go(){self::run_task()}} pub fn entry(){portal::go()}`
reports the root `run_task`, which rustc does not); a function that is really
dead behind such a glob is still reported (for example, in
`fn run_task() {} mod mid { use super::*; pub(super) mod portal { use super::*; use live::*; mod live { fn run_task() {} } pub(crate) fn go() { self::run_task() } } } pub fn entry() { mid::portal::go() }`,
the root `run_task` is reported alongside the really dead `live::run_task`); a keyword-rooted grouped alias such
as `use crate::portal::{run_task as k}; k()` still reports a same-named root
function the container's glob would re-export; and the shared index still
builds class and import symbols for `cfg(any())` items (a disabled `use` such
as `#[cfg(any())] use crate::m::T as Who;` still enters the shared import
table).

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
