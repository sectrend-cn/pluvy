# `type.suppression`

[Back to the checker index](../checkers.md)

Reports suppression directives that the policy does not permit, and malformed or
unused approved next-line exceptions.

**Severity**: error.

**Languages**: every analyzer.

Suppression detection separates core language/compiler markers (always active)
from default-enabled built-in external semantic profiles:

- **Core language suppressions (always active)**:
  - **All languages**: `type: ignore`, `@ts-ignore`, `@ts-expect-error`, and
    `@ts-nocheck` (matched on the `comments` channel, skipping valid/candidate
    `pluvy: ignore-next-line` directive lines).
  - **Java**: `@SuppressWarnings` (matched on the `disabled_types` channel).
  - **Rust**: every `#[allow(...)]` and `#[expect(...)]` attribute, including
    `#![allow(...)]` crate-root forms and single-level
    `#[cfg_attr(..., allow(...))]` / `#[cfg_attr(..., expect(...))]` attributes
    that apply `allow` or `expect`, reported at the attribute regardless of the
    lint named. `#[derive]`, `#[deny]`, `#[warn]`, `#[cfg(...)]`, `cfg_attr`
    predicates such as `#[cfg_attr(allow, derive(Clone))]` and nested
    `#[cfg_attr(..., cfg_attr(...))]` attributes (not expanded recursively) are
    not suppressions.
  - **Python**: `typing.no_type_check` and `typing.no_type_check_decorator`
    references (described under [Python](#python) below).
- **Built-in external profiles (enabled by default)**:
  - **`foreign-suppressions` (all 7 languages, `comments` channel)**: `noqa`,
    `pyright: ignore`, `mypy: ignore`, the `eslint-disable` family (`-line`,
    `-next-line`), `nolint` and `lint:ignore`.
  - **`java-static-analysis` (Java)**: `@SuppressFBWarnings`
    (`annotation_suppression`, `simple_name`) plus case-insensitive `NOSONAR`,
    `CHECKSTYLE: OFF` and `noinspection` (`comment_suppression`,
    `disabled_types` channel).

The `comments` channel skips `pluvy: ignore-next-line` directive candidate lines,
whereas the `disabled_types` channel inspects every comment node (including
directive reason text) and applies to any language declaring a
`channel: "disabled_types"` marker. Disabling `foreign-suppressions` or
`java-static-analysis` via `external_semantics.disable_builtin_profiles` stops
reporting those external tool markers while leaving core language suppressions
and approved next-line directive validation active. For both built-in and
project-custom profiles, `comment_suppression` (`token` ×
`exact`/`around_colon` × `comments`/`disabled_types`) is supported across all 7
built-in languages, whereas `annotation_suppression` (`resolved` or
`simple_name`) is supported in Java only; unsupported `(language, kind, variant)`
combinations fail closed with exit code 2 before parsing even when
`type.suppression` is disabled. Disabling `type.suppression` removes its sole
consumer rule from `--all` liveness checks, so unmatched project-custom
suppression declarations emit no `policy.external_semantics` warning while the
checker is disabled.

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
Import aliases for `no_type_check` and `no_type_check_decorator` resolve in the
scope visible at the marker reference. Class-body imports are visible to
definition-site expressions such as method signatures, defaults and decorators,
but not to method bodies or nested class bodies, and `global` / `nonlocal`
redirection, conditional execution and control-flow-sensitive import order are
not tracked.

## Configuration

**Options**: None beyond `enabled` (boolean, default `true`).

Correct — disabling reports nothing, and no approval file or hash is involved:

```json
{
  "checkers": {
    "type.suppression": {"enabled": false}
  }
}
```

Incorrect — unknown option:

```json
{
  "checkers": {
    "type.suppression": {"allow_reasons": []}
  }
}
```
