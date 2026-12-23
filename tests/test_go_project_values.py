"""Go project-level evidence is built once per session project."""

import pytest

from pluvy.analysis.context import TreeContext
from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.engine import registry
from pluvy.languages.go.project_values import GoProjectValues
from pluvy.languages.go.semantic_syntax import GoSemanticSyntax
from pluvy.languages.go.value_origins import GoValueOrigins
from pluvy.languages.typescript.semantic_syntax import TypeScriptSemanticSyntax
from pluvy.parsing.treesitter import TreeParser, field, walk
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ImportedName, Symbol
from pluvy.semantics.project import ProjectUsage
from pluvy.source import Language, Source

_ENCODE_HELPER = (
    'package helper\nimport "encoding/json"\nfunc Encode[T any](v T) { json.Marshal(v) }\n'
)

_MAIN_WITH_VALUE = (
    "package main\n"
    'import "example/helper"\n'
    "type Value struct { Read string; Unread string }\n"
    "func main() { helper.Encode[Value](Value{}) }\n"
)


def _go_sources(*files: tuple[str, str]) -> tuple[Source, ...]:
    return tuple(Source(path, code.encode(), Language.GO) for path, code in files)


def _go_indexes(*files: tuple[str, str]) -> tuple[SemanticIndex, ...]:
    parser = tree_parser(Language.GO)
    policy = Policy()
    syntax = GoSemanticSyntax().for_session()
    indexes: list[SemanticIndex] = []
    for path, code in files:
        source = Source(path, code.encode(), Language.GO)
        context = parser.parse(source, policy)
        index = SemanticIndex(context, syntax)
        context.semantic_index = index
        indexes.append(index)
    ProjectUsage(tuple(indexes)).prepare()
    return tuple(indexes)


def _prepared_indexes(
    session: AnalysisSession,
    sources: tuple[Source, ...],
    bindings: dict[Language, SemanticBinding],
    parser: TreeParser,
) -> tuple[SemanticIndex, ...]:
    session.prepare(sources, bindings)
    return tuple(session.context(source, parser).require_index() for source in sources)


def _parameter(index: SemanticIndex, function_name: str, parameter_name: str) -> Symbol:
    function = next(
        node
        for node in walk(index.context.root)
        if node.type == "function_declaration"
        and (name := field(node, "name")) is not None
        and index.text(name) == function_name
    )
    return next(
        symbol
        for symbol in index.symbols()
        if symbol.kind == "parameter"
        and symbol.name == parameter_name
        and index.scopes[symbol.scope].node == function
    )


def _locations(index: SemanticIndex, reads: frozenset[int]) -> set[tuple[str, int, int]]:
    points = {node.id: node.start_point for node in walk(index.context.root)}
    return {
        (index.context.source.path, points[node_id].row, points[node_id].column)
        for node_id in reads
    }


def _project_locations(
    indexes: tuple[SemanticIndex, ...], reads: frozenset[int]
) -> set[tuple[str, int, int]]:
    points = {
        node.id: (
            index.context.source.path,
            node.start_point.row,
            node.start_point.column,
        )
        for index in indexes
        for node in walk(index.context.root)
    }
    return {points[node_id] for node_id in reads}


def _recorded_usage(
    session: AnalysisSession,
    sources: tuple[Source, ...],
    bindings: dict[Language, SemanticBinding],
) -> tuple[set[tuple[str, int, int]], tuple[tuple[str, int, int, str], ...]]:
    indexes = tuple(
        session.context(source, bindings[source.language].parser).require_index()
        for source in sources
    )
    usage = session.context(sources[0], bindings[sources[0].language].parser).require_usage()
    findings = registry().analyze(sources[0], session.policy, session)
    return (
        _project_locations(indexes, usage.contract_reads),
        tuple((finding.path, finding.line, finding.column, finding.rule) for finding in findings),
    )


def test_go_import_entries_are_extracted_once_per_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    original = GoSemanticSyntax.imports

    def counted_imports(self: GoSemanticSyntax, context: TreeContext) -> tuple[ImportedName, ...]:
        nonlocal calls
        calls += 1
        return original(self, context)

    monkeypatch.setattr(GoSemanticSyntax, "imports", counted_imports)
    sources = _go_sources(
        *(
            (
                f"file{index}.go",
                f"package main\n"
                f"type Value{index} struct {{ Read string }}\n"
                f"func compare{index}() {{ _ = Value{index}{{}} == Value{index}{{}} }}\n",
            )
            for index in range(4)
        )
    )
    findings = registry().analyze_sources(sources, Policy())
    assert any(finding.rule == "unused.function" for finding in findings)
    assert calls == 4


