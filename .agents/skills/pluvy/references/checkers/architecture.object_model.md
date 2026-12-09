# `architecture.object_model`

[Back to the checker index](../checkers.md)

Reports public module-level functions (exported uppercase-initial package-level
functions in Go, and non-underscore module-level functions in other supported
languages) in the configured core domain, service and extension implementation
paths, where behavior must belong to objects.

**Severity**: error.

**Languages**: every analyzer registers the check, but only grammars that have
module-level functions can produce findings. Candidates differ by language:

| Language | Candidates |
| --- | --- |
| Python, JavaScript, TypeScript and TSX | module-level function declarations, and JavaScript/TypeScript/TSX function-valued declarations, whose name does not start with `_`. A lowercase name such as `check` is reported exactly like `Check`; no export keyword is required. |
| Java | no findings. Java has no module-level functions; its methods belong to classes, which are the object seam this check asks for. |
| Rust | file top-level `fn` declarations (in any `.rs` file) whose name does not start with `_`, with or without `pub`, including `fn main` (whose `unused.function` exemption does not apply here). Functions inside inline `mod`, `impl` or `trait` bodies are not file top-level and produce no findings. |

Go checks export status (uppercase initial letter), while Python, JavaScript,
TypeScript, TSX and Rust check the leading underscore.

#### Go

Exported package-level functions whose name begins with an uppercase letter
(such as `func Check` or Unicode uppercase `func Écrire`). Unexported lowercase
package-level functions (such as `func check` or `func main`) and receiver
methods (such as `func (r Rule) Check`) are not reported.

## Configuration

**Options**: `enabled` (boolean, default `true`); `paths` (list of path patterns,
default empty); `exclude` (list of path patterns, default empty).

A file is inspected only when its repository-relative path matches `paths` and
does not match `exclude`. An empty `paths` list provides no project-specific
facts to enforce, so nothing is reported and `exclude` alone never adds a file to
the scope. Omitting `exclude` inspects every file selected by `paths`.

Both lists use the same case-sensitive shell matching as the top-level `include`
and `exclude`, and both are resolved against the repository root rather than
against `paths`. A `*` also matches `/`, so the pattern `src/*` covers
`src/domain/rules.py` as well as `src/rules.py`; use a narrower pattern when a
directory level must not be crossed. `exclude` only narrows this checker: it does
not remove files from the audit, and other checkers still report them.

Correct — inspect extension modules but skip the test and entry-point files:

```json
{
  "checkers": {
    "architecture.object_model": {
      "paths": ["src/extensions/*"],
      "exclude": ["src/extensions/*_test.py", "src/extensions/main.py"]
    }
  }
}
```

Incorrect — `class_modules` is not a valid key; the same globs belong under
`paths` and `exclude`:

```json
{
  "checkers": {
    "architecture.object_model": {"class_modules": ["src/languages/*"]}
  }
}
```
