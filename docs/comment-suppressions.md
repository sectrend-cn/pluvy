# Approved next-line diagnostic exceptions

Every supported language accepts a standalone line comment on the physical line
immediately before a finding, using that language's line-comment marker (`#` for
Python; `//` for Go, Java, Rust, JavaScript, JSX, TypeScript, and TSX):

```ts
// pluvy: ignore-next-line type.broad -- Serialized test input.
const input = JSON.stringify(payload);

// pluvy: ignore-next-line type.broad -- Expected wire response.
assert.equal(result.content, JSON.stringify(expected));
```

```python
# pluvy: ignore-next-line type.annotation -- Legacy adapter boundary.
value: object = read_payload()
```

```go
// pluvy: ignore-next-line type.broad -- Generated wire payload.
type Payload any
```

```java
// pluvy: ignore-next-line type.broad -- Framework callback signature.
void handle(Object value) { consume(value); }
```

```rust
// pluvy: ignore-next-line type.broad -- Erased audit payload.
fn erase(value: Box<dyn Any>) { consume(value); }
```

## Approval requirements

Use a next-line directive only after obtaining explicit human approval for that
exception. The non-blank reason after `--` records that approval; it does not
prove safety on its own. Revisit the exception whenever the surrounding code or
its callers change.

Foreign linter and type-checker suppression markers are prohibited by default
across all supported languages and report `type.suppression`:

- **All languages (shared external directives)**: `noqa`, `type: ignore`,
  `pyright: ignore`, `mypy: ignore`, `@ts-ignore` / `@ts-expect-error` /
  `@ts-nocheck`, `eslint-disable` variants (`eslint-disable`,
  `eslint-disable-next-line`, `eslint-disable-line`), `nolint`, and
  `lint:ignore`. Projects that deliberately allow specific shared external
  directives may list them in `checkers["type.suppression"].external_directives`
  (default `[]`). Entries are whitespace-normalized (trimmed and internal runs
  collapsed to one space), case-sensitive, and matched exactly per directive;
  blank entries fail configuration validation. A comment mixing allowed and
  disallowed directives still reports every disallowed directive. When
  `external_directives` is empty, a finding anchors at the comment start; when
  non-empty, each disallowed directive anchors at its own start line and column
  (including across multi-line block comments). `pluvy:` directives are
  unaffected (existing behavior: a `pluvy:` candidate comment skips
  external-directive scanning).
- **Java additionally (not allowlistable)**: `NOSONAR`, `CHECKSTYLE:OFF`,
  `noinspection`, `@SuppressWarnings`, and `@SuppressFBWarnings` (keep those
  markers out of the reason text in Java files as well, since Java's comment
  check matches them independently).
- **Rust additionally (not allowlistable)**: every `#[allow(...)]` and
  `#[expect(...)]` attribute, including `#![allow(...)]` crate-root forms and
  `#[cfg_attr(..., allow(...))]` / `#[cfg_attr(..., expect(...))]` attributes,
  whatever lint they name; fix the code instead of silencing rustc or clippy.
- **Python additionally (not allowlistable)**: `typing.no_type_check` and
  `typing.no_type_check_decorator` markers.

Writing any Java-, Rust- or Python-owned marker into `external_directives` has
no exempting effect; those markers remain reported.

## Selector and placement rules

- **Exact diagnostic ID**: Name one registered diagnostic ID for the file's
  analyzer—for example `size.lines` rather than the `function_size` checker key.
  Unknown IDs, wildcards, comma-separated lists, `type.suppression`, and the
  run-level `test.deletion` diagnostic are rejected as `type.suppression`.
- **Standalone physical line**: Place the directive on its own line immediately
  above the line where the finding starts. Trailing end-of-line comments, block
  comments (`/* ... */` in Go, Java, Rust, and the JavaScript family), file-wide
  directives, missing reasons, and blank or comment lines between the directive
  and its target report `type.suppression` and do not suppress any finding.
- **Exact target coverage**: Every finding on that immediately following line
  matching the named diagnostic ID is omitted; all other rules and lines remain
  active. For example, suppressing `type.broad` on a mixed line covers both
  broad annotations (`any`, `unknown`) and serialization calls on that line—split
  mixed statements first if approval applies to only one part.
- **No unused directives**: A syntactically valid directive whose target line
  emits no matching finding (including when its checker is disabled) reports
  `type.suppression`.

## Snapshot and changed-scope behavior

Pluvy reads suppression comments from the exact immutable source snapshot under
audit: `--staged` reads Git index blobs rather than unstaged working-tree edits.
In `--base` and `--staged` runs, unused-directive checks run only when the
target line falls within the audited change scope, so partial audits do not
flag unrelated files.

Maintainer and implementation details for the suppression parser live in the
skill reference at
[comment-suppressions.md](../.agents/skills/pluvy/references/comment-suppressions.md).
