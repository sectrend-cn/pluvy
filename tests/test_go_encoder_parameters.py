"""Go standard encoder parameters prove serialization consumers at their call positions."""

from collections.abc import Iterator
from typing import NoReturn

import pytest
from test_go_consumed_fields import _unused
from test_go_project_values import _go_indexes
from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.engine import registry
from pluvy.languages.go.project_values import GoProjectValues
from pluvy.languages.go.semantic_syntax import GoSemanticSyntax
from pluvy.parsing.treesitter import field, walk
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ImportedName
from pluvy.source import Language, Source

_PAYLOAD = "type Payload struct { Public string }\n"
_FAKE = "type Fake struct{}\nfunc (Fake) Encode(v any) error { return nil }\n"

_POSITIVE_BODIES = (
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload) error { return enc.Encode(p) }",
        id="direct-parameter",
    ),
    pytest.param(
        'import wire "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc *wire.Encoder, p Payload) error { return enc.Encode(p) }",
        id="import-alias",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload) error { return ((enc)).Encode(p) }",
        id="parenthesized-receiver",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc (*$E.Encoder), p Payload) error { return enc.Encode(p) }",
        id="parenthesized-pointer-type",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc *($E.Encoder), p Payload) error { return enc.Encode(p) }",
        id="parenthesized-target-type",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc ((*$E.Encoder)), p Payload) error { return enc.Encode(p) }",
        id="double-parenthesized-type",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        "type Server struct{}\n"
        + _PAYLOAD
        + "func (s *Server) Send(enc *$E.Encoder, p Payload) error { return enc.Encode(p) }",
        id="method-parameter",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func run(p Payload) error { send := func(enc *$E.Encoder) error "
        "{ return enc.Encode(p) }; return send(nil) }",
        id="closure-parameter",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc, other *$E.Encoder, p Payload) error { return enc.Encode(p) }",
        id="grouped-parameter-names",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc * /* stream */ $E.Encoder, p Payload) error { return enc.Encode(p) }",
        id="commented-pointer-type",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc ( /* stream */ *$E.Encoder), p Payload) error { return enc.Encode(p) }",
        id="commented-parenthesized-pointer-type",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc *( /* stream */ $E.Encoder), p Payload) error { return enc.Encode(p) }",
        id="commented-target-type",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, value any) { "
        "switch value.(type) { case Fake: _ = value }; enc.Encode(p) }",
        id="type-switch-without-guard",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, value any) { "
        "switch enc := value.(type) { case Fake: _ = enc }; enc.Encode(p) }",
        id="type-switch-guard-does-not-leak",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _PAYLOAD + "func Send(enc *$E.Encoder, p Payload) { "
        "enc = $E.NewEncoder(nil); enc.Encode(p) }",
        id="reassigned-constructor-still-consumes",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc, other *$E.Encoder, p Payload) { enc = other; enc.Encode(p) }",
        id="reassigned-parameter-still-consumes",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, value any) { "
        "switch _ = enc.Encode(p); enc := value.(type) { case Fake: _ = enc } }",
        id="type-switch-assignment-initializer-consumes-outer-parameter",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, value any) { "
        "switch enc.Encode(p); enc := value.(type) { case Fake: _ = enc } }",
        id="type-switch-call-initializer-consumes-outer-parameter",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, value any) { "
        "switch err := enc.Encode(p); enc := value.(type) { case Fake: _ = err; _ = enc } }",
        id="type-switch-short-initializer-consumes-outer-parameter",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, value any) { "
        "switch _ = enc.Encode(p); enc := value.(type) { case Fake: enc.Encode(p) } }",
        id="type-switch-initializer-and-guard-consume-payload",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func f() any { return nil }\n"
        + "func Send(enc *$E.Encoder, p Payload) { "
        "switch x := f(); enc := x.(type) { case Fake: _ = enc }; enc.Encode(p) }",
        id="type-switch-initializer-and-guard-do-not-leak",
    ),
    pytest.param(
        'import enc "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc *enc.Encoder, p Payload) error { return enc.Encode(p) }",
        id="shadowing-parameter-name",
    ),
    pytest.param(
        'import enc "encoding/$E"\n'
        + _PAYLOAD
        + "type T struct{}\n"
        + "func (r T) Send(enc *enc.Encoder, p Payload) error { return enc.Encode(p) }",
        id="shadowing-method-parameter-name",
    ),
    pytest.param(
        'import enc "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(e *enc.Encoder, p Payload) (enc error) { return e.Encode(p) }",
        id="shadowing-named-result",
    ),
    pytest.param(
        'import enc "encoding/$E"\n'
        + _PAYLOAD
        + "func Send() error { f := func(enc *enc.Encoder, p Payload) error "
        "{ return enc.Encode(p) }; return f(nil, Payload{}) }",
        id="shadowing-closure-parameter-name",
    ),
    pytest.param(
        'import enc "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(p Payload) error { f := func(e *enc.Encoder, q Payload) error "
        "{ return e.Encode(q) }; return f(nil, p) }",
        id="closure-signature-sees-visible-package",
    ),
)

