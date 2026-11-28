# `type.broad`

[Back to the checker index](../checkers.md)

Reports recognized broad type markers and JSON serialization of internal values
outside a proven output or a permitted library input.

**Severity**: error.

**Languages**: every analyzer, with different markers:

| Language | Markers |
| --- | --- |
| Python | `typing.Any`, `typing_extensions.Any` and `pydantic.JsonValue` references, plus internal `json.dumps`, `dump_json` and `model_dump_json` results |
| Go | `any` and empty interfaces, plus imported `encoding/json` `Marshal`/`MarshalIndent` results |
| Java | `java.lang.Object`, unbounded wildcards and recognized raw collections, plus recognized Gson/Jackson results |
| JavaScript and JSX | `JSON.stringify` results only; JavaScript has no type annotations to check |
| TypeScript and TSX | `any`, `unknown`, `object` and empty object types, plus `JSON.stringify` results; a generic type argument such as the second `unknown` in `Record<string, unknown>` is matched at its own node |

An encoding is permitted when it flows exclusively to a proven output or to a
configured library input. Unshadowed `print`, standard streams, `pathlib`
`write_text` and writes to an enclosing writable text `open` context count as
outputs. A local binding is permitted only when it has one assignment and every
resolved read reaches permitted output; internal consumers, reassigned carriers
and `json.loads(json.dumps(payload))` round trips remain findings. Merely listing
the encoder's module in `third_party_modules` does not exempt its output.
Computed members, destructured aliases, runtime monkey-patching,
control-flow-sensitive reassignment and cross-function value flow are not proved.

#### Java

Java markers separate standard-library erasure from project names: recognized raw
standard collections need explicit import or qualified-name evidence, and locally
declared or explicitly imported custom `Object` and collection names are not
mistaken for standard-library erasure. Bounded wildcards retain their bound, and
parameterized containers are still checked for nested broad types. Raw collection
recognition is deliberately finite and does not infer arbitrary user-defined
generic declarations.

#### Rust

Broad markers are `dyn Any` (`std::any::Any`, `core::any::Any`, `alloc::any::Any`,
including bounded forms such as `dyn Any + Send`) and `serde_json::Value` paths,
including leading `::` or spaced spellings, variant paths such as
`serde_json::Value::Null`, imported `Value::Null`, and `use ... as` or `self as`
alias variant paths (for example `use serde_json::Value as Json; Json::Null`). A
bare `Value` requires an explicit `use serde_json::Value` (or `as` alias) import,
so a locally declared `Value` type or a `use serde_json::*` wildcard import is not
mistaken for it. Recognized encoders are `serde_json::to_string`,
`to_string_pretty`, `to_vec` and `to_value` (spelled through explicit `use`
bindings, `use ... as` or `self as` aliases, leading `::` or crate-qualified
paths), and recognized decoders are `from_str`, `from_slice`, `from_value` and
`from_reader`; a locally declared `mod serde_json` is not treated as the external
encoder, and `to_writer` and `impl Serialize::serialize` methods are not
classified. Encoded results are tracked through `?`, `.await`, borrows (`&`) and
single-assignment `let` bindings, and are exempt only when the encoded value itself
directly reaches a permitted output or third-party input; struct, tuple and array
literals (`Envelope { body: payload }`) do not prove container forwarding, and
derived values (`payload.len()`, `body.as_bytes()`) do not exempt the carrier (use
`serde_json::to_vec` with `stdout().write_all(&bytes)` rather than `to_string` with
`write_all(body.as_bytes())`). Permitted outputs are `println!`, `print!`,
`eprintln!` and `eprint!` arguments (including inline format captures such as
`println!("{payload}")`, unless shadowed by a local `macro_rules!` of the same name
in the file; printing only a derived value does not exempt the carrier),
`std::io::stdout()`/`stderr()` (optionally `.lock()`) `write_all`/`write`/`writeln`
payload `0`, `std::fs::write` payload `1`, and `std::fs::File::create(...)`
(including `File::create("x")?.write_all(...)`) `write_all`/`write` payload `0`;
standard stream and file outputs require receiver proof, so calling
`std::io::Write::write_all` by method or trait name and argument position alone is
not accepted, and memory buffers such as `&mut Vec::new()` are not outputs. Type
checking does not descend into macro bodies (token trees such as `vec![...]` or
`format!("{}", serde_json::to_string(&x)?)`), so broad markers and encoder calls
written inside macro invocations are not inspected. No Rust `instance_outputs` are
recognized; use explicit `outputs` entries, which also match macro invocations such
as `vendor::publish!("{}", payload)` with zero-based top-level comma-separated
arguments (skipping only a leading format string literal when present). Known
limits: rebinding an encoded result with `let` to a name already used by a
parameter in the same scope is treated by the shared index as a reassignment
rather than a single-assignment binding and may report `type.broad` even when the
rebound value reaches a permitted output; method names alone never prove a
terminal output (local trait methods such as `write_all` or `writeln` cannot be
distinguished without receiver proof); async runtime file APIs such as
`tokio::fs::write(...).await` are not recognized built-in outputs; and nested
`#[cfg_attr(..., cfg_attr(...))]` attributes are not expanded recursively.

