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
declared fields treated as consumed rather than reported as write-only.

| Language | Field rules |
| --- | --- |
| Java | Java implicit record fields and accessors are not synthesized into semantic declarations. |
| Rust | Every field of a `#[derive(...)]` struct or enum is treated as read and written by the generated implementations, and fields bound by struct patterns (`let Point { x, .. } = point`, including closure and function parameter patterns) count as reads of the struct's declared fields. Tuple-struct and enum-variant fields have no declared name and are not semantic fields. `self.field` reads resolve through the `impl` type, including associated functions returning `Self`; a bare `Self` in a trait is not resolved, and `pub` fields never read in the selected snapshots remain candidates, as in Go and Java. |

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