_CONSERVATIVE_BODIES = (
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload) { fakes := []Fake{Fake{}}; "
        "for enc := range fakes { enc.Encode(p) } }",
        id="range-shadows-receiver",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, ch chan Fake) { "
        "select { case enc := <-ch: enc.Encode(p) } }",
        id="select-shadows-receiver",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload) { { enc := Fake{}; enc.Encode(p) } }",
        id="short-declaration-shadows-receiver",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        "type Item struct { Name string }\n"
        "type Payload struct { Public string; Items []Item }\n"
        "func Send(enc *$E.Encoder, p Payload) error { "
        "for _, p := range p.Items { if err := enc.Encode(p); err != nil { return err } }; "
        "return nil }",
        id="range-shadows-payload-binding",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc $E.Encoder, p Payload) error { return enc.Encode(p) }",
        id="non-pointer-parameter",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc **$E.Encoder, p Payload) error { return enc.Encode(p) }",
        id="double-pointer-parameter",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(encs []*$E.Encoder, p Payload) error { return encs[0].Encode(p) }",
        id="slice-parameter",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + 'func Send(m map[string]*$E.Encoder, p Payload) error { return m["a"].Encode(p) }',
        id="map-parameter",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        "type Encoder interface { Encode(any) error }\n"
        + _PAYLOAD
        + "func Send(enc Encoder, p Payload) error { return enc.Encode(p) }",
        id="local-interface-type",
    ),
    pytest.param(
        _PAYLOAD + "func Send(enc *$E.Encoder, p Payload) error { return enc.Encode(p) }",
        id="missing-import",
    ),
    pytest.param(
        "type Encoder struct{}\n"
        "func (e *Encoder) Encode(v any) error { return nil }\n"
        + _PAYLOAD
        + "func Send(enc *Encoder, p Payload) error { return enc.Encode(p) }",
        id="local-struct-type",
    ),
    pytest.param(
        'import $E "example.com/fake/$E"\n'
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload) error { return enc.Encode(p) }",
        id="fake-package-module",
    ),
    pytest.param(
        _FAKE + _PAYLOAD + "func Send(f Fake, p Payload) error { return f.Encode(p) }",
        id="unrelated-encode-method",
    ),
    pytest.param(
        "type Fake struct{}\n"
        "func (f Fake) Encode(a, b any) error { return nil }\n"
        + _PAYLOAD
        + "func Send(f Fake, p Payload) error { return f.Encode(p, 0) }",
        id="multi-argument-encode-method",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func run(p Payload) (enc *$E.Encoder) { enc.Encode(p); return nil }",
        id="named-result",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func run(p Payload) { $E := Fake{}; $E.Encode(p) }",
        id="local-variable-shadows-package",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "type Holder struct { Enc *$E.Encoder }\n"
        + "func Send(h Holder, p Payload) error { return h.Enc.Encode(p) }",
        id="struct-field-typed-encoder",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload) { { var enc = Fake{}; enc.Encode(p) } }",
        id="inner-var-value-shadows-receiver",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload) { { var enc = enc; enc.Encode(p) } }",
        id="inner-var-alias-shadows-receiver",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload) { { const enc = 1; _ = enc }; enc.Encode(p) }",
        id="inner-const-shadows-receiver",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc Fake, p Payload) { { var enc *$E.Encoder; _ = enc }; enc.Encode(p) }",
        id="inner-var-type-redeclares-outer-parameter",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, value any) { "
        "switch enc := value.(type) { case Fake: enc.Encode(p) } }",
        id="type-switch-guard-shadows-receiver",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, value any) { "
        "switch enc := value.(type) { default: enc.Encode(p) } }",
        id="type-switch-default-shadows-receiver",
    ),
    pytest.param(
        'import "encoding/$E"\n' + _FAKE + _PAYLOAD + "func Send(enc *$E.Encoder, p Payload) { "
        "switch enc := enc.(type) { case Fake: enc.Encode(p) } }",
        id="type-switch-guard-reads-outer-parameter",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + "func f() any { return nil }\n"
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload) { "
        "switch x := f(); enc := x.(type) { case Fake: enc.Encode(p) } }",
        id="type-switch-initializer-guard-shadows-receiver",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func Send(enc *$E.Encoder, p Payload, value any) { "
        "switch _ = value; enc := value.(type) { case Fake: enc.Encode(p) } }",
        id="type-switch-initializer-without-outer-read",
    ),
    pytest.param(
        'import "encoding/$E"\n'
        + _FAKE
        + _PAYLOAD
        + "func f() any { return nil }\n"
        + "func h(a, b any) any { return nil }\n"
        + "func Send(enc *$E.Encoder, p Payload, value any) { "
        "switch x := f(); enc := h(x, enc).(type) { case Fake: enc.Encode(p) } }",
        id="type-switch-asserted-call-keeps-guard-shadow",
    ),
    pytest.param(
        'import enc "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(p Payload) error { enc := 1; f := func(e *enc.Encoder, q Payload) error "
        "{ _ = enc; return e.Encode(q) }; return f(nil, p) }",
        id="nested-closure-outer-local-shadows-package",
    ),
)