## Configuration

**Options**: `enabled` (boolean, default `true`); `encoding` (object, default all
four lists empty):

- `encoders`: exact qualified API identities whose result is serialized data, or
  the restricted receiver-agnostic member form `*.member`. A bare method name
  remains an exact qualified identity.
- `decoders`: exact qualified reconstruction functions. Passing an encoding into
  one remains a finding, including through callable aliases or forwarded locals.
- `outputs`: declared output calls, each `{"call": ..., "arguments": [...],
  "keywords": [...]}`, where `arguments` holds zero-based nonnegative positional
  indexes and `keywords` holds Python keyword names. At least one selector is
  required; an empty selector list does not mean all arguments.
- `instance_outputs`: approved class-owned output members, each `{"path": ...,
  "class_name": ..., "member": ..., "arguments": [...]}`. The path is an exact,
  case-sensitive, normalized repository-relative POSIX path; class and member
  names are ASCII JavaScript identifiers; `arguments` is a non-empty list of
  zero-based nonnegative indexes.

API identities are non-empty strings without whitespace or the characters `*`,
`?`, `[` and `]`; the sole exception is the `*.member` encoder form, which uses
a `*.` prefix followed by one ASCII identifier. Names are exact and case-sensitive
and use resolved import
identities rather than local spellings, so `from orjson import dumps as pack`
matches `orjson.dumps`. A `*.member` entry matches explicit-receiver member calls
by member name; bare calls and Java implicit-receiver calls do not match.
Member-level recognition (built-in pydantic entry points and `*.member` entries)
matches only the explicit member name at the call site and does not follow
aliases or parenthesized callees; `dump = ADAPTER.dump_json; dump(item)` and
`(item.model_dump_json)()` are not recognized. Boolean,
string and fractional indexes are rejected.
These lists extend built-in recognition; they never remove built-in encoders,
decoders or output checks, and they never exempt `Any`, casts or incoming library
results.

Correct:

```json
{
  "checkers": {
    "type.broad": {
      "encoding": {
        "encoders": ["orjson.dumps"],
        "decoders": ["orjson.loads"],
        "outputs": [
          {"call": "transport.publish", "arguments": [1], "keywords": ["body"]}
        ]
      }
    }
  }
}
```

Incorrect — an output without a payload selector, an unrestricted wildcard
encoder identity (`orjson.*`; only the `*.member` form is accepted), and the
superseded `type.erasure` key are all rejected:

```json
{
  "checkers": {
    "type.broad": {
      "encoding": {
        "encoders": ["orjson.*"],
        "outputs": [{"call": "transport.publish"}]
      }
    },
    "type.erasure": {"enabled": false}
  }
}
```
