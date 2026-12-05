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
paths, including when `use serde_json::value::*;` is present), and recognized
decoders are `from_str`, `from_slice`, `from_value` and `from_reader`; a local
`mod serde_json` shadows the external crate only in the module directly enclosing
the `use` declaration or path (a nested `mod` does not affect root-level paths),
whereas leading `::serde_json::...` always refers to the external crate and
retains that external identity for every expanded `use` item (so
`use ::serde_json::to_string as enc;`, `use ::serde_json as ext;`,
`use {::serde_json::to_string as enc};` and
`use ::{serde_json::to_string as enc};` still classify as external encoders even
when a local `mod serde_json` exists), and
`to_writer` and `impl Serialize::serialize` methods are not classified. Encoded
results are tracked through `?`, `.await`, zero-argument `.unwrap()`,
single-argument `.expect(...)` (calls with other argument counts such as
`.unwrap(1)`, `.expect()` or `.expect(a, b)` are not transparent, including
inside macro arguments where top-level argument groups decide arity, so
`println!("{}", p.expect(msg()))` is permitted while `p.unwrap(1)`, `p.expect()`
and `p.expect("a", "b")` still report), borrows (`&`/`&mut`), parentheses, `as`
conversions and single-assignment `let` bindings, and are exempt only when the
encoded value itself directly reaches a permitted output or third-party input;
`.map_err(...)` is not a transparent wrapper, so
`let r = serde_json::to_string(u).map_err(|e| e.to_string())?; println!("{r}");`
treats the result as a derived value and reports `type.broad`. Struct, tuple and
array literals (`Envelope { body: payload }`, or single-element tuples `(p,)` /
`msg = (p,)` and arrays `[p]` inside macro arguments such as
`println!("{:?}", (p,))` or `println!("{:?}", [p])`) do not prove container
forwarding, and derived
values (`payload.len()`, `body.as_bytes()`, `to_string(&u).unwrap().len()`,
range expressions such as `p..`,
slices and indexing such as `&payload[..1]` or `payload[0]`) do not exempt the
carrier (use `serde_json::to_vec` with `stdout().write_all(&bytes)` rather than
`to_string` with `write_all(body.as_bytes())`). Permitted outputs are `println!`,
`print!`, `eprintln!` and `eprint!` arguments (including inline format captures
`{name}`, `{name:?}`, `{name:spec}` and explicit named arguments such as
`println!("{p}", p = payload)` when the first argument is a literal format
string—a non-literal first argument such as `concat!(...)` does not parse
captures; both internal captures and print captures resolve in the value
namespace to the binding visible at the capture site—so an inner type-only
import (`use crate::Ty as p;`) does not intercept `println!("{p}")` from an
outer encoded binding, an inner block
`{ let payload = 1; println!("{payload}"); }` does not exempt an outer encoding,
rebinding before an internal capture in the same scope
(`let p = 0; let p = serde_json::to_string(&1)?; let _s = format!("{p}");`)
binds the capture to the latest encoding and reports `type.broad` while
rebinding after output (`let p = 1; let _s = format!("{p}");`) does not taint
the earlier encoding, `if let`/`while let` (including `let`-chain)
condition-pattern bindings are visible to the guarded branch and to later
conditions and operands of the same `let` chain—so a capture inside the guarded
branch (`if let Some(p) = Some(1) { let _s = format!("{p}"); }`) or in a later
condition or operand of the chain
(`if let Some(p) = Some(1) && let Some(q) = Some(format!("{p}")) { let _s = q; }`)
does not taint an outer encoding that is otherwise only printed, whereas the
`else` branch (including after `else if let`, such as
`if let Some(p) = None::<i32> { let _ = p; } else { let _ = format!("{p}"); }`)
and a condition's own initializer
(`if let Some(p) = Some(format!("{p}")) { let _ = p; }`) resolve to the
enclosing binding and report `type.broad`—and a `for` loop's iterable evaluates
before its pattern binding so `for p in [format!("{p}")] { let _ = p; }`
resolves to the enclosing binding and reports `type.broad`, while captures still
require single assignment so a reassigned binding stays reported and share the
all-reads-to-output rule so `format!("{payload}"); println!("{}", payload);`
still reports; an explicit named argument in a standard format macro (`println!`, `print!`,
`eprintln!`, `eprint!`, `format!` or `format_args!`, matched solely by final
path segment) overrides a same-named inline
placeholder (with raw-identifier
labels `r#name` compared as `name`) so
`format!("{p}", p = 1); println!("{}", p);`,
`format!("{p}", r#p = 1); println!("{}", p);` and
`println!("{msg}", r#msg = p.unwrap())` do not report whereas
`format!("{p}"); println!("{}", p);` and custom macros such as
`take!("{p}", p = 1); println!("{}", p);` still report; `{{`/`}}` escapes do
not capture, `{payload_more}` does not match `payload`, explicit positional and
named arguments share the same payload parsing—stripping comments, `mut`
markers, complete parentheses without a top-level comma and borrow wrappers
(`&`, `&&`, `&mut`) in any nesting order while keeping trailing `?` suffixes
and approved zero-argument `.unwrap()` or single-argument `.expect(...)` calls
transparent (such as `println!("{}", &(p))`, `println!("{}", &&p)`,
`println!("{}", (&(p)))`, `println!("{}", &mut (p))`,
`println!("{}", &(p.unwrap()))`, `println!("{}", &((p)?))`,
`println!("{msg}", msg = &&(p))`, `println!("{msg}", msg = &(p)?)`,
`println!("{msg}", msg = p.unwrap())`,
`println!("{msg}", msg = p.expect("reason"))` and
`println!("{msg}", msg = p?)`)—and a named argument referenced by a
positional placeholder (`{}` or `{N}`, such as
`println!("{}", msg = p.unwrap())`, `println!("{0}", msg = p.unwrap())` or
`println!("{} {}", x, msg = p.unwrap())`) is also accepted, with empty `{}`
placeholders and `.*` precision specs advancing the implicit position
counter—`{:.*}` reads the next positional argument for precision and the
following positional argument for its value (so `println!("{:.*}", 2, msg = p)`
uses `msg` at position `1`), whereas width accepts only a count (integer, `N$`
or `name$`, never a bare `*`, so `*` outside `.*` is only a fill character and
`println!("{:*<5}", 2, msg = p)` leaves `msg` unused; named width/precision
parameters such as `{v:width$}` or `{v:.decimals$}` are read only on the
usage-read side and are never treated as captures on the serialization side,
and `}`-fill skipping is likewise limited to usage reads so format-spec
modifiers after a `}` fill (such as `.*` in `{:}>.*}`) are not parsed on the
serialization side, while the argument before `:` in `{v:}>5}` is still
captured) and `{name}` captures do
not advance the counter (so `println!("{x} {}", msg = p.unwrap())` uses `msg` at
position `0`, and direct payload `println!("{}", msg = p)` behaves identically
to positional `println!("{}", p)`), whereas further derived access
(`println!("{}", p.unwrap()?.as_str())`, `println!("{:?}", &(p.n))`),
unapproved calls (`println!("{msg}", msg = p.unwrap(1))`,
`println!("{msg}", msg = p.expect())`), range expressions
(`println!("{:?}", p..)`, `println!("{:?}", &(p..))` and
`println!("{msg:?}", msg = p..)`), trailing-comma single-element tuples `(p,)`
(kept distinct from parenthesized values by their top-level comma, including
`println!("{msg:?}", msg = (p,))` and `println!("{:?}", &(p,).0)`) and arrays
`[p]` are opaque and report `type.broad`, printing only a derived value does
not exempt the carrier, and format/print macros are recognized solely by final
path segment without modeling local `macro_rules!` shadowing), `std::io::stdout()`/`stderr()` (optionally `.lock()`,
parenthesized/borrowed as `(&mut std::io::stdout()).write_all(...)`, or held in
a single-assignment local) `write_all`/`write` payload `0`,
`std::io::Write::write_all`/`write` when argument `0` (after unwrapping
`&`/`&mut`) is a proven `stdout()`/`stderr()` receiver (optionally `.lock()`),
`std::fs::write` payload `1`, and `std::fs::File::create(...)` (including `?`,
zero-argument `.unwrap()`, single-argument `.expect(...)` chains such as
`File::create("x")?.write_all(...)` or
`File::create("x").unwrap().write_all(...)`, and single-assignment local handles;
`.unwrap(1)`, `.expect()` and `.expect(a, b)` are not transparent)
`write_all`/`write` payload `0`; local `mod std` shadowing applies per enclosing
module while `::std::io::stdout()` always refers to the external standard
library, and calling `std::io::Write::write_all` without a proven receiver or
writing to memory buffers such as `&mut Vec::new()` is not accepted. Type
checking does not descend into macro bodies (token trees such as `vec![...]` or
`format!("{}", serde_json::to_string(&x)?)`), so broad markers and encoder calls
written inside macro invocations are not inspected. No Rust `instance_outputs`
are recognized; use explicit `outputs` entries, which also match macro
invocations by path with zero-based top-level comma-separated arguments (commas
inside nested or commented turbofish generics such as
`tag::<Vec<Vec<u8>>, u32>()` or `tag::/*c*/<A, B>()` do not split
arguments), skipping a leading string literal when it is a format string (always
for built-in print macros, and for other configured macros only when that
leading string contains `{`, so `vendor::publish!("{}", payload)` places
`payload` at `0`, `vendor::publish!("tag", payload)` places `"tag"` at `0` and
`payload` at `1`, `vendor::publish!(tag::<Vec<Vec<u8>>, u32>(), payload)` and
`vendor::publish!(tag::/*c*/<A, B>(), payload)` place `payload` at `1`, and
`vendor::publish!(payload)` places `payload` at `0`; the
configured slot must receive the encoded value itself rather than a derived
value such as `payload.len()`, `&payload[..1]` or `payload[0]`). Known limits:
method names alone never prove a terminal output (local trait methods such as
`write_all` cannot be distinguished without receiver proof);
`OpenOptions::new()...open(...)` and async runtime file APIs such as
`tokio::fs::write(...).await` are not recognized built-in outputs; nested
`#[cfg_attr(..., cfg_attr(...))]` attributes are not expanded recursively;
declarations and references match by source spelling, so raw identifiers such as
`r#p` do not match `p` (for example,
`let p = serde_json::to_string(&1); println!("{}", msg = r#p.unwrap());` reports
`type.broad`, while
`let p = serde_json::to_string(&1).unwrap(); drop(&r#p); println!("{}", p);`
misses the internal use, even though raw-identifier format labels `r#name = ...`
are normalized to `name`); a `struct`, `enum`, `trait`, `union` or `mod`
declared directly inside a block still shadows an outer encoded binding for
format captures (so `{ struct p { _x: u8 } println!("{p}"); }` reports
`type.broad`); an inline format capture inside a closure is not attributed to an
outer encoded binding (so
`let p = serde_json::to_string(&1).unwrap(); let _ = || println!("{p}");`
reports `type.broad`); local `macro_rules!` redefinitions, macro path
imports (`use crate::custom as println;`) and local `mod std` shadowing of
`std::println!` are not modeled (format and print macros are matched solely by
final path segment); and value alias chains exceeding the 64-step path-spelling
budget (counting each syntax unwrap and each alias hop) yield no resolved path
spelling.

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
