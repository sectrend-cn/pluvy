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
expanded recursively) is treated as read and written by the generated
implementations, and in files declaring an external submodule (`mod child;`) all
declared `struct` and `union` fields (including `pub`) are treated as consumed.
In struct patterns (`let Point { x, .. } = point` or `match` arms, including
closure and function parameter patterns), every named field whose subpattern is
not a bare wildcard (`_`) counts as a read—concrete, nested and binding patterns
such as `v: 0`, `v: Some(_)`, `v: x @ 1` and shorthand `v` all count as reads,
while `v: _` and fields omitted via `..` do not. `self.field` reads resolve
through the `impl` type, including associated functions returning `Self` and
nested `Self` annotations such as `&Self`, `&mut Self`, `Option<Self>` or
`Box<Self>` when the outer type is not declared in the same file (a locally
declared outer `struct` retains that outer type as owner instead of mapping
`Self` to the `impl` type, and `type` aliases start from the annotation's
enclosing scope, stop at the innermost inline `mod` boundary (an inline `mod`
neither exports its aliases to outer annotations nor inherits parent-module
names), also include in-file `use` names whose target resolves to a type
declaration in the same file (picking the type declaration regardless of
declaration order when the target module declares both a type and a value under
one name, so a block-scoped `use crate::C as Key;` shadows an outer
`type Key = B;` and attributes `Key` field reads to `C`, leaving `B`'s fields
unread; annotations also resolve qualified paths such as `crate::T` by their
final segment), and follow alias chains by resolving each hop's right-hand name in the
scope that declares that alias—with any type-namespace item (`struct`, `enum`,
`trait`, `union`, `type`, `mod`) in a scope deciding that name (following a
`type` alias or stopping at a non-alias item) and cycle detection tracking
declaration identity rather than bare name—to the actual field owner declared
in the same file—so `type Alias<T> = Wrap<T>; type Twice<T> = Alias<T>;`
with `h: &Twice<Self>` behaves identically to `h: &Wrap<Self>`, reading
`Wrap.size` and reporting `P.size` unread, a block-scoped `type Target = B;`
does not redirect a file-level `type Chain = Target;` away from
`type Target = A;` (while directly annotating `&Target` in that block still
resolves to `B`), a block-scoped `struct Key` shadows an outer `type Key = B;`
(leaving `B`'s fields unread), a `mod m` declaring its own `struct Key` stops
at `mod m` instead of following an outer `type Key = B;`, a block-scoped
`type X = Y;` still reaches `S` through outer `type Y = X; type X = S;`, an
alias declared inside a nested `mod` is not visible to outer annotations and
does not replace them, associated types declared inside `impl` or `trait`
bodies stay with their owner and do not join module-level bare type alias
resolution, and `h: &Self` reads `P.size` and reports `Wrap.size` unread; known limit: checking
whether an alias's final target type or a `Self`-wrapping outer type is declared
in the same file still inspects
the file syntactically rather than separating same-named types by module scope);
a bare `Self` in a trait is not resolved, and `pub` fields never read in the
selected snapshots remain candidates, as in Go and Java.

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
