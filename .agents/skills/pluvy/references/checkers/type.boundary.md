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
library (for example `Client::fetch::<Json>()`) still requires typed ingress
conversion and reports both `type.boundary` and `type.broad` if left
unconverted. For a callback parameter, a plain `use serde_json::Value;`
annotation (`|value: Value|`, bare `Value`—not `&Value`, which reports
`type.broad` only) reports both `type.boundary` and `type.broad` if
left unconverted, whereas qualified paths (`serde_json::Value`,
`::serde_json::Value`, `sj::Value`) and `use … as` renames (`Json`) carry no
parameter type evidence under Rust's unconfirmed-annotation guard and therefore
do not report `type.boundary` (although `type.broad` still reports every
spelling). When a local
`mod serde_json` shadows the external crate in the enclosing module, the local
`serde_json::Value` (and its local alias `sj::Value`) is a concrete local type
rather than a dictionary carrier, so using it in
`Client::fetch::<serde_json::Value>()` does not report
`type.boundary` (nor `type.broad`), whereas an external `sj::Value` (or
`::serde_json::Value`) still reports both. In `third_party_modules`,
configuring a crate root (`"vendor_api"`) binds per qualifying use site and
classifies direct crate-qualified paths anywhere in the file
(`vendor_api::Client::fetch()` or `::vendor_api::Client::fetch()`, across any
scope), crate-root aliases (`use vendor_api as v; v::Client::fetch()`) and
sub-item imports from that external crate (including single items
`use vendor_api::Client;`, grouped imports `use vendor_api::{Client};`, aliases
`use vendor_api::Client as Api;`, deep paths `use vendor_api::a::b::Client;`,
and `use ::vendor_api::Client;` even when a same-named local `mod` exists);
multiple crate-root entries do not interfere with one another regardless of
configuration order. Relative imports from a local `mod`, keyword roots
(sub-item imports such as `use crate::m::Client;` or `use super::m::Client;`,
and the whole-root alias `use crate as api;`, when `crate`, `self` or `super`
is configured), sibling
crates (`use vendor_api_ext::Client;`) and wildcard imports (`use vendor_api::*;`)
are not classified; Python, Go, Java, JavaScript, TypeScript and TSX retain
exact import matching (configuring a package root such as `vendor` does not
classify `vendor.sub`). Configuring a full item path
(`"vendor_api::Client"`) classifies only names imported through an explicit
`use` declaration (including aliases and grouped `use` lists); direct crate
paths and sibling items (`vendor_api::Other::fetch()`) are not classified.
Listing an encoder crate itself (such as `"serde_json"`) in
`third_party_modules` causes a consumed unemitted `serde_json::to_string(...)`
result (for example returned directly, bound and read later, or passed through
`.unwrap()`—even when that unwrapped result is then discarded as
`let _ = serde_json::to_string(&1).unwrap();`) to report both `type.boundary`
and `type.broad` regardless of entry order; by exception, directly discarding
the raw call result without consuming it (`let _ = serde_json::to_string(&1);`,
statement-position `serde_json::to_string(&1);`, or binding an unread local such
as `let _s = serde_json::to_string(&1);`, including behind `?`) reports only
`type.broad` (unknown external calls do not emit `unused.return`; see
[`unused.return`](unused.return.md)). Local
`mod` shadowing is checked in the module directly enclosing the `use`
declaration or path (so a nested `mod inner { mod vendor_api { ... } }` shadows
only inside `inner` and does not affect root-level paths), whereas a leading
`::` path (`::vendor_api::Client::fetch()`) always targets the external crate
and is never shadowed by a local `mod`. Known limit: a configured crate-root
binding for a leading `::` path lives in that statement's sequential scope
region, and visibility is tracked at statement-region granularity. Within one
block under a same-named local `mod vendor_api`, a relative path in the same
expression as a leading `::` path (such as
`(vendor_api::Client::fetch(), ::vendor_api::Client::fetch())` or
`sink(vendor_api::Client::fetch(), ::vendor_api::Client::fetch())`), in a later
statement, or in an earlier ordinary expression statement in the same region
(such as
`drop(vendor_api::Client::fetch()); drop(::vendor_api::Client::fetch());`) is
conservatively classified as the external crate (reporting two `type.boundary`
findings); only a relative path evaluated in an earlier sequential region (such
as the initializer of a preceding `let` statement,
`let rel = vendor_api::Client::fetch(); drop(rel); drop(::vendor_api::Client::fetch());`,
which reports one finding for the `::vendor_api` call when shadowed by a local
`mod vendor_api`, whereas without a local `mod` both calls target the external
crate and report two findings), cross-function usage and single-form usage remain
exact.
Typed ingress is recognized along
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
from the top-level `third_party_modules` list of exact import specifiers
(adapters may extend a configured crate root to sub-items imported from that
external crate in Rust, while keyword roots stay internal); import aliases
retain that identity. An empty list is
the default. This setting grants a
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
