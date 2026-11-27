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
| Rust | items carrying a visibility modifier (`pub`, `pub(crate)`, `pub(super)`), any preceding attribute (such as `#[test]`, `#[no_mangle]` or `#[tokio::main]`), trait declarations and every method of an `impl Trait for Type` block (trait dispatch cannot be proven), plus a root-level `fn main` in any file except `lib.rs`. Functions, methods and named closures whose names start with `_` follow rustc's dead-code convention and are never candidates. Only an unannotated, non-`pub` free function, inherent `impl` method or named closure without a resolved reference is a candidate. |

Callers, closures and literal imports resolve through the selected snapshot view.
An unresolved member read or protocol dispatch defers same-named member candidates
instead of asserting they are unused. Absence of a local reference does not prove
a repository-wide unused declaration; review candidates before changing code.

#### Java

Java method references count as resolved references, and project evidence resolves
explicit class imports, same-directory package peers and `extends`/`implements`
contracts.

#### Rust

Associated functions and methods resolve through their `impl` type (`Point::new`,
`point.read()`), including values returned as `Self` and `&Self` parameters, and
named closures bound by a single `let` are functions of their own. Module paths
(`inner::helper()`) and `use` bindings resolve only within the same file; `use
crate::...` imports do not link across selected snapshots, so a function used only
from another file is a candidate unless it is `pub` or attributed. Trait-default
methods count as interface contracts. Methods whose only call sites are inside
macro bodies are recorded as uncertain rather than resolved.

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