@pytest.mark.parametrize("encoding", ["json", "xml"])
@pytest.mark.parametrize("body", _POSITIVE_BODIES)
def test_encoder_parameters_consume_serialized_fields(encoding: str, body: str) -> None:
    assert _unused(("main.go", "package main\n" + body.replace("$E", encoding))) == set()


@pytest.mark.parametrize("encoding", ["json", "xml"])
@pytest.mark.parametrize("body", _CONSERVATIVE_BODIES)
def test_unproven_encoder_receivers_keep_unused_fields(encoding: str, body: str) -> None:
    assert _unused(("main.go", "package main\n" + body.replace("$E", encoding))) == {
        "Unused field 'Public'"
    }


_BOUNDARY_BODIES = (
    pytest.param(
        'import enc "encoding/$E"\n'
        + _PAYLOAD
        + "func Send[T any](enc *enc.Encoder, p T) error { return enc.Encode(p) }",
        ("type.broad", "unused.field"),
        id="generic-type-parameter",
    ),
    pytest.param(
        'import enc "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(*enc.Encoder, Payload) error { return nil }",
        ("unused.field",),
        id="unnamed-parameters",
    ),
    pytest.param(
        'import enc "encoding/$E"\n'
        + _PAYLOAD
        + "func Send(enc ...*enc.Encoder) error { return enc[0].Encode(Payload{}) }",
        ("unused.field",),
        id="variadic-parameter",
    ),
    pytest.param(
        'import enc "encoding/$E"\n' + _PAYLOAD + "func F() *enc.Encoder { return nil }",
        ("unused.field",),
        id="single-result-type",
    ),
)


def _diagnostic_rules(*files: tuple[str, str]) -> list[str]:
    sources = tuple(Source(path, code.encode(), Language.GO) for path, code in files)
    return sorted(finding.rule for finding in registry().analyze_sources(sources, Policy()))


@pytest.mark.parametrize("encoding", ["json", "xml"])
@pytest.mark.parametrize(("body", "rules"), _BOUNDARY_BODIES)
def test_signature_boundaries_keep_diagnostics(
    encoding: str, body: str, rules: tuple[str, ...]
) -> None:
    code = "package main\n" + body.replace("$E", encoding)
    assert _diagnostic_rules(("main.go", code)) == list(rules)
    assert _unused(("main.go", code)) == {"Unused field 'Public'"}


