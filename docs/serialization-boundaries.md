# Boundaries, usage and serialization

This page covers `third_party_modules` boundary rules, cross-file usage and
discarded-return resolution, and `type.broad` JSON serialization and output
boundaries. For general policy structure and per-checker switches, see
[Checker configuration](checker-configuration.md).

## Third-party boundaries and usage

Declare third-party import specifiers explicitly at policy level:

```json
{
  "third_party_modules": ["vendor.client", "@vendor/sdk", "example.com/vendor/sdk"],
  "checkers": {}
}
```

The default is an empty list. Entries match the actual import module exactly
(adapters may extend a configured crate root to sub-items imported from that
external crate in Rust, while keyword roots stay internal); import aliases
retain that identity. Do not list
application modules to bypass
typing. This setting grants a directional boundary exception, not a file or
checker exemption. Internal dictionaries and other broad carriers remain checked.
Disabling `type.boundary` disables its diagnostics but does not alter third-party
classification used by the other type and field checks. During `--all`, each
declaration that matches no selected source import emits one non-blocking
`type.boundary` warning anchored at the policy file; the empty list and changed
modes stay silent, and the warning follows the `type.boundary` enable flag (see
[`type.boundary`](../.agents/skills/pluvy/references/checkers/type.boundary.md)).

A dictionary, or a directly forwarded dictionary parameter, can erase value
types when every read supplies an argument to a configured library. Python
`**kwargs`, Go maps and TypeScript `Record` annotations are recognized. Type
assertions and suppression directives remain errors. JavaScript receives the
same usage and boundary analysis; it still needs a separate type-aware checker.

For a callback registered as a library argument, its return dictionary is library
input. Its incoming dictionary parameters must be converted at callback ingress.
The check recognizes declared constructors, concrete-return conversion functions
and Python scalar conversions, including extraction of dictionary entries.
A callback also called by application code does not gain a broad return contract.
Library results cannot be returned or passed through application code raw. Values
already constructed with a concrete generic library contract, and explicit `new`
expressions, retain that contract. Type-only schema metadata and fields materialized
by a configured external metaclass are not raw application result carriers.
Mechanical recognition of a conversion does not prove its validator is honest.

In Python, decorator factories supply declaration behavior rather than application
payloads, while ordinary third-party payload results still require ingress
conversion. This does not add a general payload exemption for decorators'
arguments.

Objects passed to configured libraries, including callback return objects, have
all their declared fields treated as consumed. Configured external base classes
also consume their class objects through metaclass construction. This repository
lists `pydantic` for its externally materialized model fields. Field reads resolve
through concrete receivers, annotations, constructors, imports and known bases;
a write, initialization or deletion alone is not a read.

Usage analysis runs automatically for Python, Go, Java, JavaScript/JSX, TypeScript/TSX
and Rust. It resolves lexical scopes, closures, literal imports and Go files in the same
package. Public Python module APIs, exported Go/JS/TS functions, non-private,
annotated or overloaded Java methods, `pub`/`pub(crate)`, attributed, trait-impl and
root `fn main` Rust items, recognized runtime entry points and declaration-only
signatures retain their external-use contracts.
Methods linked by resolved inheritance share parameter-use evidence. A read in
any implementation makes the corresponding parameter used throughout its
override family, including base and sibling implementations. Positional arguments
match by position, keyword-only arguments by name, and variadic slots separately.
Extra arguments and parameters unread throughout the family remain findings;
unrelated same-named methods and constructors do not gain this exemption. This
also applies to imported bases and JS/TS `extends` clauses. Structural interface
relationships without resolved inheritance still require review. Python
`self`/`cls`, JS `this`, Go and Rust receivers, blank `_` bindings and Rust names
prefixed with `_` are not unused-parameter candidates.
TypeScript constructor parameters marked `public`, `protected`, `private` or
`readonly` can declare instance properties, and `unused.parameter` accepts
resolved reads of those properties as usage of the exact constructor parameter
declaration. Initialization and writes alone remain insufficient, and ordinary
parameters or unrelated declarations with the same name remain reportable.