def test_value_origins_construction_reuses_cached_import_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    original = GoSemanticSyntax.imports

    def counted_imports(self: GoSemanticSyntax, context: TreeContext) -> tuple[ImportedName, ...]:
        nonlocal calls
        calls += 1
        return original(self, context)

    monkeypatch.setattr(GoSemanticSyntax, "imports", counted_imports)
    indexes = _go_indexes(
        (
            "main.go",
            "package main\n"
            "type Value struct { Read string }\n"
            "func compare() { _ = Value{} == Value{} }\n",
        )
    )
    assert calls == 1
    values = GoProjectValues(indexes[0])
    origins = GoValueOrigins(indexes[0], values)
    assert calls == 1
    assert origins.index is indexes[0]


def test_go_project_values_is_constructed_once_per_full_analysis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    constructions = 0
    original = GoProjectValues.__init__

    def counted(self: GoProjectValues, index: SemanticIndex) -> None:
        nonlocal constructions
        constructions += 1
        original(self, index)

    monkeypatch.setattr(GoProjectValues, "__init__", counted)
    sources = _go_sources(
        ("helper/encode.go", _ENCODE_HELPER),
        ("main.go", _MAIN_WITH_VALUE),
        (
            "other.go",
            "package main\ntype Other struct { Read string }\n"
            "func compare() { _ = Other{} == Other{} }\n",
        ),
    )
    findings = registry().analyze_sources(sources, Policy())
    assert any(finding.rule == "unused.function" for finding in findings)
    assert constructions == 1


def test_call_site_table_is_built_once_for_repeated_queries() -> None:
    indexes = _go_indexes(
        (
            "main.go",
            "package main\n"
            "type Value struct { Read string }\n"
            "func encode[T any](a, b T) { _ = a; _ = b }\n"
            "func main() {\n"
            "    encode[Value](Value{}, Value{})\n"
            "    encode[Value](Value{}, Value{})\n"
            "}\n",
        )
    )
    index = indexes[0]
    values = GoProjectValues(index)
    function = next(
        node
        for node in walk(index.context.root)
        if node.type == "function_declaration"
        and (name := field(node, "name")) is not None
        and index.text(name) == "encode"
    )
    first = values.call_sites(function)
    second = values.call_sites(function)
    assert len(first) == 2
    assert second is first


def test_go_session_rebuilds_project_values_when_root_set_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    constructions = 0
    original = GoProjectValues.__init__

    def counted(self: GoProjectValues, index: SemanticIndex) -> None:
        nonlocal constructions
        constructions += 1
        original(self, index)

    monkeypatch.setattr(GoProjectValues, "__init__", counted)
    parser = tree_parser(Language.GO)
    composed = GoSemanticSyntax()
    policy = Policy()
    bindings = {Language.GO: SemanticBinding(parser, composed)}
    sources_a = _go_sources(
        ("a/helper/encode.go", _ENCODE_HELPER),
        ("a/main.go", _MAIN_WITH_VALUE),
    )
    sources_b = _go_sources(
        ("b/helper/encode.go", _ENCODE_HELPER),
        ("b/main.go", _MAIN_WITH_VALUE),
        (
            "b/extra.go",
            "package main\ntype Extra struct { Read string }\n"
            "func extra() { _ = Extra{} == Extra{} }\n",
        ),
    )
    session = AnalysisSession(policy)
    first = _prepared_indexes(session, sources_a, bindings, parser)
    assert constructions == 1
    second = _prepared_indexes(session, sources_b, bindings, parser)
    assert constructions == 2
    assert second[0].syntax is first[0].syntax


def test_go_session_rebuilt_evidence_matches_standalone_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser = tree_parser(Language.GO)
    policy = Policy()
    sources_a = _go_sources(
        ("a/helper/encode.go", _ENCODE_HELPER),
        ("a/main.go", _MAIN_WITH_VALUE),
    )
    sources_b = _go_sources(
        ("b/helper/encode.go", _ENCODE_HELPER),
        ("b/main.go", _MAIN_WITH_VALUE),
        (
            "b/extra.go",
            "package main\ntype Extra struct { Read string; Unread string }\n"
            "func extra() { _ = Extra{} == Extra{} }\n",
        ),
    )
    standalone_bindings = {Language.GO: SemanticBinding(parser, GoSemanticSyntax())}
    standalone_session = AnalysisSession(policy)
    standalone = _prepared_indexes(standalone_session, sources_b, standalone_bindings, parser)
    expected = {
        index.context.source.path: _locations(index, index.syntax.consumed_fields(index))
        for index in standalone
    }
    constructions = 0
    original = GoProjectValues.__init__

    def counted(self: GoProjectValues, index: SemanticIndex) -> None:
        nonlocal constructions
        constructions += 1
        original(self, index)

    monkeypatch.setattr(GoProjectValues, "__init__", counted)
    composed = GoSemanticSyntax()
    bindings = {Language.GO: SemanticBinding(parser, composed)}
    session = AnalysisSession(policy)
    prepared_a = _prepared_indexes(session, sources_a, bindings, parser)
    a_nodes = {node.id for index in prepared_a for node in walk(index.context.root)}
    prepared_b = _prepared_indexes(session, sources_b, bindings, parser)
    actual: dict[str, set[tuple[str, int, int]]] = {}
    b_reads: set[int] = set()
    for index in prepared_b:
        reads = index.syntax.consumed_fields(index)
        b_reads.update(reads)
        actual[index.context.source.path] = _locations(index, reads)
    assert constructions == 2
    assert actual == expected
    assert b_reads.isdisjoint(a_nodes)