@pytest.mark.parametrize("encoding", ["json", "xml"])
def test_self_referential_range_element_consumes_payload_fields(encoding: str) -> None:
    shared = "type Payload struct { Public string; Items []Payload }\n"
    direct = (
        "func Send(enc *$E.Encoder, p Payload) error {\n"
        "\tfor _, p := range p.Items {\n"
        "\t\tif err := enc.Encode(p); err != nil { return err }\n"
        "\t}\n"
        "\treturn nil\n"
        "}\n"
    )
    constructor = (
        "func Send(p Payload) error {\n"
        "\tenc := $E.NewEncoder(os.Stdout)\n"
        "\tfor _, p := range p.Items {\n"
        "\t\tif err := enc.Encode(p); err != nil { return err }\n"
        "\t}\n"
        "\treturn nil\n"
        "}\n"
    )
    direct_code = 'import "encoding/$E"\n' + shared + direct
    constructor_code = 'import ("encoding/$E"; "os")\n' + shared + constructor
    assert _unused(("main.go", "package main\n" + direct_code.replace("$E", encoding))) == set()
    assert (
        _unused(("main.go", "package main\n" + constructor_code.replace("$E", encoding))) == set()
    )


def _encoder_packages(index: SemanticIndex) -> tuple[Node, ...]:
    return tuple(
        package
        for node in walk(index.context.root)
        if node.type == "qualified_type"
        and (name := field(node, "name")) is not None
        and index.text(name) == "Encoder"
        and (package := field(node, "package")) is not None
    )


def _qualified_types(index: SemanticIndex, name: str) -> tuple[Node, ...]:
    return tuple(
        node
        for node in walk(index.context.root)
        if node.type == "qualified_type"
        and (type_name := field(node, "name")) is not None
        and index.text(type_name) == name
    )


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            'package main\nimport (\n\t"encoding/json"\n\twire "encoding/xml"\n)\n'
            "func Send(a *json.Encoder, b *wire.Encoder) {}\n",
            id="parameter-types",
        ),
        pytest.param(
            'package main\nimport (\n\t"encoding/json"\n\twire "encoding/xml"\n)\n'
            "func nested() {\n"
            "\t{\n"
            "\t\tvar a *json.Encoder\n"
            "\t\tvar b *wire.Encoder\n"
            "\t\t_ = a\n"
            "\t\t_ = b\n"
            "\t}\n"
            "}\n",
            id="nested-block-types",
        ),
    ],
)
def test_import_entry_resolves_imports_at_lexical_positions(source: str) -> None:
    indexes = _go_indexes(("main.go", source))
    index = indexes[0]
    values = GoProjectValues(index)
    entries = {entry.name: entry for entry in index.import_entries()}
    packages = _encoder_packages(index)
    assert [index.text(package) for package in packages] == ["json", "wire"]
    for package in packages:
        assert values.import_entry(package) is entries[index.text(package)]
    assert entries["json"].module == "encoding/json"
    assert entries["wire"].module == "encoding/xml"


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "package main\nfunc Send(enc *json.Encoder) {}\n",
            id="unbound-package-name",
        ),
        pytest.param(
            'package main\nimport "encoding/json"\n'
            "type Encoder struct{}\n"
            "type Fake struct{}\n"
            "func shadow() {\n"
            "\tjson := Fake{}\n"
            "\tvar value *json.Encoder\n"
            "\t_ = value\n"
            "\t_ = json\n"
            "}\n",
            id="local-variable-shadow",
        ),
        pytest.param(
            "package main\ntype json struct{}\nfunc Send(enc *json.Encoder) {}\n",
            id="package-level-same-name",
        ),
    ],
)
def test_import_entry_rejects_non_import_bindings(source: str) -> None:
    indexes = _go_indexes(("main.go", source))
    index = indexes[0]
    values = GoProjectValues(index)
    packages = _encoder_packages(index)
    assert len(packages) == 1
    assert values.import_entry(packages[0]) is None


@pytest.mark.parametrize("encoding", ["json", "xml"])
def test_receiver_annotation_resolves_package_import(encoding: str) -> None:
    source = (
        "package main\n"
        f'import enc "encoding/{encoding}"\n'
        + _PAYLOAD
        + "func (enc *enc.Encoder) M(p Payload) error { return enc.Encode(p) }\n"
    )
    index = _go_indexes(("main.go", source))[0]
    packages = _encoder_packages(index)
    assert len(packages) == 1
    package = packages[0]
    assert package.type == "package_identifier"
    assert index.text(package) == "enc"
    assert index.locations.get(package.id) == 0
    binding = index.lookup(index.text(package), index.locations.get(package.id, 0))
    assert binding is not None
    assert binding.kind == "import"


