# `architecture.import`

[Back to the checker index](../checkers.md)

Reports dependencies forbidden by the configured boundaries.

**Severity**: error.

**Languages**: every analyzer; selectors use language-appropriate names.

| Language | Selector rules |
| --- | --- |
| Python and Go | Python and Go boundaries use module-name patterns, and Python relative imports are normalized using their source directory. |
| JavaScript and TypeScript | JavaScript and TypeScript boundaries use module specifiers or normalized relative path patterns, with and without source extensions, and relative imports also match root-relative paths. |
| Java | Java imports use qualified type and member names, including static imports and wildcard suffixes. |

Type-only imports, re-exports, literal `require()` and literal `import()` are
checked. Include both a package itself and its descendants where needed. All
matching boundaries apply. Dynamic imports, escaped module strings and build
aliases still need language-aware review.

#### Rust

`use` declarations expand to canonical `::`-separated paths: `use vendor::api::Client;`
yields `vendor::api::Client`, `use vendor::{a, b};` yields `vendor::a` and
`vendor::b`, bare `use {a::B, c};` lists expand to `a::B` and `c`, nested brace
forms such as `use vendor::{{Client}};` normalize to `vendor::Client`,
`use vendor::*;` and `use vendor::{*};` both yield `vendor::*`,
`use x as y;` keeps the path `x`, nested lists and `self` keep their full path,
and `extern crate name;` yields `name`. Leading `::` prefixes (`use ::vendor::Client`),
whitespace around `::` (`use vendor :: Client`) and comments inside use lists are
normalized to the same canonical identity. Paths written without a `use` declaration
(`vendor::Client::new()`) and `mod` declarations are not imports. Conditional
compilation (`#[cfg(...)]` and `#[cfg_attr(...)]`) is not evaluated, so gated
`use` and `extern crate` declarations are still checked. Each expanded path is
anchored at its `use` or `extern crate` keyword. In changed modes (`--base` /
`--staged`), editing any line of a `use` or `extern crate` declaration inside an
inline `mod` (including any continuation line of a multi-line `use`) selects
that whole item and preserves its anchored diagnostics, editing the `mod` header
(through the opening `{` line and any trailing comment on that line) selects the
whole module, and adding or editing only an outer attribute line or standalone
doc-comment line above an item does not select the item (use `--all` or edit the
item itself).

## Configuration

**Options**: `enabled` (boolean, default `true`); `boundaries` (list, default
empty). Each boundary is `{"name": ..., "sources": [...], "forbidden_imports":
[...]}` with a non-empty name and at least one source and one forbidden pattern.
Ownership does not infer dependency permissions, and an empty boundary list
provides no project-specific facts to enforce.

Correct:

```json
{
  "checkers": {
    "architecture.import": {
      "boundaries": [
        {
          "name": "domain does not depend on adapters",
          "sources": ["src/domain/*"],
          "forbidden_imports": ["adapters", "adapters.*"]
        }
      ]
    }
  }
}
```

Incorrect — a boundary without forbidden imports:

```json
{
  "checkers": {
    "architecture.import": {
      "boundaries": [{"name": "domain", "sources": ["src/domain/*"]}]
    }
  }
}
```
