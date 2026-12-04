# `unused.return`

[Back to the checker index](../checkers.md)

Warns when a known non-void return value is discarded.

**Severity**: always a warning. Warnings are labelled in text reports and remain
in JSON `findings`, and they never change the exit code: a run with only these
warnings exits 0. Treat them as review evidence, not a failing gate.

**Languages**: every analyzer.

A known non-void local or resolved imported function result discarded as a
standalone call, a Python or Go `_` assignment, a Rust `let _ = call;` or a
JavaScript `void` expression produces a warning. Unknown external return types are not guessed. Promises,
coroutines, generators and containers remain values even when their payload is
`void` or `None`; Java `Void` and Go empty structs also remain values. TypeScript
and TSX direct generic results, Python imported `Callable[..., R]` contracts and
JavaScript forwarding of an unchanged callback parameter can prove a result; a
callback's declared contract takes precedence over its body.

| Language | Discarded-return rules |
| --- | --- |
| Java | A Java overload family that mixes void and non-void members does not produce a discarded-return warning. |

#### Rust

A declared `-> T` return type proves a result unless it is `()` (including
commented or parenthesized unit types such as `-> (())`, `-> (/*c*/)` and
`-> ((/*c*/))`) or `!`, while
calls returning `()`, `return ();` and `return *&();` do not count; a tuple type
with its own top-level comma (such as `-> ((),)` or `-> (i32,)`) is a
one-element tuple rather than unit, so discarding `h();` or
`let g = || h(); g();` warns. An
unannotated function or closure proves a result only when a `return` or tail
expression in its own body (traversal does not descend into nested functions or
closures, so `fn outer() { fn inner() -> i32 { return 1; } let _v = inner(); }`
followed by `outer();` does not warn) is a value expression: a literal (integer,
float, string, boolean or char), struct literal, array, tuple, closure (such as
`|| || 1`), unary or binary expression whose operands are all value expressions
(such as `-1`, `3 + 4` or `|| 1 + h()` when `h` carries a non-unit return
annotation), a parenthesized value (ignoring comments, such as `(/*note*/1)`),
or a call resolved via the shared index to a same-file function carrying a
non-unit return annotation (matched by the resolved target declaration rather
than by name, including through in-file `use` aliases and generic turbofish
calls such as `use crate::h as k; let g = || k(); g();`, `k::<i32>();` and
`let g = || k::<i32>(); g();`, which warn, so a root `fn h() {}`
is not confused with `mod m { pub fn h() -> i32 { 1 } }`; direct turbofish calls
`h::<i32>()` and turbofish method calls `s.m::<i32>()` resolve as direct
function and method calls respectively). Unit values,
identifiers, paths, `if`/`match` expressions, method calls (including generic
turbofish method calls such as `|| p.n()` and `|| p.n::<i32>()`), unannotated or
unresolved callees (such as `let f = || { helper() }; f();` when `helper` has
no return annotation, whereas `fn helper() -> i32` warns), cross-file or
imported callees, macro invocations (`work!()`, `crate::work!()`,
`crate::m::work!()` and relative paths at any depth such as
`facade::log::println!()` stay in the macro namespace at every path level of
the macro-name field—never counting as value reads or unresolved member
reads—and never warn even when a same-named function returns a value, while
reads inside macro invocation arguments remain unaffected), and
calls inside macro bodies are not treated as value expressions.

Known limits: `unused.return` inspects only the written return annotation (or
proven value body) without modeling `async`, `#[must_use]` or type-alias
targets—discarding the `Future` of an unannotated `async fn`
(`async fn work() {}` followed by `work();`) or a value from a `#[must_use]`
function without a return annotation is not reported (under-reporting), whereas
a unit return type written through a type alias (`type U = (); fn act() -> U`)
is treated as non-unit and still warns when discarded; `#[cfg(...)]` and
`#[cfg_attr(...)]` predicates are not evaluated, so when `cfg`-gated same-named
items coexist in one container (such as
`#[cfg(windows)] mod sys { pub fn f() -> i32 { 1 } }` and
`#[cfg(unix)] mod sys { pub fn f() {} }`), a keyword-rooted call resolves to the
first declaration in source order and can warn `unused.return`; and in changed
modes (`--base` / `--staged`), editing any line of a direct item declared inside
an `impl`, `trait` or inline `mod` body (excluding comments and outer
attributes—including methods, functions, associated `const`/`type` items,
`static` items, multi-line `use` declarations and `struct` declarations with
their fields) selects only that item, editing the block header (through the
opening `{` line and any trailing comment on that line) selects the whole block,
and adding or editing only an outer attribute line or standalone doc-comment
line above an item does not select the item (use `--all` or edit the item
itself).

## Configuration

**Options**: None beyond `enabled` (boolean, default `true`).

Correct:

```json
{
  "checkers": {
    "unused.return": {"enabled": false}
  }
}
```

Incorrect — unknown option, and no severity override exists:

```json
{
  "checkers": {
    "unused.return": {"severity": "error"}
  }
}
```