`--all` links selected snapshots for languages whose enabled rules require
semantic evidence. When a registered analyzer enables a usage-evidence consumer
for a selected source language, changed audits read unchanged reference files
from the same view: working files for `--base`, index blobs for `--staged`
(streamed through the same batched `GitBlobReader` / `git cat-file --batch`
mechanism as staged changed sources). Batched zero-context changed-line diffs
filter with `--diff-filter=ACMT`, so deleted files never mix into the current
changed view.
Only the originally selected files receive findings; JSON `files` retains that
scope and `usage_files` discloses the reference scope determined by the
registry's usage requirements (`0` when no selected source language enables a
usage consumer). These reads do not modify
source or the index. In-process callers can use `AnalyzerRegistry.analyze_sources`
with the built-in registry to obtain the same cross-file resolution; `engine.check`
checks one snapshot. Custom registries can register a `SemanticParser` explicitly.

Every finding includes `severity`, defaulting to `error`. `unused.return` is
always a `warning`, `test.vacuous` is a `warning` when a test's only assertions
are snapshot matchers, and `test.deletion` reports a changed snapshot path as a
`warning`; text labels them and JSON retains them in `findings`. Full audits
(`--all`) also emit liveness `warning`s anchored at the policy file for patterns
that select no source file (`policy.include` and the `architecture.owner`,
`architecture.import`, `architecture.structure` and `architecture.object_model`
path checks), and for each `third_party_modules` declaration that matches no
selected source import (one `type.boundary` warning per declaration; see
[`type.boundary`](../.agents/skills/pluvy/references/checkers/type.boundary.md)). A known
non-void local or resolved imported function result discarded as a standalone
call, Python/Go `_` assignment, Rust `let _ = call;`, or JS `void` expression
produces a warning.
Unknown external return types are not guessed. Warnings alone leave exit status 0.

Result classification uses the call expression as well as the declaration.
TypeScript/TSX direct generic results such as `run<R>(work: () => R): R`
substitute explicit type arguments or infer the result from resolved callbacks.
Python supports the corresponding imported `Callable[..., R]` contract with a
PEP 695 parameter, an imported `typing.TypeVar` declaration, or an active
`type_parameter_factory` external semantic declaration (such as
`typing_extensions.TypeVar` from the built-in `typing-extensions` profile). Inline
comments inside the call's argument list or inside `Callable[[...], R]`
annotations are ignored when matching the callback parameter and return type. JavaScript supports
direct forwarding of an unchanged callback parameter. A callback's declared
contract takes precedence over its body; an unannotated callback with no value
returns supplies no-result evidence. Expression bodies can call resolved local
or imported functions. Each invocation is classified independently.

Promises, coroutines, generators and containers remain value results, even when
their payload is `void` or `None`. Java `Void` and Go empty structs also remain
values; these languages cannot substitute a no-result type for a generic value
parameter. Their existing declaration and overload fallback remains unchanged.

Inference distinguishes no-result, value-result and unresolved evidence.
Unresolved cases retain the declaration-based warning behavior. It does not
implement compiler overload selection, arbitrary type aliases, class-level
generic substitution, generic callback contextual typing or general dataflow.
Overloaded TypeScript callbacks, reassigned callbacks, destructured/rest
parameters, unsupported wrappers and unresolved external callbacks do not prove
`void`. Python keyword argument binding (including calls with inline comments before a
keyword argument such as `transact(# comment\n work=lambda: None)`) and generic
relationships outside direct callback results retain the unresolved fallback
(and do not record `type_parameter_factory` liveness). Nested generic calls inside a resolved
callback expression are supported; forwarding through generic parameter
environments is not. There is no compiler runtime dependency.

Cross-file inference reads declarations and callbacks from the same selected
snapshot view as usage resolution. No result is cached on a declaration or across
analysis sessions; staged checks use index content even when worktree signatures
or callback bodies differ. Exact-line suppression is applied after inference,
so a suppression targeting a now-proven void call becomes stale.

These are bounded semantic checks, not compiler or whole-program proofs. Dynamic
imports, arbitrary aliases, reflection, dynamic attributes, complex generic flow,
framework registration and external consumers may require review. An unresolved
member read or protocol dispatch defers same-named member candidates instead of
asserting they are unused. Exported APIs are not automatically declared dead.
Import resolution uses the available policy-selected snapshots; package/build
alias resolution is not a replacement for language tooling. Review remaining
candidates before changing code. The gate never removes or rewrites unused code.

