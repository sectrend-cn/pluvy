# `unused.field`

[Back to the checker index](../checkers.md)

Reports fields without read usage.

**Severity**: error.

**Languages**: every analyzer.

A field needs an actual read: declaration, initialization and subsequent writes
alone do not make it used. Reads associate with the actual declaring type and
instance, so a same-named field on another class is not evidence. Objects passed
to configured third-party libraries, including objects returned by a registered
callback, have all their declared fields treated as consumed; this is not
inferred for unrelated objects or for values arriving from the library. A class
that inherits from a configured library base, such as a `pydantic` model, has its
declared fields treated as consumed rather than reported as write-only. An
unresolved member read or unresolved qualified path (such as `counts.count()` or
`support::value()`) defers same-named field candidates instead of asserting they
are unused.

| Language | Field rules |
| --- | --- |
| Java | Java implicit record fields and accessors are not synthesized into semantic declarations. |

#### Rust

Declared fields are collected from `struct` and `union` (`union_item`)
definitions; `const` and `static` items in any scope (file root, inline `mod`,
`impl` or function body) are never field candidates. Tuple-struct fields have no
declared name and are not semantic fields; struct-style enum variants have named
fields, but enum-variant fields are not collected as semantic fields either.
Every field of a `#[derive(...)]` item (including single-level
`#[cfg_attr(..., derive(...))]` forms; nested `cfg_attr` attributes are not
expanded recursively) is treated as read by the generated implementations, every
field whose declared type's final path segment is `PhantomData` is treated as
read (matching rustc), and in files declaring an external submodule
(`mod child;`) all declared `struct` and `union` fields (including `pub`) are
treated as consumed. In struct patterns (`let Point { x, .. } = point` or
`match` arms, including closure and function parameter patterns), every named
field whose subpattern is not a bare wildcard (`_`) counts as a read—concrete,
nested and binding patterns such as `v: 0`, `v: Some(_)`, `v: x @ 1` and
shorthand `v` all count as reads, while `v: _` and fields omitted via `..` do
not. `self.field` reads resolve through the `impl` type, and `Self` annotations
resolve to the `impl` type only when written as bare `Self` or a reference form
such as `&Self`, `&mut Self` or `&'a Self` (wrapped forms such as `Wrap<Self>`
and `Option<&Self>` keep their outer type as written). A bare
`Self` in a trait is not resolved, and `pub` fields never read in the selected
snapshots remain candidates, as in Go and Java.

Each `.rs` file is analyzed independently. Only keyword-rooted paths (`crate::`,
`self::`, `super::`) whose intermediate segments descend through inline `mod`
declarations in the same file resolve to a directly declared type. Parameter
and return type annotations written with a local `type` alias (`type A = B;`
followed by `A`), a `use … as` rename (`use crate::C as B;` followed by `B`),
or a qualified path not confirmed to a directly declared type (`struct`,
`enum`, `union` or `trait`) through this file's inline `mod` declarations
(`A::L`, `other::m::T`, or `crate::api::Row` when `api` exposes `Row` only
through `pub use crate::source::*;`—even if `api` also declares a same-named
`fn`, `const`, `static` or `mod`, which gives no type evidence) carry no
type evidence: member reads through them stay unresolved by member name instead
of binding to a same-named local type, so same-named fields are not reported.
Member reads whose receiver type is unknown (generics, trait objects, pattern
bindings, or `.name` / `::name` tokens inside macro invocation arguments) defer
same-named fields across Rust files only and never affect other languages.

Known limits: `macro_rules!` definition bodies are skipped completely by read
collection, so fields referenced only inside a macro definition (for example
`secret` in `macro_rules! peek { ($s:expr) => { $s.secret }; }`) are still
reported as `unused.field`; `#[cfg(...)]` and `#[cfg_attr(...)]` predicates
(including `#[cfg(any())]`, `#[cfg(test)]` and features) are not evaluated, so
gated items and field reads count as enabled; type aliases, `use … as` renames
and unconfirmed type paths (including re-exported terminals and terminals
matched only by a same-named `fn`, `const`, `static` or `mod`) are not followed
(so fields read only through them stay unreported rather than attributed to one
type); `Self` is substituted only for bare `Self` and reference forms such as
`&Self`, `&mut Self` and `&'a Self` (not `Wrap<Self>` or `Option<&Self>`); and
in changed modes (`--base` / `--staged`), editing any line of a direct item
declared inside an `impl`, `trait` or inline `mod` body (excluding comments and
outer attributes—including methods, functions, associated `const`/`type` items,
`static` items, multi-line `use` declarations and `struct` declarations with
their fields) selects only that item, editing the block header (through the
opening `{` line and any trailing comment on that line) selects the whole
block, and adding or editing only an outer attribute line or standalone
doc-comment line above an item does not select the item (use `--all` or edit
the item itself).

## Configuration

**Options**: None beyond `enabled` (boolean, default `true`).

Correct:

```json
{
  "checkers": {
    "unused.field": {"enabled": false}
  }
}
```

Incorrect — unknown option:

```json
{
  "checkers": {
    "unused.field": {"count_writes": false}
  }
}
```
