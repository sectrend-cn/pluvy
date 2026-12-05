# `unused.parameter`

[Back to the checker index](../checkers.md)

Reports declared parameters without resolved read usage.

**Severity**: error.

**Languages**: every analyzer.

Python `self`/`cls`, JavaScript `this`, Go receivers, Rust `self` receivers, blank
`_` bindings and Rust names prefixed with `_` (`_unused`) are not candidates.
Positional arguments match by position, keyword-only arguments by name, and
variadic slots separately. Methods linked by resolved inheritance share
parameter-use evidence: a read in any implementation makes the corresponding
parameter used throughout its override family, including base and sibling
implementations and imported bases; extra arguments and parameters unread
throughout the family remain findings, and unrelated same-named methods do not
gain the exemption. Structural interface relationships without resolved
inheritance still need review. Required signature constraints should be explained
rather than fixed by deleting a parameter.

#### TypeScript

TypeScript constructor parameters marked `public`, `protected`, `private` or
`readonly` can declare instance properties, and resolved reads of those
properties count as usage of the exact constructor parameter declaration.
Initialization and writes alone remain insufficient, and ordinary parameters or
unrelated declarations with the same name remain reportable.

#### Java

For Java, resolved `extends` and `implements` contracts link an override family,
and parameter matching stays name/slot based without proving Java signature
compatibility. Explicit unused parameters of public, protected and
package-visible methods, annotated entry points and constructors remain checked
when a body exists. Compact-constructor parameters are not synthesized into
semantic declarations.

#### Rust

Closure parameters (`|a, b|`, including typed and pattern forms such as
`|(a, b)|`) are declared parameters of the closure's own scope, so an unread
closure parameter is reported like any other. Receiver forms `self`, `&self`,
`&mut self` and `self: Box<Self>` are excluded. Names bound by `for`, `while`,
`loop` and `match`-arm patterns are local variables that shadow an outer
parameter of the same name, so an outer parameter that is shadowed without being
read itself is still reported; a `match` arm with a `let` guard forms one
binding sequence where the arm pattern binds first, each guard operand sees
only earlier completed `let` bindings in that guard, and the arm body inherits
the guard's final bindings (so
`match x { Some(()) if let Some(p) = p => p, _ => 0 }` reads the outer
parameter `p` in the guard initializer, while
`match x { Some(y) if let Some(z) = Some(y) => z, _ => 0 }` reports an unread
outer parameter `z`). Same-scope `let`, `if let`, `while let`,
`let`-`else` and `let`-chain bindings open sequential scope regions visible only
to subsequent statements and guarded branches while their initializer
expressions evaluate in the enclosing scope: shadowing a parameter before any
read—such as `fn f(x: i32) { let x = 5; let _v = x; }`,
`if let Some(x) = Some(d)`, `let Some(x) = d else { return; }`, a
`captured_pattern` such as `let y @ Some(x) = d else { return 0; };` (where both
`y` and `x` enter the sequential region), or a `let` chain whose guarded branch
or loop body reads the chain binding instead of the outer parameter (such as
`if let Some(x) = d && let Some(y) = e { x + y }` or
`while let Some(x) = d.take() && let Some(y) = e.take() { let _sum = x + y; }`)—reports
`unused.parameter`, whereas reading the parameter in the rebinding's own
initializer or iterable or in the `else` branch of a `let` chain does not
(including `let x = x + 1`, `if let Some(x) = x`,
`match x { Some(x) => x, None => 0 }`, `for x in x`, `while let Some(x) = x`,
`if let Some(x) = x && let Some(y) = y` where each `let` evaluates its value
where earlier chain bindings are visible and its own binding is not yet visible,
and `if let Some(x) = d && let Some(y) = e { y } else { x }`). Trait implementations do not share
parameter-read evidence across `impl` blocks: each `impl` is checked
independently, matching rustc's `unused_variables` behavior. Explicit argument
reads inside macro invocation arguments (`println!("{}", value)`), inline
format captures (`{value}`) and named format width or precision parameters
(`{value:width$}`, `{value:.decimals$}`, requiring the `$` marker so plain
format type letters such as `{value:x}` are not reads, and skipping a `}` fill
character written before an alignment such as `{value:}>width$}`) inside string
literals of any macro invocation
(`println!("{value}")`, `write!`, `panic!`, `todo!`, `log::info!`, custom
macros) count as reads of the visible value binding at the call site.
Even when the same call also passes an explicit `name = …` named argument,
`{name}` still counts as a read, so an actually unused `p` in
`println!("{p}", p = 7)` is not reported (under-reporting). Format macros
(`println!`, `print!`, `eprintln!`, `eprint!`, `format!`, `format_args!`) are
recognized solely by final path segment without distinguishing locally redefined
macros of the same name: their explicit `name = …` argument name is not counted
as a read (so `println!("{}", msg = p)` still reports an unread parameter `msg`,
and a local user-defined `println!` called as `println!("{}", p = 7)` without
`{p}` in the format string can still report `unused.parameter` even if the macro
body reads `$v`); in macros whose final path segment is not one of those format
names (such as `take!(p = 1)`), `p` counts as an ordinary read. Macro
names—both bare (`work!()`) and qualified at any depth, including
keyword-rooted, absolute and relative prefixes (`crate::work!()`,
`crate::m::work!()`, `facade::log::println!()`)—stay in the macro namespace at
every path level of the macro-name field (including intermediate prefixes such
as `crate::m` in `crate::m::work!()` and `facade::log` in
`facade::log::println!()`: none count as value reads or unresolved member
reads, while reads inside macro invocation arguments remain unaffected) and
loop labels (`'outer: loop`) are not value reads, so neither counts as reading
a same-named parameter. A
method called only inside a macro invocation (`p.len()` in `println!`) leaves
the receiver read resolved and records the member as uncertain within Rust files
only; `macro_rules!` definition bodies are skipped completely by read
collection.

Known limits: declarations and references match by source spelling, so raw
identifiers such as `r#p` do not match `p` (for example,
`pub fn go(r#p: String) { println!("{}", p); }` reports `unused.parameter` on
`r#p`); `#[cfg(...)]` and `#[cfg_attr(...)]` predicates are not evaluated; and
in changed modes (`--base` / `--staged`), editing any line of a direct item
declared inside an `impl`, `trait` or inline `mod` body (excluding comments and
outer attributes—including methods, functions, associated `const`/`type` items,
`static` items, multi-line `use` declarations and `struct` declarations with
their fields) selects only that item, editing the block header (through the
opening `{` line and any trailing comment on that line) selects the whole block,
and adding or editing only an outer attribute line or standalone doc-comment
line above a function does not select the function (use `--all` or edit the
function itself).

## Configuration

**Options**: None beyond `enabled` (boolean, default `true`).

Correct:

```json
{
  "checkers": {
    "unused.parameter": {"enabled": false}
  }
}
```

Incorrect — unknown option:

```json
{
  "checkers": {
    "unused.parameter": {"ignore_prefix": "_"}
  }
}
```