def test_go_session_reuses_project_values_for_the_same_root_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    constructions = 0
    original = GoProjectValues.__init__

    def counted(self: GoProjectValues, index: SemanticIndex) -> None:
        nonlocal constructions
        constructions += 1
        original(self, index)

    monkeypatch.setattr(GoProjectValues, "__init__", counted)
    parser = tree_parser(Language.GO)
    policy = Policy()
    bindings = {Language.GO: SemanticBinding(parser, GoSemanticSyntax())}
    sources = _go_sources(
        ("helper/encode.go", _ENCODE_HELPER),
        ("main.go", _MAIN_WITH_VALUE),
    )
    session = AnalysisSession(policy)
    first = _prepared_indexes(session, sources, bindings, parser)
    assert constructions == 1
    second = _prepared_indexes(session, sources, bindings, parser)
    first_reads = tuple(index.syntax.consumed_fields(index) for index in first)
    second_reads = tuple(index.syntax.consumed_fields(index) for index in second)
    assert constructions == 1
    assert second_reads == first_reads


def test_argument_order_follows_peer_order_and_file_preorder() -> None:
    call = (
        "package main\n"
        "func use() {\n"
        "    encode[Value](Value{}, Other{})\n"
        "    encode[Value](Value{}, Other{})\n"
        "}\n"
    )
    files = (
        ("call_b.go", call),
        ("call_a.go", call),
        ("call_c.go", call),
        ("types.go", "package main\ntype Value struct { Read string }\ntype Other struct{}\n"),
        (
            "define.go",
            "package main\nfunc encode[T any](a, b T) { _ = a; _ = b }\n",
        ),
    )
    indexes = _go_indexes(*files)
    define_index = indexes[-1]
    values = GoProjectValues(indexes[0])
    origins = GoValueOrigins(define_index, values)
    arguments = origins.arguments(_parameter(define_index, "encode", "a"))
    points = {
        node.id: (
            index.context.source.path,
            node.start_point.row,
            node.start_point.column,
        )
        for index in indexes
        for node in walk(index.context.root)
    }
    expected: list[tuple[str, int, int]] = []
    for source in _go_sources(*files[:3]):
        for row, line in enumerate(source.content.decode().splitlines()):
            column = line.find("Value{}")
            if column >= 0:
                expected.append((source.path, row, column))
    assert [points[node.id] for node in arguments] == expected


def test_package_member_resolution_requires_a_unique_directory_symbol() -> None:
    indexes = _go_indexes(
        ("helper/a.go", "package helper\ntype Item struct{}\n"),
        ("helper/b.go", "package helper\ntype Item struct{}\n"),
        ("helper/unique.go", "package helper\ntype Unique struct{}\n"),
        ("pkg/value.go", "package pkg\ntype Item struct{}\n"),
        ("b/pkg/value.go", "package pkg\ntype Leaf struct{}\n"),
        ("root.go", "package main\ntype Encode struct{}\ntype Unique struct{}\n"),
        ("main.go", "package main\n"),
    )
    values = GoProjectValues(indexes[0])
    helper_unique = indexes[2].scopes[0].symbols["Unique"]
    pkg_item = indexes[3].scopes[0].symbols["Item"]
    nested_leaf = indexes[4].scopes[0].symbols["Leaf"]
    assert values.package_member("example/helper", "Item") is None
    assert values.package_member("example.com/x/helper", "Unique") is helper_unique
    assert values.package_member("a/pkg", "Item") is pkg_item
    assert values.package_member("a/pkg", "Leaf") is None
    assert values.package_member("b/pkg", "Leaf") is nested_leaf
    assert values.package_member("main", "Encode") is None


