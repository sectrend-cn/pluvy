# Approved next-line diagnostic exceptions

Python, Go, Java, Rust, JavaScript, JSX, TypeScript and TSX support a standalone line
comment using the language's own marker: `#` for Python and `//` for Go, Java, Rust
and the JavaScript family.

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

Use this only for an explicitly approved exception. The nonblank reason records
human approval; it is not proof of safety. Reviewers must reconsider the exception
when the code changes purpose. Independently of this mechanism, foreign
suppression directives stay prohibited across every supported language and
report `type.suppression`:

- **Core language/compiler suppressions (always active)**: `type: ignore`,
  `@ts-ignore`, `@ts-expect-error` and `@ts-nocheck` across all languages;
  Python `typing.no_type_check` and `typing.no_type_check_decorator`; Java
  `@SuppressWarnings`; and Rust `#[allow(...)]` / `#[expect(...)]` attributes
  (including `#![allow(...)]` crate-root and `#[cfg_attr(..., allow(...))]` /
  `#[cfg_attr(..., expect(...))]` forms).
- **Built-in external profiles (enabled by default)**: `foreign-suppressions`
  adds `noqa`, `pyright: ignore`, `mypy: ignore`, the `eslint-disable` family
  (`-line`, `-next-line`), `nolint` and `lint:ignore` across all seven
  languages; `java-static-analysis` adds `@SuppressFBWarnings` and the
  case-insensitive comment markers `NOSONAR`, `CHECKSTYLE: OFF` and
  `noinspection` for Java.

The selector must be one exact diagnostic ID registered for the source's analyzer,
including metric IDs such as `size.lines` rather than the `function_size` checker
configuration key. Unknown IDs, wildcards, lists and `type.suppression` itself are
invalid. No configuration switch, approval-file loader or hash is involved.

Only findings with the exact source path, immediately following physical line,
and diagnostic ID are omitted from the normal findings collection. Every matching
finding on that line is covered. Other rules and lines remain active. In particular,
`type.broad` also covers broad annotations: `unknown` or `any` on the target line
is suppressed along with encoding findings. Split mixed-purpose lines before
annotating if approval covers only encoding. Multiline expressions are covered
only where diagnostics start; a nested encoder starting later needs its own
comment. Blank lines and other comments are never skipped.

Only actual parser comment nodes are considered. Strings and template-literal
text cannot suppress anything. Trailing directives, block comments (Go, Java, Rust and
the JavaScript family `/* ... */`; Python has no block comment form), file-wide
forms, missing reasons and malformed syntax produce `type.suppression` and do not
suppress any finding. A valid
directive with no matching diagnostic on its target produces the same error.
Existing per-checker enable flags still apply: a disabled rule emits no findings,
so a directive selecting it is unused when suppression validation is enabled.
The report schema, checker execution and native exit semantics are unchanged.

External `comment_suppression` declarations are supported across all seven
built-in languages (`token` × `exact`/`around_colon` ×
`comments`/`disabled_types`), whereas `annotation_suppression` (`resolved` or
`simple_name`) is supported in Java only; unsupported `(language, kind, variant)`
combinations fail closed with exit code 2 before parsing (even when
`type.suppression` is disabled). External `comment_suppression` declarations use fixed literal matching in
`suppressions.py`—no user-controlled regular expressions are compiled or run
from JSON profiles. Each declaration precomputes literal segments (with
`whitespace: "around_colon"` skipping whitespace around `:`), longest-first
literal suffixes, fixed word boundaries and a fixed equal-length
case-insensitive translation table. `SuppressionRule.check(context)` evaluates
two channels independently:

- **`comments` channel**: inspects `self.syntax.comments(context.root)` while
  skipping prepared `DirectiveSyntax` candidate nodes, matching core
  `type: ignore` / `@ts-*` markers and external `comment_suppressions`
  (`channel: "comments"`, including `foreign-suppressions`). One comment emits
  at most one finding while recording liveness for every matched project
  declaration before any boundary exemption.
