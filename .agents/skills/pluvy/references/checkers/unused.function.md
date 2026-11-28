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
root `h` used and leaves the inner `h` unused, a module-level alias shadowed at
the call site by a local closure (`let k = || {}; k();`), a parameter
(`fn go(k: fn()) { k(); }`), a local item (`fn k() {} k();`) or a pattern
binding (`if let Some(k) = opt { k(); }`) resolves to that lexical binding
rather than the shadowed function (and therefore does not emit `unused.return`;
module boundaries do not inherit enclosing module names), a target function's
own same-named parameter (`fn h(h: i32) -> i32 { h }`) does not interfere with
`crate::h(h)` or alias `k(1)` resolution, and downstream rules such as
`unused.return` match bare calls.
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
