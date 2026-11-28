# `type.boundary`

[Back to the checker index](../checkers.md)

Reports recognized third-party results and callback inputs that reach
application code without conversion into a declared typed object.

**Severity**: error.

**Languages**: every analyzer.

Library inputs may use an erased dictionary: a dictionary, or a directly forwarded
dictionary parameter, is permitted when every read supplies an argument to a
configured library. Python `**kwargs`, Go maps and TypeScript `Record` annotations
are recognized. A callback registered as a library argument may return that
dictionary contract, but its incoming dictionary parameters must be converted at
callback ingress. Objects passed to a configured library have all their declared
fields treated as consumed. Type assertions and suppression directives remain
errors, and mechanical recognition of a conversion does not prove the validator
is honest. These are bounded semantic checks, not compiler or whole-program
proofs. Dynamic imports, arbitrary aliases, reflection, dynamic attributes,
complex generic flow, framework registration and external consumers may require
review.

#### Java

Java does not currently provide the dictionary-carrier exceptions implemented for
Python and JavaScript/TypeScript. Java imports are configured by exact class or
static-member identity: `import vendor.Api` matches
`"third_party_modules": ["vendor.Api"]`, and a static import of `vendor.Api.fetch`
uses that full member name. Architecture patterns such as `vendor.*` match both.
Import wildcards are dependency evidence and are not expanded into semantic
bindings.

#### Rust

A `serde_json::Value` path (fully qualified or explicitly imported, including
aliases such as `use serde_json::Value as Json`, `use serde_json as sj; sj::Value`,
leading `::serde_json::Value` or commented `serde_json /*a*/ :: Value`) receives
the dictionary-carrier exception when every read supplies an argument to a
configured library, whereas a `Value` or `Json` returned from a configured
library (for example `Client::fetch::<Json>()`) or received as a callback
parameter still requires typed ingress conversion and reports both
`type.boundary` and `type.broad` if left unconverted. When a local
`mod serde_json` shadows the external crate in the enclosing module, the local
`serde_json::Value` (and its local alias `sj::Value`) is a concrete local type
rather than a dictionary carrier, so using it as a third-party callback
parameter or in `Client::fetch::<serde_json::Value>()` does not report
`type.boundary` (nor `type.broad`), whereas an external `sj::Value` (or
`::serde_json::Value`) still reports both. In `third_party_modules`,
configuring a crate root (`"vendor_api"`) binds per qualifying use site and
classifies direct crate-qualified paths anywhere in the file
(`vendor_api::Client::fetch()` or `::vendor_api::Client::fetch()`, across any
scope) as well as a crate-root alias (`use vendor_api as v; v::Client::fetch()`)
via exact module matching; multiple crate-root entries do not interfere with one
another regardless of configuration order, and names brought into scope via
sub-item imports (`use vendor_api::Client`) are not classified under a
crate-root entry because matching is exact. Configuring a full item path
(`"vendor_api::Client"`) classifies only names imported through an explicit
`use` declaration (including aliases and grouped `use` lists); direct crate
paths and sibling items (`vendor_api::Other::fetch()`) are not classified.
Listing an encoder crate itself (such as `"serde_json"`) in
`third_party_modules` causes an unemitted `serde_json::to_string(...)` result to
report both `type.boundary` and `type.broad` regardless of entry order. Local
`mod` shadowing is checked in the module directly enclosing the `use`
declaration or path (so a nested `mod inner { mod vendor_api { ... } }` shadows
only inside `inner` and does not affect root-level paths), whereas a leading
`::` path (`::vendor_api::Client::fetch()`) always targets the external crate
and is never shadowed by a local `mod`. Typed ingress is recognized along
single-assignment dataflow for turbofish `generic_function` calls
(`decode::<User>(&input)`, `input.parse::<User>()`, including parenthesized
receivers such as `(input).parse::<User>()` and `(input).to_string()`) and calls
whose local target returns a concrete non-`dyn Any`/`Value` type; built-in
converters include `to_string`, `to_owned`, `into`, `try_into`, `parse`,
`String::from`, `String::from_utf8`, `str::from_utf8` and the primitive `::from`
conversions. When a raw third-party result is bound by a `let` declaration
without conversion, `type.boundary` is reported at the `let` binding declaration
rather than at later uses of that local.

## Configuration

**Options**: None beyond `enabled` (boolean, default `true`). Classification comes
from the top-level `third_party_modules` list of exact import specifiers; import
aliases retain that identity. An empty list is the default. This setting grants a
directional boundary exception, not a file or checker exemption, and disabling
`type.boundary` does not change the third-party classification that other type
and field checks use.

Correct:

```json
{
  "version": 2,
  "third_party_modules": ["vendor.client", "@vendor/sdk", "example.com/vendor/sdk"],
  "checkers": {}
}
```

Incorrect — `third_party_modules` is global, not a checker option:

```json
{
  "version": 2,
  "checkers": {
    "type.boundary": {"third_party_modules": ["vendor.client"]}
  }
}
```