def test_type_conversion_arguments_only_use_position_zero() -> None:
    indexes = _go_indexes(
        (
            "main.go",
            "package main\n"
            "type Value struct { Read string }\n"
            "func encode[T any](a, b T) { _ = a; _ = b }\n"
            "func pair[T any](a, b, c T) { _ = a; _ = b; _ = c }\n"
            "func main() { encode[Value](Value{}); pair[Value](Value{}, Value{}) }\n",
        )
    )
    index = indexes[0]
    values = GoProjectValues(index)
    origins = GoValueOrigins(index, values)
    converted_a = origins.arguments(_parameter(index, "encode", "a"))
    converted_b = origins.arguments(_parameter(index, "encode", "b"))
    paired_c = origins.arguments(_parameter(index, "pair", "c"))
    conversion = next(
        node for node in walk(index.context.root) if node.type == "type_conversion_expression"
    )
    assert index.text(conversion) == "encode[Value](Value{})"
    assert len(converted_a) == 1
    assert converted_a[0].type == "composite_literal"
    assert converted_b == ()
    assert paired_c == ()


def test_composed_go_syntax_derives_independent_session_instances() -> None:
    parser = tree_parser(Language.GO)
    composed = GoSemanticSyntax()
    bindings = {Language.GO: SemanticBinding(parser, composed)}
    policy = Policy()
    sources_a = _go_sources(
        ("a.go", "package main\ntype A struct { Read string }\nfunc fa() { _ = A{} == A{} }\n")
    )
    sources_b = _go_sources(
        ("b.go", "package main\ntype B struct { Read string }\nfunc fb() { _ = B{} == B{} }\n")
    )
    first = AnalysisSession(policy)
    first.prepare(sources_a, bindings)
    second = AnalysisSession(policy)
    second.prepare(sources_b, bindings)
    first_syntax = first.context(sources_a[0], parser).require_index().syntax
    second_syntax = second.context(sources_b[0], parser).require_index().syntax
    third_syntax = composed.for_session()
    assert isinstance(first_syntax, GoSemanticSyntax)
    assert isinstance(second_syntax, GoSemanticSyntax)
    assert isinstance(third_syntax, GoSemanticSyntax)
    assert first_syntax is not composed
    assert second_syntax is not composed
    assert first_syntax is not second_syntax
    assert third_syntax is not first_syntax
    assert third_syntax is not second_syntax


def test_cross_language_annotated_field_consumer_keeps_findings() -> None:
    sources = (
        Source(
            "main.go",
            b'package main\nimport m "models"\nfunc f() { _ = m.Item == m.Item }\n',
            Language.GO,
        ),
        Source(
            "models.ts",
            b"export class Item { value: number; other: string }\n",
            Language.TYPESCRIPT,
        ),
    )
    findings = registry().analyze_sources(sources, Policy())
    assert [(finding.path, finding.line, finding.column, finding.rule) for finding in findings] == [
        ("main.go", 3, 6, "unused.function")
    ]


def test_go_session_rebuilds_call_sites_when_non_go_roots_change() -> None:
    parser = tree_parser(Language.GO)
    typescript_parser = tree_parser(Language.TYPESCRIPT)
    policy = Policy()
    main = Source(
        "main.go",
        b'package main\nimport h "helper"\ntype Value struct { Read string }\n'
        b"func main() { h.Encode(Value{}) }\n",
        Language.GO,
    )
    helper = Source(
        "helper/models.go",
        b'package helper\nimport "encoding/json"\nfunc Encode[T any](v T) { json.Marshal(v) }\n',
        Language.GO,
    )
    shadowing = Source(
        "helper.ts",
        b"export const Encode = (v: number) => v;\n",
        Language.TYPESCRIPT,
    )
    replaced = Source(
        "helper.ts",
        b"export const Other = 1;\n",
        Language.TYPESCRIPT,
    )
    bindings = {
        Language.GO: SemanticBinding(parser, GoSemanticSyntax()),
        Language.TYPESCRIPT: SemanticBinding(typescript_parser, TypeScriptSemanticSyntax()),
    }
    session = AnalysisSession(policy)
    first_sources = (main, helper, shadowing)
    session.prepare(first_sources, bindings)
    first_reads, first_findings = _recorded_usage(session, first_sources, bindings)
    second_sources = (main, helper, replaced)
    session.prepare(second_sources, bindings)
    second_reads, second_findings = _recorded_usage(session, second_sources, bindings)
    standalone_bindings = {
        Language.GO: SemanticBinding(parser, GoSemanticSyntax()),
        Language.TYPESCRIPT: SemanticBinding(typescript_parser, TypeScriptSemanticSyntax()),
    }
    standalone_session = AnalysisSession(policy)
    standalone_session.prepare(second_sources, standalone_bindings)
    expected = _recorded_usage(standalone_session, second_sources, standalone_bindings)
    assert ("main.go", 2, 20) not in first_reads
    assert ("main.go", 3, 21, "unused.field") in first_findings
    assert ("main.go", 2, 20) in second_reads
    assert second_findings == ()
    assert (second_reads, second_findings) == expected