Java evidence is syntax-backed rather than javac type checking. Overload selection,
generic substitution, reflection, annotation processing, generated accessors,
wildcard/static-member project linking, fully qualified expression resolution and
external classpaths are not resolved at compiler level. Nested or anonymous class
ownership, generated members and unresolved external references retain the shared
engine's inference limits.

Rust evidence is syntax-backed rather than rustc or cargo resolution. Trait
dispatch through generic bounds, `Deref` chains beyond `Box`/`Rc`/`Arc`/`Cow`
annotations, cross-file `use crate::...` or `super::...` module linking,
macro-generated code and encoder calls written inside macro invocations are not
resolved; `macro_rules!` definition bodies are skipped completely by read
collection (so fields or methods referenced only inside a macro definition can
still be reported), whereas `.name`/`::name` tokens inside macro invocation
arguments count as unresolved reads within Rust files only. Trait `impl` blocks
do not share parameter-read evidence across implementations, and `#[derive]`
items (including single-level `#[cfg_attr(..., derive(...))]`), `PhantomData`
fields and non-wildcard struct patterns count as field reads. In
`third_party_modules`, configuring an external crate root (such as `vendor_api`)
classifies direct crate-qualified paths anywhere in the file
(`vendor_api::Client::fetch()`, `::vendor_api::Client::fetch()`), crate-root
aliases and explicit sub-item imports from that crate (single, grouped, nested
or aliased; multiple crate roots do not interfere). Relative local `mod`
imports, keyword roots (`crate`, `self`, `super`, including whole-root aliases
such as `use crate as api;`), sibling crates (`vendor_api_ext`) and wildcard
imports (`use vendor_api::*;`) are not classified; Python, Go, Java and the
JavaScript family retain exact import matching. Configuring a full item path
(`vendor_api::Client`) classifies only explicitly `use`-imported names, not
direct paths. Local `mod` shadowing applies per directly enclosing module while
leading `::` paths always target external crates (known limit: a leading `::`
crate-root binding shares statement-region visibility, so inside one block under
a local `mod vendor_api`, a relative `vendor_api::...` path in the same
sequential statement region as `::vendor_api::...` is conservatively classified
as external, whereas an earlier sequential region such as a preceding `let`
initializer or another function stays exact). Listing an encoder crate itself
(such as `serde_json`) in `third_party_modules` reports both `type.boundary` and
`type.broad` on a consumed unemitted encoding result (returned, read later, or
passed through `.unwrap()` even if discarded), whereas directly discarding the
raw call result (`let _ = serde_json::to_string(&1);`, statement-position call
or unread local, including behind `?`) reports only `type.broad`.

## Serialization and output boundaries

`type.broad` reports serializer calls that erase concrete internal application
objects into JSON text or bytes unless every observed use reaches a proven
output destination or a permitted outbound library call. Alias resolution and
output forwarding share the same semantic engine across all six supported
languages. Disabling `type.boundary` does not disable serialization checks or
alter their boundary evidence; disabling `type.broad` disables its serialization
findings.

The `third_party_modules` policy above
applies directionally: serialized data may be passed directly to a configured
library (including keyword arguments, inline containers where the language
forwards containers—Rust struct, tuple and array literals do not count—and
returns from callbacks used exclusively by that library), or held in a
single-assignment local whose resolved reads all reach permitted library inputs
or proven outputs.
Internal consumers, retained fields, ordinary helper returns, intermediate
transformations, dictionary keys, reassigned carriers and encoder-to-decoder
round trips remain findings—even when the serializer module itself is listed in
`third_party_modules`.

When a receiving library's module is listed in `third_party_modules`, passing a
member-level encoder result directly to one of that library's class methods—such
as `VendorModel.model_validate_json(item.model_dump_json())`—receives the same
directional library-input exemption as `json.dumps`. Declaring that target
method in `decoders` for its resolved identity rejects the round trip.

## Built-in serializers and outputs by language

### Python

