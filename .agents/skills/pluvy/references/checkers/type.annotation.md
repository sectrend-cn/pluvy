# `type.annotation`

[Back to the checker index](../checkers.md)

Reports broad or bare Python annotations and invalid forward annotations.

**Severity**: error.

**Languages**: Python only.

Broad markers are `Any`, `object`, `JsonValue` and `BaseModel`. Bare built-in and
typing generics are reported, including `list`, `dict`, `set`, `tuple`,
`frozenset`, `List`, `Dict`, `Set`, `Tuple`, `Mapping`, `MutableMapping`,
`Sequence`, `Iterable`, `Iterator` and `Callable` without parameters. `Callable`
with an ellipsis parameter list is reported as well. `Literal[...]` contents are
not flagged, and `Annotated[T, ...]` checks only its payload type `T`. A forward
annotation given as a string is reported when it does not parse as a single valid
annotation expression. Broad markers in type positions interpreted by
`type.annotation` (parameter, return and variable annotations, the payload type
`T` of `Annotated[T, ...]`, `Optional[Any]`, `dict[str, Any]` and subscripted
broad bases such as `Any[int]`) are reported only by `type.annotation` and are
not duplicated as `type.broad`. `Annotated` runtime metadata (arguments after
`T`) and `Literal[...]` arguments are not deduplicated merely for appearing
inside an annotation subtree, and references outside annotations (such as
type-alias assignments, `cast` arguments, `return` expressions or defaults)
remain reported by `type.broad`; `type.assertion` is unchanged.

**Options**: None beyond `enabled` (boolean, default `true`).

Correct — the checker keeps its defaults and no option is needed:

```json
{
  "checkers": {}
}
```

Incorrect — `type.annotation` has no additional options:

```json
{
  "checkers": {
    "type.annotation": {"strict": true}
  }
}
```
