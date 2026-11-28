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
read itself is still reported. Rebinding an existing parameter or local variable
of the same name in the same scope with `let` or `if let` is recorded by the
shared index as a reassignment to the original binding rather than a fresh
binding, so an outer parameter that is never read before being rebound may go
unreported. Trait implementations do not share
parameter-read evidence across `impl` blocks: each `impl` is checked
independently, matching rustc's `unused_variables` behavior. Explicit argument
reads inside macro bodies (`println!("{}", value)`) count, whereas a parameter
referenced only through an inline format capture (`println!("{value}")`) may
still be reported as unused; a method called only inside a macro (`p.len()` in
`println!`) leaves the receiver read resolved but records the member as
uncertain rather than resolved.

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
