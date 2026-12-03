# `function_size`

[Back to the checker index](../checkers.md)

Reports function metric violations. One checker owns all five function
diagnostics, `size.lines`, `size.statements`, `size.complexity`, `size.nesting`
and `size.parameters`, and its single `enabled` switch controls all of them.

**Severity**: error for every one of the five diagnostics.

**Languages**: every analyzer.

Metrics are syntax metrics, not compiler control flow graphs, so case and
exception semantics differ between languages. Complexity starts at one and
increments for recognized branches, loops, catches, non-default cases,
conditional expressions, comprehension decisions and short circuit operators.
Nesting counts nested recognized control constructs; Python `elif` alternatives
share their parent's depth. Blank lines, comments and Python docstrings are
excluded from the line span, while signatures and nested bodies are counted.
Nested functions receive independent control-flow checks and do not inflate the
enclosing function's complexity. Formatting and line length stay language-tool
checks.

| Language | Language-specific metric rules |
| --- | --- |
| Go and Python | Go grouped parameter names count separately, and Go receivers plus Python `self`/`cls` do not consume the argument budget. |

#### Java

Java measures methods, constructors, compact record constructors and lambdas; its
receivers do not consume the argument budget and varargs count once. Its control
metrics count branches, loops including enhanced `for`, catches, non-default
switch labels, ternaries and short-circuit operators, with nested lambdas
measured independently.

#### Rust

Rust measures functions and closures; `self` receivers (including `self`, `&self`,
`&mut self` and typed receivers such as `self: Box<Self>`) do not consume the
argument budget, comments inside a parameter list are not counted, and each
top-level parameter pattern counts once, including wildcard `_` closure
parameters (for example `(a, b): (i32, i32)` counts as one, while
`|(a, b), (c, d)| 0` and `|_, _| 0` each count as two). Complexity counts
`if`/`else if` and `if let` expressions, `for`, `while` and `loop` expressions,
each `match` arm, the `?` operator and short-circuit operators; `else if` chains
nest one level deeper, as in Java. Statements include `let`, `const` and
`static` declarations, expression statements (including semicolon-free control
expressions such as `if true {}` in statement position), loop body statements
(`while`, `for` and `loop`), branch tails of non-value `if`/`match` expressions
(such as `if true { foo() }` in a unit-returning function, which counts as two
statements), and tail expressions of blocks in statement position (such as
`{ foo() }` followed by another statement). A function body is a value position
only when the function declares a non-unit return type (`-> T` where `T` is not
`()`): its tail expression—whether a plain expression or a control construct
such as `if` or `match`—does not count as a statement, so under the default
limit of 50, a non-unit function with 50 statements plus a tail expression does
not report `size.statements`, whereas a 51st statement reports `is 51`. In a
unit-returning function (omitted return type or `-> ()`), the body is not a
value position, so its tail expression counts as a statement just like a
semicolon-terminated statement. Closure bodies remain value positions for
ordinary tail expressions, while a semicolon-free control expression at the tail
of a closure block still counts as a statement. Semicolon-free
expressions inherit value position only in true value positions (`let`,
`const` and `static` item initializers—so a closure expression body such as
`pub const F: fn(bool, bool) -> i32 = |c, d| if c { 1 } else if d { 2 } else { 3 };`
inherits value position across its branches and does not count them as
statements, whereas a semicolon-terminated `if` inside a closure block still
counts—call arguments, `return`, non-unit function/closure tail expressions,
closure expression bodies whose closure is itself in value position such as
`let _g = |c: bool, d: bool| if c { 1 } else if d { 2 } else { 3 };`, `match`
arm values inheriting the position of their `match` expression such as a tail
`match c { true => if c { 1 } else if d { 2 } else { 3 }, false => 0 }`, and
branch tails of `if`/`else if`/`match` expressions themselves in value position,
so an `else if` chain returned from a non-unit function such as
`if c { 1 } else if d { 2 } else { 3 }`, inside a value-positioned closure
expression body, or inside a value-positioned `match` arm inherits value
position across every branch rather than counting each branch tail separately,
whereas non-tail `if`/`match` statements such as `if c { 1 } else { 2 };` or
`match c { true => if c { 1 } else if d { 2 } else { 3 }, false => 0 };` still
count as statements): a
`let` binding with a single-value or nested-value block initializer such as
`let x = if cond { 1 } else { 2 };`, `let x = unsafe { a + b };` or
`let x = {{1}};` counts as one statement, whereas inner statements inside a
multi-statement value block such as `let x = { one(); two(); 3 };` are still
counted (excluding only its tail value). Nested closures and nested items are
measured independently. In changed modes (`--base` / `--staged`), editing any line of a direct item
declared inside an `impl`, `trait` or inline `mod` body (excluding comments and
outer attributes—including functions, methods, associated `const`/`type` items,
`static` items, multi-line `use` declarations and `struct` declarations with
their fields) selects only that item, editing the block header (through the
opening `{` line and any trailing comment on that line) selects the whole
block, and adding or editing only an outer attribute line or standalone
doc-comment line above a function does not select the function (use `--all` or
edit the function itself).

## Configuration

**Options**: `enabled` (boolean, default `true`); `lines` (integer, at least 1,
default 50); `statements` (integer, at least 1, default 50); `complexity`
(integer, at least 1, default 10); `nesting` (integer, at least 1, default 3);
`parameters` (integer, at least 1, default 5). Maxima are inclusive; strings,
booleans and fractions are rejected.

Correct — per-metric thresholds are checker options and may be set one by one:

```json
{
  "checkers": {
    "function_size": {"lines": 40, "complexity": 8}
  }
}
```

Incorrect — the five thresholds are named `lines`, `statements`, `complexity`,
`nesting` and `parameters`; `max_lines` is not one of them, and a separate
`size.lines` checker entry is rejected because the five `size.*` diagnostics are
not independently configurable:

```json
{
  "checkers": {
    "function_size": {"max_lines": 40},
    "size.lines": {"maximum": 40}
  }
}
```

An approved next-line exception for one metric names that diagnostic ID, for
example `size.lines`, never the `function_size` checker key.
