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
unread), and follow alias chains by resolving each hop's right-hand name in the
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
resolution, and `h: &Self` reads `P.size` and reports `Wrap.size` unread);
a bare `Self` in a trait is not resolved, and `pub` fields never read in the
selected snapshots remain candidates, as in Go and Java.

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
reading. A type parameter of
an outer item does not count as an outer binding (known limit). An explicit
`use` that binds a first segment only as a value, together with an active glob
`use …::*;` anywhere along the same outward lookup, makes a type path stop,
because the file never expands a glob; a glob alone keeps the lookup going. An
active `extern crate self as name;` in any item list, blocks included, binds
`name` to the crate root there, and a `use` that names an `extern crate` item
imports a type: `extern crate self` stays at the crate root and any other crate
leaves the file. An active glob in an inner item list may bind ahead of such a
crate item, so a first segment an outer item list binds through
`extern crate self`, through a `use` of an `extern crate` item, or through an
absolute alias of the file's own crate (`use ::own_name as a;`) stops when an
inner item list along the lookup imports a glob; an outer direct
`extern crate other as name;` for another crate binds no type the file
confirms, so the path keeps its external reading. When a result annotation's alias chain stops inside
the file, the function still declares a value (discarding the result still
warns and a typed converter still counts) but its result gives no type
evidence, so `make().v` and `let t = make(); t.v` are recorded as unresolved
reads instead of reads of a same-named in-file type.

Known limits: checking whether an alias's final target type or a
`Self`-wrapping outer type is declared in the same file still inspects the file
syntactically rather than separating same-named types by module scope; only an
empty `cfg(any())` (an outer attribute, or an inner `#![cfg(any())]` that
starts a module) marks an item as never enabled, while every other predicate,
including `not(...)`, `all()` and features, is not evaluated and counts as
enabled; each file is analysed as its own crate root, so
`extern crate self as name;` in an out-of-line module file (`mod part;` →
`part.rs`) makes the following start at that file's root instead of the real
crate root: a bare `name::…` or `::name::…` path, and the imports
`use ::name::local as binding;`, `use ::name::{local as binding};`,
`use ::{name::local as binding};`, `use ::name as binding;`, a block-local
`extern crate self as binding;`, and
`extern crate self as own; use self::own as binding;`; a root
`extern crate self as name;` makes `::name::…` and the root's own `name::…`
start at the crate root, but a plain `name::…` written inside a nested module
that does not declare it is treated as leaving the file, although Rust also
finds it through the extern prelude; a type path stops at a middle `use`
re-export and at a chained or unconfirmed final re-export, whereas a single
in-file `use` re-export at the final segment is followed
(`struct L { v: bool } struct R { v: i32 } mod via { pub(crate) use crate::R as L; } pub fn read(x: &crate::via::L) -> i32 { x.v }`
reads `R.v`); glob imports
are never expanded or followed (a glob alone binds no type first segment,
together with a value-only explicit import of the same name along the lookup it
makes the path stop, and an inner glob makes an outer crate-item binding
(`extern crate self`, a `use` of an `extern crate` item, or an absolute alias
of the file's own crate) stop while a direct `extern crate other as name;` for
another crate keeps its external reading);
a relative `use` is classified, not resolved (when rooted at an inline `mod`
visible at the `use`, it stops; when rooted at any other name, including one
that another `use` brought in, it is treated as leaving the file and falls back
to its final segment); an alias written inside a generic wrapper or a tuple
(`Box<Alias>`, `(&Alias, i32)`) is not followed, so the shared index binds the
bare inner name to a same-named type anywhere in the file; when the alias chain
of a `let` annotation stops, the written bare name still goes to the shared
index, which can bind it to a same-named type elsewhere in the file (result
annotations no longer do); an inner active glob does not shadow an outer
declared `mod`, keyword-rooted `use` of a regular `mod` (`use crate::b as a;`)
or whole-root alias (`use crate as a;`) of the same name (the path keeps
resolving through the outer binding, although Rust lets the glob's item answer
first; a `use` that names an `extern crate` item does stop under an inner
glob); a disabled
`use` still enters the shared import and alias tables
(`#[cfg(any())] use crate::m::T as Who;`), and in the same module a disabled
bare `type` alias written after a live alias of the same name replaces it, so a
qualified terminal that skipped a disabled `type` can be answered by that alias
again; the shared index still builds class and import symbols for `cfg(any())`
items, and a disabled struct pattern still counts the fields it names as read;
member reads through a tuple-pattern parameter are attributed by bare name and
can bind to a same-named in-file type, so the real owner's field is reported
unread, and an inner explicitly absolute external `use` that binds only the
value namespace, when the imported name coincides with an outer item's type
parameter (`use ::core::mem::drop as A;` followed by a path such as `A::L`),
keeps the external reading and falls back to its final segment, although Rust
resolves the path to the outer type parameter;
and a trait method signature without a body (`function_signature_item`) does
not see the method's own type parameters (looking up their first segment as a
module name in the enclosing item lists) while the enclosing `trait`'s type
parameters remain visible, whereas an associated `type` declaration inside a
trait body (`associated_type`) does not see its own type parameters while the
enclosing trait's type parameters remain visible, and an associated `type`
inside an `impl` body (`type_item`) sees its own type parameters but not the
enclosing `impl`'s.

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