- **Recognized encoders and decoders**: standard-library `json.dumps` and
  `json.loads` remain built into the Python adapter via module imports, renamed
  imports, `from json import dumps`, and stable single-assignment callable or
  module aliases (`encode = json.dumps`, `codec = json`). Third-party Pydantic
  entry points (`dump_json` and `model_dump_json`) are supplied by the built-in
  `pydantic` external semantic profile as `member_encoder` declarations (and
  `pydantic.JsonValue`, `JsonValue`, `BaseModel` as `erased_type` declarations;
  `typing_extensions.Any`, `TypeVar` and `cast` come from the built-in
  `typing-extensions` profile); each built-in profile can be disabled as a whole
  via `external_semantics.disable_builtin_profiles` or extended through
  `.pluvy/external_semantics/<id>.json`. `member_encoder` (`member_name`) and
  `erased_type` (`evidence: "terminal_name"`, used for Python `JsonValue` and
  `BaseModel` annotations) are **weak-evidence modes**: they match only the
  explicit terminal member or annotation name without claiming receiver-type
  proof or import-resolved symbol identity. Name-level identities follow stable
  aliases and parentheses, whereas member-level recognition (external
  `member_encoder` declarations and configured `*.member` entries) matches only
  the explicit member name at the call site—`dump = ADAPTER.dump_json; dump(item)`
  and `(item.model_dump_json)()` are not recognized. Strings containing source
  examples and unrelated methods named `dumps` are ignored.
- **Recognized outputs**: unshadowed `print` / `builtins.print`, imported
  `sys.stdout.write` and `sys.stderr.write`, `write_text` on a recognized
  `pathlib.Path` construction or stable local alias, and `write` or
  `print(..., file=...)` targeting an enclosing writable text `open` /
  `builtins.open` / `io.open` context or standard stream. `StringIO`, shadowed
  names and arbitrary `write` or `send` methods do not establish egress.

```python
import json
import vendor

vendor.send(body=json.dumps({"count": 1}))  # permitted when vendor is in third_party_modules
print(json.dumps({"count": 1}))             # permitted terminal output
```

### JavaScript, TypeScript and TSX

- **Recognized encoders and decoders**: native `JSON.stringify` and `JSON.parse`,
  including stable callable and module aliases (`const encode = JSON.stringify`,
  `const codec = JSON`).
- **Recognized outputs**: unshadowed `console.log`/`info`/`warn`/`error`/`debug`,
  standard `process.stdout.write` and `process.stderr.write`, and imported
  `fs` / `node:fs` (including `fs/promises` and `node:fs/promises`) file write
  and append payload arguments (serialized filenames do not count). Computed
  members, destructured aliases and shadowed globals do not establish egress.

```javascript
const encode = JSON.stringify;
console.log(encode({ count: 1 }));
const body = encode({ count: 1 });
consume(body); // reported by type.broad
```

### Go