def test_method_receiver_signature_keeps_method_attachment() -> None:
    source = (
        "package main\n"
        "type Payload struct { Public string }\n"
        "func (p *Payload) M() string { return p.Public }\n"
        "func main() { _ = (&Payload{}).M() }\n"
    )
    assert _unused(("main.go", source)) == set()
    index = _go_indexes(("main.go", source))[0]
    method = next(symbol for symbol in index.attached_members.values() if symbol.name == "M")
    assert method.reads


def test_imported_package_member_resolution_keeps_directory_uniqueness() -> None:
    indexes = _go_indexes(
        ("helper/a.go", "package helper\ntype Item struct{}\n"),
        ("helper/b.go", "package helper\ntype Item struct{}\n"),
        ("helper/unique.go", "package helper\ntype Unique struct{}\n"),
        (
            "main.go",
            'package main\nimport "example/helper"\nfunc use(a helper.Unique, b helper.Item) {}\n',
        ),
    )
    main = next(index for index in indexes if index.context.source.path == "main.go")
    unique_index = next(
        index for index in indexes if index.context.source.path == "helper/unique.go"
    )
    values = GoProjectValues(main)
    unique = _qualified_types(main, "Unique")[0]
    item = _qualified_types(main, "Item")[0]
    package = field(unique, "package")
    assert package is not None
    entry = values.import_entry(package)
    assert entry is not None and entry.module == "example/helper"
    assert values.imported(unique) is unique_index.scopes[0].symbols["Unique"]
    assert values.imported(item) is None


def _dense_alias_source(imports: int, calls: int) -> str:
    lines = ["package main", "import (", '\t"encoding/json"']
    lines.extend(f'\talias{index} "example.com/pkg{index}"' for index in range(imports))
    lines.extend(
        (
            ")",
            "type Payload struct { Public string; Items []Payload }",
            "func Send(enc *alias0.Encoder, p Payload) error {",
            *("\tenc.Encode(p)" for _ in range(calls)),
            "\treturn nil",
            "}",
        )
    )
    return "\n".join(lines) + "\n"


def test_import_entry_reuses_cached_entries_without_rereading_imports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    original = GoSemanticSyntax.imports

    def counted_imports(self: GoSemanticSyntax, context: TreeContext) -> tuple[ImportedName, ...]:
        nonlocal calls
        calls += 1
        return original(self, context)

    monkeypatch.setattr(GoSemanticSyntax, "imports", counted_imports)
    indexes = _go_indexes(("main.go", _dense_alias_source(36, 100)))
    index = indexes[0]
    assert calls == 1
    values = GoProjectValues(index)
    packages = _encoder_packages(index)
    assert len(packages) == 1
    for _ in range(100):
        entry = values.import_entry(packages[0])
        assert entry is not None and entry.module == "example.com/pkg0"
    assert calls == 1


class _IndexedImportTable(dict[tuple[int, int], ImportedName]):
    """Fail when import lookups enumerate entries instead of indexing them."""

    def __iter__(self) -> Iterator[tuple[int, int]]:
        raise AssertionError("import lookups must not iterate the import table")

    def keys(self) -> NoReturn:
        raise AssertionError("import lookups must not enumerate import table keys")

    def values(self) -> NoReturn:
        raise AssertionError("import lookups must not enumerate import table values")

    def items(self) -> NoReturn:
        raise AssertionError("import lookups must not enumerate import table items")


def test_import_entry_indexes_import_table_without_iteration() -> None:
    indexes = _go_indexes(
        (
            "main.go",
            'package main\nimport (\n\t"encoding/json"\n\twire "encoding/xml"\n)\n'
            "func Send(a *json.Encoder, b *wire.Encoder) {}\n",
        )
    )
    index = indexes[0]
    values = GoProjectValues(index)
    table = _IndexedImportTable()
    for key, entry in values._imports.items():
        table[key] = entry
    values._imports = table
    entries = {entry.name: entry for entry in index.import_entries()}
    packages = _encoder_packages(index)
    assert [index.text(package) for package in packages] == ["json", "wire"]
    for package in packages:
        assert values.import_entry(package) is entries[index.text(package)]
