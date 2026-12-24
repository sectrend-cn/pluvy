"""Go single short-declaration aliases of encoder parameters prove serialization consumers."""

import pytest
from test_go_consumed_fields import _unused

_PAYLOAD = "type Payload struct { Public string }\n"
_FAKE = "type Fake struct{}\nfunc (Fake) Encode(v any) error { return nil }\n"

_POSITIVE_BODIES = (
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload) error { alias := enc; return alias.Encode(p) }",
        id="short-declaration-alias",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _PAYLOAD + "func Send(enc *$E.Encoder, p Payload) error { "
        "alias := enc; return ((alias)).Encode(p) }",
        id="parenthesized-alias-receiver",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _PAYLOAD + "func Send(enc *$E.Encoder, p Payload) error { "
        "alias := ((enc)); return alias.Encode(p) }",
        id="parenthesized-source",
    ),
    pytest.param(
        'import wire "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc *wire.Encoder, p Payload) error { alias := enc; return alias.Encode(p) }",
        id="import-alias",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _PAYLOAD + "func Send(enc *$E.Encoder, p Payload) error { "
        "alias := /* stream */ enc; return alias.Encode(p) }",
        id="commented-source",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc * /* stream */ $E.Encoder, p Payload) error { "
        "alias := enc; return alias.Encode(p) }",
        id="commented-pointer-type",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        "type Server struct{}\n"
        + _PAYLOAD
        + "func (s *Server) Send(enc *$E.Encoder, p Payload) error { "
        "alias := enc; return alias.Encode(p) }",
        id="method-parameter",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func run(p Payload) error { send := func(enc *$E.Encoder) error { "
        "alias := enc; return alias.Encode(p) }; return send(nil) }",
        id="closure-parameter",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc, other *$E.Encoder, p Payload) error { "
        "_ = other; alias := enc; return alias.Encode(p) }",
        id="grouped-parameter-names",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _PAYLOAD + "func Send(enc *$E.Encoder, p Payload) error { "
        "alias := enc; { return alias.Encode(p) } }",
        id="nested-block-use",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, ready bool) error { "
        "if alias := enc; ready { return alias.Encode(p) }; return nil }",
        id="if-initializer-alias",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _PAYLOAD + "func Send(enc *$E.Encoder, p Payload) error { "
        "for alias := enc; ; { return alias.Encode(p) } }",
        id="for-initializer-alias",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, value any) error { "
        "switch alias := enc; value.(type) { case Fake: alias.Encode(p) }; return nil }",
        id="type-switch-initializer-alias",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(p Payload) error { alias := $E.NewEncoder(nil); return alias.Encode(p) }",
        id="constructor-alias-keeps-constructor-path",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _PAYLOAD + "func Send(p Payload) error { "
        "enc := $E.NewEncoder(nil); alias := enc; return alias.Encode(p) }",
        id="constructor-through-local-keeps-constructor-path",
    ),
    pytest.param(
        'import enc "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc *enc.Encoder, p Payload) error { a := enc; return a.Encode(p) }",
        id="shadowing-parameter-single-alias",
    ),
)

_NEGATIVE_BODIES = (
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload) { alias := enc; fakes := []Fake{{}}; "
        "for _, alias := range fakes { alias.Encode(p) }; _ = alias }",
        id="range-shadows-alias",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, ch chan Fake) { alias := enc; "
        "select { case alias := <-ch: alias.Encode(p) }; _ = alias }",
        id="select-shadows-alias",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, value any) { alias := enc; "
        "switch alias := value.(type) { case Fake: alias.Encode(p) }; _ = alias }",
        id="type-switch-guard-shadows-alias",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload) { alias := enc; "
        "{ alias := Fake{}; alias.Encode(p) }; _ = alias }",
        id="inner-short-declaration-shadows-alias",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload) { alias := enc; "
        "{ var alias = Fake{}; alias.Encode(p) }; _ = alias }",
        id="inner-var-shadows-alias",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload) { fakes := []Fake{{}}; "
        "for _, enc := range fakes { alias := enc; alias.Encode(p) } }",
        id="range-shadows-source",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, ch chan Fake) { "
        "select { case enc := <-ch: alias := enc; alias.Encode(p) } }",
        id="select-shadows-source",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, value any) { "
        "switch enc := value.(type) { case Fake: alias := enc; alias.Encode(p) } }",
        id="type-switch-guard-shadows-source",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _FAKE + _PAYLOAD + "func Send(enc *$E.Encoder, p Payload) { "
        "{ enc := Fake{}; alias := enc; alias.Encode(p) } }",
        id="inner-short-declaration-shadows-source",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _FAKE + _PAYLOAD + "func Send(enc *$E.Encoder, p Payload) { "
        "{ var enc = Fake{}; alias := enc; alias.Encode(p) } }",
        id="inner-var-shadows-source",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload) { alias := Fake{}; "
        "{ alias.Encode(p); alias := enc; _ = alias } }",
        id="outer-fake-binding-precedes-alias-declaration",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func run(p Payload, enc *$E.Encoder) (out *$E.Encoder) { "
        "out = enc; out.Encode(p); return nil }",
        id="named-result-from-parameter",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func run(p Payload, enc *$E.Encoder, ch chan *$E.Encoder) (out *$E.Encoder) { "
        "out = enc; select { case out = <-ch: }; out.Encode(p); return nil }",
        id="named-result-reassigned-in-select",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func run(p Payload, enc *$E.Encoder, encs []*$E.Encoder) (out *$E.Encoder) { "
        "out = enc; for _, out = range encs { out.Encode(p) }; return nil }",
        id="named-result-reassigned-in-range",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc, other *$E.Encoder, p Payload) error { "
        "alias := enc; alias = other; return alias.Encode(p) }",
        id="alias-reassigned",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, encs []*$E.Encoder) { "
        "alias := enc; for _, alias = range encs { alias.Encode(p) } }",
        id="alias-range-reassigned",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, ch chan *$E.Encoder) { "
        "alias := enc; select { case alias = <-ch: }; alias.Encode(p) }",
        id="alias-receive-reassigned",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _PAYLOAD + "func Send(enc *$E.Encoder, p Payload) error { "
        "var alias = enc; return alias.Encode(p) }",
        id="var-alias",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _PAYLOAD + "func Send(enc *$E.Encoder, p Payload) error { "
        "var alias *$E.Encoder; alias = enc; return alias.Encode(p) }",
        id="plain-assignment-alias",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _PAYLOAD + "func stream() *$E.Encoder { return nil }\n"
        "func Send(p Payload) error { alias := stream(); return alias.Encode(p) }",
        id="function-result-alias",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _PAYLOAD + "func Send(enc *$E.Encoder, p Payload) error { "
        "a := enc; b := a; return b.Encode(p) }",
        id="alias-chain",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc, other *$E.Encoder, p Payload) error { "
        "alias, twin := enc, other; _ = twin; return alias.Encode(p) }",
        id="multi-target-short-declaration",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        "type Item struct { Name string }\n"
        "type Payload struct { Public string; Items []Item }\n"
        "func Send(enc *$E.Encoder, p Payload) { "
        "alias := enc; for _, p := range p.Items { alias.Encode(p) } }",
        id="range-shadows-encode-argument",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _PAYLOAD + "func Send(enc *$E.Encoder, p Payload) error { "
        "enc = $E.NewEncoder(nil); alias := enc; return alias.Encode(p) }",
        id="source-parameter-reassigned",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, encs []*$E.Encoder) { "
        "for _, enc = range encs { alias := enc; alias.Encode(p) } }",
        id="source-parameter-range-reassigned",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc, other *$E.Encoder, p Payload, value any) error { "
        "switch alias, twin := enc, other; value.(type) { "
        "case Fake: alias.Encode(p); _ = twin }; return nil }",
        id="type-switch-initializer-multi-target",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _PAYLOAD + "func Send(p Payload, encs []*$E.Encoder) { "
        "for _, alias := range encs { alias.Encode(p) } }",
        id="range-declared-alias-rejected",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _PAYLOAD + "func Send(p Payload, ch chan *$E.Encoder) { "
        "select { case alias := <-ch: alias.Encode(p) } }",
        id="receive-declared-alias-rejected",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _PAYLOAD + "func Send(p Payload, value any) { "
        "switch alias := value.(type) { case *$E.Encoder: alias.Encode(p) } }",
        id="type-switch-guard-alias-rejected",
    ),
    pytest.param(
        'import enc "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(p Payload) error { enc := 1; f := func(e *enc.Encoder, q Payload) error "
        "{ a := e; return a.Encode(q) }; _ = enc; return f(nil, p) }",
        id="nested-closure-outer-local-shadows-package",
    ),
)


@pytest.mark.parametrize("encoding", ["json", "xml"])
@pytest.mark.parametrize("body", _POSITIVE_BODIES)
def test_encoder_aliases_consume_serialized_fields(encoding: str, body: str) -> None:
    assert _unused(("main.go", "package main\n" + body.replace("$E", encoding))) == set()


@pytest.mark.parametrize("encoding", ["json", "xml"])
@pytest.mark.parametrize("body", _NEGATIVE_BODIES)
def test_unproven_encoder_aliases_keep_unused_fields(encoding: str, body: str) -> None:
    assert _unused(("main.go", "package main\n" + body.replace("$E", encoding))) == {
        "Unused field 'Public'"
    }
