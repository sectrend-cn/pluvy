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
resolves to the `let` binding), while `extern crate core as k;` binds only a
module name and is not a value binding—so a module-level alias shadowed at the
call site by a local closure
(`let k = || {}; k();`), a parameter (`fn go(k: fn()) { k(); }`), a local item
anywhere in the block (`fn k() {} k();`, hoisted `k(); fn k() {}`, or tuple/unit
`struct K(i32);` / `struct K;`) or a
pattern binding inside the guarded branch, in a later condition or operand of
the same `let` chain (such as
`if let Some(k) = None::<fn()> && { k(); true } {}`), or in a `match` guard
`let` binding visible to later guard operands and the arm body (such as
`match x { Some(t) if let Some(k) = t => { k(); } _ => {} }`) resolves to that
lexical binding rather than the shadowed function (and therefore does not emit
`unused.return`), whereas a `let` inside a plain block within a `match` guard
(`match x { Some(_) if { let k = || (); k(); true } => { k(); } _ => {} }`)
stays confined to that block
and a nested `if` expression used as a condition
(`if if let Some(k) = None::<fn()> { true } else { false } { k(); }`) does not
export its bindings to the outer `if`;
a block-scoped `use crate::h as k; k();` outranks a module-level `fn k() {}`
(leaving the module-level `fn k` unused and reporting `unused.return` when `h`
returns a value), only braced `struct` declarations (`struct K { _x: i32 }`)
alongside `type`, `enum`, `trait`, `union` and `mod` stay in the type namespace
and do not shadow value names (so `type k = i32; k();` and braced
`struct K { _x: i32 } K();` still resolve to `use crate::h as k;` / `K`), a
`use` alias whose in-file target is type-only (`use crate::Ty as k;` for
`trait Ty`) does not participate in value resolution, associated functions
inside `impl` or `trait` bodies are reachable only through `Self::`/`Type::`
rather than by bare name (so bare `k()` inside a method still resolves to a
module-level `fn k` or `use` alias), in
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