- **Recognized encoders and decoders**: imported `encoding/json.Marshal` and
  `encoding/json.MarshalIndent` (encoders) and `encoding/json.Unmarshal`
  (decoder), preserving import and stable callable aliases. In
  `data, err := json.Marshal(value)`, only `data` is tracked as the serialized
  carrier; checking `err` stays independent. The same `(payload, error)`
  tracking applies to Go external semantic `encoder_api` declarations that set
  `"result_shape": "payload_error"` (see
  [Configuring encoding APIs](#configuring-encoding-apis)). Predeclared or
  reassigned carriers, single-variable or non-pair bindings, aggregate tuple
  forwarding, byte/string conversions and streaming encoders remain outside
  this proof.
- **Recognized outputs**: imported `fmt.Print` / `fmt.Println`,
  `os.Stdout.Write` / `os.Stderr.Write` (argument `0`), and `os.WriteFile`
  (payload argument `1`). Arbitrary `io.Writer` methods and memory buffers do
  not establish egress by name alone.

### Java

- **Recognized encoders and decoders**: one-argument `Gson.toJson` and
  `Gson.fromJson` (supplied by the built-in `gson` external semantic profile)
  and Jackson `ObjectMapper.writeValueAsString` / `writeValueAsBytes` /
  `readValue` / `readTree` (supplied by the built-in `jackson` external semantic
  profile) on imported, explicitly typed locals, parameters, fields or direct
  constructors. Either profile can be disabled as a whole via
  `external_semantics.disable_builtin_profiles` or extended via
  `.pluvy/external_semantics/<id>.json`, while standard-library outputs remain
  in the Java adapter. Multi-argument streaming overloads, `var` inference and
  unqualified `toJson` methods without receiver proof are not classified
  automatically. A configured `*.toJson` encoder entry enables receiver-agnostic
  recognition for explicit-receiver calls (including streaming overloads such as
  `gson.toJson(item, writer)` that the `gson` profile's `argument_count: 1`
  excludes), while implicit-receiver calls remain unproved.
- **Recognized outputs**: unshadowed `System.out` and `System.err` `print` /
  `println` (argument `0`).

### Rust

- **Recognized encoders and decoders**: `serde_json::to_string`, `to_string_pretty`,
  `to_vec` and `to_value` (encoders), `from_str`, `from_slice`, `from_value` and
  `from_reader` (decoders), and the erased type `serde_json::Value` (with alias
  `serde_json::value::Value`) are supplied by the built-in `serde-json` external
  semantic profile (disableable as a whole via
  `external_semantics.disable_builtin_profiles` or extensible via
  `.pluvy/external_semantics/<id>.json`, while standard-library `std::*` outputs
  and `dyn Any` remain in the Rust adapter), spelled via explicit `use` bindings,
  aliases, leading `::` or crate-qualified paths (even alongside
  `use serde_json::value::*;`). A local `mod serde_json` shadows the external
  crate only in the directly enclosing module, whereas leading
  `::serde_json::...` always targets the external crate across expanded `use`
  items.
  Each returns a `Result`, so the carrier is tracked through `?`,
  zero-argument `.unwrap()` or single-argument `.expect(...)` (other arities
  such as `.unwrap(1)`, `.expect()` or `.expect(a, b)` are not transparent,
  including inside macro arguments). `.map_err(...)`, `to_writer` and
  `impl Serialize::serialize` are not transparent or classified.
- **Recognized outputs**: `println!`, `print!`, `eprintln!` and `eprint!`
  arguments (including inline format captures `{name}`/`{name:?}`/`{name:spec}`
  and explicit positional or named arguments when the first argument is a
  literal format string—non-literal first arguments such as `concat!(...)` do
  not parse captures; captures resolve in the value namespace to the visible
  binding at the capture site, require single assignment with all reads reaching
  permitted outputs, let explicit named arguments in standard format macros
  override same-named inline placeholders with raw labels `r#name` compared as
  `name`, accept named arguments referenced by `{}`/`{N}` with `{}` and `.*`
  precision advancing the implicit position counter, and do not treat named
  width/precision parameters `{v:width$}`/`{v:.decimals$}` or `}`-fill modifiers
  as serialization captures); `std::io::stdout()`/`stderr()` (optionally
  `.lock()`, borrowed/parenthesized or held in a single-assignment local)
  `write_all`/`write` payload `0`; `std::io::Write::write_all`/`write` when
  argument `0` is a proven `stdout()`/`stderr()` receiver (optionally
  `.lock()`); `std::fs::write` payload `1`; and `std::fs::File::create(...)`
  (after unwrapping `Result` via `?`, zero-argument `.unwrap()` or
  single-argument `.expect(...)`, including single-assignment local handles)
  `write_all`/`write` payload `0`. Local `mod std` shadowing applies per
  enclosing module while `::std::io::stdout()` always targets the external
  standard library. Memory buffers (`&mut Vec::new()`), arbitrary `Write` calls
  without receiver proof, `OpenOptions::new()...open(...)`, `tokio::fs::*`,
  `write!`, `dbg!` and `format!` do not establish egress.
- **Direct-flow limits**: an encoded value is exempt only when the value itself
  reaches a recognized output or permitted third-party input directly (or
  through a single-assignment `let`, `?`, `.await`, zero-argument `.unwrap()`,
  single-argument `.expect(...)`, borrows `&`/`&mut`, parentheses or `as`
  conversions). Struct, tuple and array literals (including `(p,)` and `[p]`
  inside macro arguments) do not prove container forwarding, and derived values
  (`text.len()`, `text.as_bytes()`, `.map_err(...)`, range expressions `text..`,
  slices and indexing `&text[..1]`/`text[0]`) do not exempt the carrier—use
  `serde_json::to_vec` with `stdout().write_all(&bytes)` rather than `to_string`
  with `write_all(text.as_bytes())`.
- **Known limits**: declarations and references match by source spelling, so raw
  identifiers (`r#p`) do not match `p` (except format labels `r#name = ...`); a
  block-local `struct`/`enum`/`trait`/`union`/`mod` still shadows an outer
  encoded binding for format captures; inline format captures inside a closure
  are not attributed to an outer encoded binding; format/print macros are
  matched solely by final path segment without modeling local `macro_rules!`
  shadowing, macro path imports or local `mod std` shadowing of `std::println!`;
  and value alias chains exceeding the 64-step path-spelling budget yield no
  resolved path spelling.

```rust
use std::fs::File;
use std::io::{self, Write};

fn emit(event: &Event) -> io::Result<()> {
    let printed = serde_json::to_string(event)?;
    println!("{printed}");                                      // permitted terminal output

    let streamed = serde_json::to_vec(event)?;
    io::stdout().write_all(&streamed)?;                         // permitted standard-stream output

    let saved = serde_json::to_vec(event)?;
    File::create("event.json")?.write_all(&saved)?;             // permitted file output

    let wrapped = serde_json::to_string(event)?;
    let _envelope = Envelope { body: wrapped };                 // reported by type.broad

    let text = serde_json::to_string(event)?;
    io::stdout().write_all(text.as_bytes())?;                   // reported by type.broad
    Ok(())
}
```

Across all languages, conditional result branches (`cond ? encode(x) : text`)
retain all-consumer flow, while using an encoded value as a condition or passing
it across functions without configured contracts remains a finding.

## Configuring encoding APIs

Extend `type.broad` in `.pluvy/pluvy.json` to recognize project-specific or
third-party serializers and approved output APIs. These lists add to built-in
standard-library recognition and active external semantic profiles; empty or
omitted lists keep active built-in checks enabled, and disabling a built-in
external semantic profile does not remove entries explicitly configured here.
Enabling any external semantic profile also never implicitly expands
`third_party_modules`.

```json
{
  "checkers": {
    "type.broad": {
      "encoding": {
        "encoders": ["orjson.dumps", "@vendor/codec.encode", "*.to_wire"],
        "decoders": ["orjson.loads", "@vendor/codec.decode"],
        "outputs": [
          {"call": "transport.publish", "arguments": [1], "keywords": ["body"]}
        ]
      }
    }
  }
}
```

The [example policy](../examples/.pluvy/pluvy.json) contains a compact version
of this configuration. Choose API names from the target project:

- `encoders`: exact qualified functions returning serialized data, or the
  restricted receiver-agnostic member form `*.member` (a `*.` prefix followed by
  one ASCII identifier; a bare method name remains an exact qualified identity).
  Legacy `checkers["type.broad"].encoding.encoders` entries always use the
  default `"single"` result shape. Their results must still flow exclusively to
  permitted outputs; registration is not an exemption.
- `decoders`: exact qualified reconstruction functions. Passing an encoding into
  these (directly, via aliases or through forwarded locals) reports `type.broad`.
- `outputs`: exact `call` identities with payload selectors. `arguments` lists
  zero-based positional indexes; `keywords` lists Python keyword names. At least
  one selector is required; an empty list never matches all arguments.

For Go third-party serializers that return `(payload, error)` like
`encoding/json.Marshal`, declare an `encoder_api` in a project external semantic
profile (`.pluvy/external_semantics/<id>.json`) with
`"result_shape": "payload_error"` (default is `"single"`, and `"payload_error"`
is supported only for Go; specifying it for any other language fails closed with
exit code 2):

```json
{
  "schema_version": 1,
  "id": "go-wire",
  "languages": ["go"],
  "declarations": [
    {
      "kind": "encoder_api",
      "call": "example.com/wire.Marshal",
      "result_shape": "payload_error"
    }
  ]
}
```

With `"result_shape": "payload_error"`, `data, err := wire.Marshal(v)` tracks
only the `data` payload binding toward proven outputs or permitted third-party
inputs while leaving `err` checks independent. Invalid binding shapes—such as
calling `wire.Marshal(v)` directly as an expression argument without a two-value
binding, binding to a single variable, or discarding the payload into `_`—do not
establish output proof and still report `type.broad`. Legacy
`checkers["type.broad"].encoding.encoders` entries remain `"single"` and do not
interpret `(payload, error)` bindings.

With the configuration above, `publish("topic", encoded)` and
`publish(body=encoded)` pass, whereas `publish(encoded, "payload")` reports
`encoded`. Positional offsets after `*args` or `...args` cannot prove a
configured slot, though explicit Python keyword arguments after `*args` still
can; `**kwargs` is not expanded into named slots.

Exact API names match resolved import identities rather than local aliases:
Python `from orjson import dumps as pack` matches `orjson.dumps`, and
`import { encode as pack } from "@vendor/codec"` matches `@vendor/codec.encode`.
A `*.member` entry matches explicit-receiver member calls by member name (bare
calls, Java implicit-receiver calls, aliases and parenthesized callees do not
match). Names are exact and case-sensitive; blank strings, whitespace, general
wildcards (such as `orjson.*`), non-integer indexes and unknown fields fail
configuration validation even when `type.broad` is disabled.

This configuration applies uniformly across Python, Go, Java, Rust, JavaScript,
JSX, TypeScript and TSX. Exact qualified API names do not resolve arbitrary instance
methods, computed members or dynamic imports without import evidence; Rust macro outputs are matched by their path with zero-based top-level
comma-separated `arguments` (ignoring commas inside nested or commented
turbofish generics), skipping a leading string literal when it is a format
string (always for built-in print macros, and for other configured macros only
when that leading string contains `{`—so `vendor::publish!("{}", payload)` places
`payload` at `0` while `vendor::publish!("tag", payload)` places `payload` at
`1`), provided the configured slot receives the encoded value directly rather
than a derived expression such as `payload.len()`, `&payload[..1]` or
`payload[0]`. Decoder rejection always takes precedence over both `outputs`
declarations and `third_party_modules` input exemptions, and encoding settings
never exempt broad annotations (`Any`, `any`), casts or unconverted library
return values.

### Source-owned instance output callbacks

Approve a specific class-owned method or callback property (or a named struct
receiver in Go) without exempting every same-named method in the codebase:

```json
{
  "checkers": {
    "type.broad": {
      "encoding": {
        "instance_outputs": [
          {
            "path": "src/analysis/command.ts",
            "class_name": "Cli",
            "member": "out",
            "arguments": [0]
          }
        ]
      }
    }
  }
}
```

This permits `this.out(JSON.stringify(entry))` inside `Cli` in that exact file.
`instance_outputs` is an explicit policy trust boundary: the analyzer does not
trace dependency injection sites to verify every runtime implementation of
`out`, so review the injection contract before adding an entry and revisit it
when implementations change.

Selector rules shared by all languages:

- `path`: exact, case-sensitive, normalized repository-relative POSIX path (no
  leading `/`, backslashes, wildcards, `.` or `..`).
- `class_name` and `member`: exact ASCII identifiers (including `$` and `_`),
  each resolving to a single unambiguous declaration in the snapshot; unmatched
  or duplicate declarations remain inert so shared policies work during
  partial audits. Parser-recovered snapshots fail closed.
- `arguments`: non-empty list of zero-based non-negative integer payload
  positions.

Per-language receiver rules:

- **JavaScript, TypeScript and TSX**: recognizes direct `this.member(...)` calls
  inside instance methods, field initializers and nested arrow functions.
  Ordinary nested functions, explicit `this` parameters, object literals, static
  members, getters/setters, decorated or computed members, inherited-only
  members, receiver aliases and extracted callbacks are not approved.
- **Python**: recognizes `self.out(...)` (using the method's actual first
  positional parameter name, including closures capturing it) on fields declared
  on the class or initialized in `__init__`. Decorated methods (`@staticmethod`,
  `@classmethod`, `@property`), variadic or reassigned receivers, inherited-only
  members and keyword argument calls (`self.out(line=encoded)`) are not
  approved.
- **Go**: `class_name` names the struct receiver type and `member` names its
  direct method or function-valued field in that same file (for example,
  `c.out(data)` inside `func (c *Cli) run(...)`), supporting value/pointer
  receivers and closures capturing the unchanged receiver. Embedded fields and
  reassigned receivers remain checked.
- **Java**: recognizes direct `this.out(encoded)` on a single non-overloaded
  instance method, or `this.out.accept(encoded)` when `out` is a field typed as
  explicitly imported `java.util.function.Consumer` (where `arguments` indexes
  into `accept`). Lambdas preserve the enclosing `this`; static contexts,
  anonymous classes, overloads and implicit `out(...)` calls without `this.` are
  not approved.
- **Rust**: no instance outputs are recognized; method calls on `self` or any
  receiver never establish egress by member name alone. Use explicit `outputs`
  entries for approved APIs.
