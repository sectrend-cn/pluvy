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
| Rust | A declared `-> T` return type proves a result unless it is `()` or `!`, and calls returning `()` or `return ();` do not count; an unannotated function or closure proves a result only from non-unit `return` expressions or a literal/constructor tail expression, so a semicolon-free tail call such as `let f = || { helper() }; f();` is not guessed when `helper` has no proven non-unit return. Calls inside macro bodies are not classified. |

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