- **`disabled_types` channel**: merges `self.syntax.disabled_types(context)`
  with comment nodes matching `disabled_type_comment_suppressions`
  (`channel: "disabled_types"`, including `java-static-analysis`) **without**
  skipping directive candidate lines, deduplicated by `Node.id` and recording
  liveness before boundary exemptions. Any language may declare custom
  `channel: "disabled_types"` markers; in Java, a valid directive whose reason
  cites `NOSONAR`, `CHECKSTYLE: OFF` or `noinspection` (case-insensitive)
  therefore reports one additional `type.suppression` finding on the directive
  line while still suppressing its target. Keep such markers out of the reason;
  the reason field only records approval.

In Java, `JavaSuppressions.disabled_types(context)` retains only core
`@SuppressWarnings` alongside external `annotation_suppressions` and
`annotation_suppression_names` (including `@SuppressFBWarnings` from
`java-static-analysis`), resolved via the canonical `JavaAnnotationResolution`
in `languages/java/annotation_resolution.py`.

When `SuppressionRule.check(context)` receives an unprepared `TreeContext`
(`context.external_semantics is None`), it compiles
`ExternalSemantics.from_policy(context.policy)` fail-closed and attaches a
context-local `ExternalSemanticUsage` if absent; normal `AnalysisSession` runs
reuse the session-attached instances without recompiling.

## Snapshot and scope behavior

The analyzer reads comments from the same immutable source snapshot it checks.
Staged audits use index blobs; adding or removing a disk-only comment cannot
change a staged result. Comment additions select the following target before
expanding affected definitions/statements. Deletion/replacement hunks containing
a removed `pluvy:` marker conservatively select the following boundary;
this textual scope hint cannot authorize suppression. Parser evidence from the
current audited snapshot alone determines which directives are valid.

Unused-directive validation runs only when the target is in the selected scope.
A target edit can therefore expose a stale directive just outside that scope,
while an unrelated partial audit does not report false unused directives.

## Ownership and verification

`languages/comments.py` owns the single shared, parameterized `DirectiveSyntax`.
Each consumer supplies that grammar's comment node types and line marker, and
`DirectiveSyntax.candidates(context)` filters `TreeContext.nodes` (the
snapshot's lazily materialized document-preorder tuple of named syntax nodes),
so grammars with distinct line and block comment node types are filtered
accurately without re-walking the tree. Application composition
(`plugins/builtins.py`) binds Python `({"comment"}, "#")`, Go
`({"comment"}, "//")`, Java `({"line_comment", "block_comment"}, "//")`, Rust
`({"line_comment", "block_comment"}, "//")` and the JavaScript family
`({"comment"}, "//")`. The JavaScript family uses the same
shared implementation, so the supported languages stay behaviorally identical by
construction. Shared `suppressions.py` owns `SuppressionEvidence`, the concrete
selector contract, syntax and registered-ID validation, usage validation and
exact diagnostic filtering. During execution, `TypedAnalyzer` prepares
`SuppressionEvidence` once per snapshot on `context.suppression_evidence`, and
both `SuppressionRule` and `CommentSuppressions.parse()` reuse those prepared
candidates only when `evidence.syntax is syntax` (isolating distinct
`DirectiveSyntax` instances by object identity and falling back to
`syntax.candidates(context)` on unprepared contexts or mismatched instances).
Application composition opts in compatible analyzers; shared analysis
has no language identity dispatch. `analysis/scopes.py` expands supplied target
lines; `snapshots.py` retains conservative diff scope hints. Existing ownership
and import policies cover these modules without configuration changes.

`tests/test_line_suppressions.py` covers approved inputs/assertions, multiple and
nested encoders, exact rule/path isolation, broad annotations, invalid selectors,
blank/comment targets, parser literal isolation, stale directives, partial scope
and CRLF/indentation for the JavaScript family, and the same acceptance,
rejection, literal, stale and scope behavior for Python, Go and Java, including
block-comment rejection, per-language registered-rule selection and the Java
foreign-marker reason case. `tests/test_suppression_evidence.py` covers
single-pass candidate scanning per file with `type.suppression` enabled and
disabled, multi-file session and changed-line isolation, distinct
`DirectiveSyntax` instance isolation and unprepared-context fallback. CLI
regressions in `tests/test_suppression_directives.py` cover
additions, removals and replacements in both changed modes plus disk/index
isolation for the JavaScript family, the full Python matrix and sampled Go and
Java operations. Rust suppression acceptance, block-comment and invalid-directive
rejection, and CLI regressions live in `tests/test_rust.py`.
