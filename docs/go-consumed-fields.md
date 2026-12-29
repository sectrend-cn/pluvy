# Go implicit field consumption

Go structs are often read through reflection, serialization or structural
comparison rather than explicit `value.Field` expressions. To avoid false
`unused.field` findings while still flagging genuinely unread fields, the Go
semantic adapter contributes recognized implicit reads to shared
`contract_reads`, keeping shared usage analysis independent of concrete language
implementations. `GoConsumedFields` (`languages/go/consumed_fields.py`) owns recognized
consumers and visibility/tag/custom-marshaler rules; `GoProjectValues`
(`languages/go/project_values.py`), cached per `AnalysisSession` on
`GoSemanticSyntax.for_session()` by exact full-project root identity
(`GoProjectValues.root_identity(index)`), owns the shared project-level
ownership table (`snapshot_indexes`), per-file import tables indexed by
`(root_id, entry.node.id)` from `SemanticIndex.import_entries()` with
`import_entry()` performing an O(1) dictionary probe after lexical binding
lookup, package-directory symbol tables with unique directory-suffix candidate
lookup (`package_member`), and a lazily built call-site table bucketed by target
function node id (`call_sites`); and `GoValueOrigins`
(`languages/go/value_origins.py`) owns recursive value-origin and
structural-equality scope traversal (aliases, return results and generic
parameter argument lookup through `GoProjectValues.call_sites`) as well as
standard encoder parameter and single-hop short-declaration alias proof.

Recognized consumers are Go standard-library JSON/XML `Marshal`,
`MarshalIndent` and encoder `Encode`, `reflect.DeepEqual`, structural
equality/inequality (`==` / `!=`), and external `field_consumer` declarations
such as Kubernetes
`k8s.io/apimachinery/pkg/runtime.DefaultUnstructuredConverter.ToUnstructured`,
which is supplied by the built-in `k8s-apimachinery` external semantic profile
(`consumption: "json"`). That built-in profile can be opted out as a whole via
`external_semantics.disable_builtin_profiles: ["k8s-apimachinery"]`, and
projects can declare additional JSON field consumers in
`.pluvy/external_semantics/<id>.json` (see
[External semantic profiles](checker-configuration.md#external-semantic-profiles)).
`field_consumer` (`consumption: "json"`) is supported for Go only: custom
declarations targeting any other language fail capability validation with exit
code 2 before parsing. Full-audit (`--all`) liveness warnings for project-custom
`field_consumer` declarations follow the `unused.field` consumer rule (skipping
liveness warnings when `unused.field` is disabled).
Go standard-library consumption modes (`encoding/json`, `encoding/xml`,
`reflect.DeepEqual`) always take precedence over external `field_consumer`
declarations when choosing the consumption mode; `GoConsumedFields._mode()`
still queries `field_consumers` before returning from the standard-library
branches so a project-custom declaration sharing a standard-library call name
records liveness when genuinely called. Serialization skips private named fields
and exact `-` tags. Custom marshal methods prevent blanket storage-field
consumption. Equality does not traverse pointer targets; `DeepEqual` does.
Anonymous struct embedding permits traversal to exported nested fields.

For `.Encode` calls, `GoConsumedFields` unwraps parentheses on the receiver and
attempts proof in order: (1) `GoValueOrigins.encoder_parameter()` for a direct
standard encoder parameter, (2) `GoValueOrigins.encoder_alias()` for a
single-hop `:=` alias of an unwritten standard encoder parameter, and (3) the
existing `encoding/json.NewEncoder` / `encoding/xml.NewEncoder` constructor
origin fallback. JSON and XML encoders are handled symmetrically.

`encoder_parameter()` requires a parenthesized or bare `identifier` resolving to
an annotated `parameter` symbol with no declaring writes (`declares_unresolved`).
Its type annotation is unwrapped through `parenthesized_type` wrappers (ignoring
comments) and must be exactly one `pointer_type` layer wrapping a
`qualified_type` whose final segment is `Encoder` and whose package identifier
resolves via `GoProjectValues.import_entry()` to `encoding/json` or
`encoding/xml`. Because `GoSemanticSyntax.scope_exterior()` resolves function
`receiver`, `parameters` and `result` type annotations in the enclosing lexical
scope, signature package names are not shadowed by same-named parameters or
named results.

In Go type switches, the guard (`alias`) binds a distinct local variable in a
sequential scope, any `short_var_declaration` initializer RHS resolves outside
the guard scope via `scope_exterior`, and the asserted `value` expression
resolves before the guard binds via `hoisted`. `encoder_alias()` accepts a bare
`identifier` resolving to a `"variable"` symbol declared by a single-target,
single-value `:=` `short_var_declaration` where the alias is the sole LHS
target, has exactly one write (the declaration target itself), and its unwrapped
RHS is a bare `identifier` passing `encoder_parameter()` at the RHS position
while the source parameter has zero writes, with the call site still resolving
to that same alias. It conservatively rejects `var` declarations, plain `=`
assignments, multi-target declarations, alias chains, reassigned aliases or
reassigned source parameters, `range`/`receive`/type-switch guard bindings used
directly as aliases, and shadowed bindings.

Behavioral coverage is verified in
[tests/test_go_consumed_fields.py](../tests/test_go_consumed_fields.py),
[tests/test_go_consumption_regressions.py](../tests/test_go_consumption_regressions.py),
[tests/test_go_encoder_parameters.py](../tests/test_go_encoder_parameters.py),
[tests/test_go_encoder_aliases.py](../tests/test_go_encoder_aliases.py),
[tests/test_go_semantic_bindings.py](../tests/test_go_semantic_bindings.py) and
[tests/test_go_assignment_declarations.py](../tests/test_go_assignment_declarations.py).
The implementation is a parse-based evidence analysis, not the Go compiler or a
full implementation of `encoding/json` field selection.
`GoSerializationFields` selects fields by wire name and embedding depth, rejects
ambiguous peers, honors JSON tagged dominance, decodes interpreted Go tags and
recognizes uniquely promoted marshal methods.
Exact custom-method signatures, pointer method-set/addressability distinctions,
XML namespace/path/attribute conflict rules and generic stored-parameter
substitution remain unresolved. Package lookup uses
selected snapshot directory suffixes; module replacements and build constraints
are not compiler-resolved. Runtime interface flows and arbitrary returned generic
values are not fully inferred.
