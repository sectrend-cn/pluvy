# `type.suppression`

[Back to the checker index](../checkers.md)

Reports suppression directives that the policy does not permit, and malformed or
unused approved next-line exceptions.

**Severity**: error.

**Languages**: every analyzer.

Shared foreign directives are reported in every supported language unless
allowlisted in `external_directives` (default empty): `noqa`,
`type: ignore`, `pyright: ignore`, `mypy: ignore`, the `@ts-ignore` family
(`@ts-ignore`, `@ts-nocheck`, `@ts-expect-error`), the `eslint-disable` family
(`eslint-disable`, `eslint-disable-next-line`, `eslint-disable-line`), `nolint`
and `lint:ignore`. Three further marker families are language-specific and
cannot be allowlisted through `external_directives`:

| Language | Markers |
| --- | --- |
| Java | `NOSONAR`, `CHECKSTYLE:OFF`, `noinspection` and the `@SuppressWarnings`/`@SuppressFBWarnings` annotations. |
| Rust | every `#[allow(...)]` and `#[expect(...)]` attribute, including `#![allow(...)]` crate-root forms and single-level `#[cfg_attr(..., allow(...))]` / `#[cfg_attr(..., expect(...))]` attributes that apply `allow` or `expect`, reported at the attribute regardless of the lint named. `#[derive]`, `#[deny]`, `#[warn]`, `#[cfg(...)]`, `cfg_attr` predicates such as `#[cfg_attr(allow, derive(Clone))]` and nested `#[cfg_attr(..., cfg_attr(...))]` attributes (not expanded recursively) are not suppressions. |

The only allowed form is a standalone next-line comment using the language's own
line marker (`#` in Python, `//` in Go, Java, Rust and the JavaScript family) naming one
exact diagnostic ID and a nonblank reason, for an exception that received
explicit human approval beforehand. Block comments, trailing directives,
file-wide forms, wildcards, lists, missing reasons, unknown IDs, the
`type.suppression` ID itself and a directive whose target line has no matching
diagnostic are all reported. Verified comment nodes only are considered; strings
and template text cannot suppress anything.

#### Python

references to the checking-disabling markers `typing.no_type_check` and
`typing.no_type_check_decorator`, in any reference form. That includes
`@no_type_check`, `@no_type_check_decorator` and a `no_type_check(...)` call such
as `typing.no_type_check(1)`; import aliases resolve to the same identity, so
`from typing import no_type_check` followed by `@no_type_check` is reported too.
Only the `no_type_check(...)` call form additionally reports `type.assertion`.

## Configuration

**Options**: `enabled` (boolean, default `true`); `external_directives` (list of
non-empty directive strings, default `[]`).

- Leaving `external_directives` empty preserves the default behavior unchanged:
  any comment containing a recognized shared foreign directive produces one
  finding anchored at the comment's start line and column.
- When `external_directives` is non-empty, each configured entry is normalized
  by trimming leading/trailing whitespace and collapsing internal whitespace
  runs to a single space, then matched case-sensitively and exactly against each
  recognized shared directive in the comment. Empty or whitespace-only entries
  fail configuration validation.
- Matching runs per directive: a comment mixing allowlisted and disallowed
  directives still reports every disallowed directive, anchored at each
  disallowed directive's own start line and column (including across multi-line
  block comments).
- `pluvy:` directives are unaffected (existing behavior: a `pluvy:` candidate
  comment skips external-directive scanning). Writing language-owned markers
  (Java `NOSONAR`/`CHECKSTYLE:OFF`/`noinspection`/`@SuppressWarnings`/`@SuppressFBWarnings`,
  Rust `#[allow]`/`#[expect]`, Python `no_type_check`/`no_type_check_decorator`)
  into `external_directives` is accepted if non-blank but has no exempting
  effect; those markers remain reported.

Correct — allow specific shared external directives while keeping all others and
all language-owned markers reported:

```json
{
  "checkers": {
    "type.suppression": {
      "external_directives": ["noqa", "nolint"]
    }
  }
}
```

Incorrect — blank directive entries and unknown options fail configuration
validation:

```json
{
  "checkers": {
    "type.suppression": {
      "external_directives": ["   "],
      "allow_reasons": []
    }
  }
}
```
