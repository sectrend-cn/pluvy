"""Deterministic Java semantic performance invariants and behavior preservation."""

from dataclasses import dataclass, replace

import pytest
from test_language_adapters import _only_policy
from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.diagnostics import AnalysisError
from pluvy.engine import check
from pluvy.languages.java.semantic_syntax import JavaSemanticSyntax
from pluvy.languages.java.type_syntax import JavaTypeChecks
from pluvy.parsing.treesitter import spelling, walk
from pluvy.plugins.builtins import builtin_analyzers, builtin_registry, tree_parser
from pluvy.plugins.registry import AnalyzerRegistry
from pluvy.policy.models import Policy
from pluvy.semantics.encoding_options import BROAD_TYPE
from pluvy.semantics.model import ImportedName
from pluvy.source import Language, Source


@dataclass
class _Calls:
    count: int = 0


def _java_source(content: str, path: str) -> Source:
    return Source(path, content.encode(), Language.JAVA)


class _ConfiguredSyntax(JavaSemanticSyntax):
    entry: str = "onStop"

    def exported(self, node: Node, name: str, context: TreeContext) -> bool:
        return name == self.entry or super().exported(node, name, context)


class _RequiredSyntax(_ConfiguredSyntax):
    def __init__(self, entry: str) -> None:
        super().__init__()
        self.entry = entry


@dataclass(frozen=True)
class _FrozenSyntax(JavaSemanticSyntax):
    entry: str

    def exported(self, node: Node, name: str, context: TreeContext) -> bool:
        return name == self.entry or super().exported(node, name, context)


def _dense_java(identifiers: int, name: str = "Dense") -> Source:
    kinds = ("Object", "List", "Marker")
    lines = [
        "package probe;",
        "import java.util.List;",
        "import app.Marker;",
        f"class {name} {{",
    ]
    lines.extend(f"    {kinds[index % len(kinds)]} field{index};" for index in range(identifiers))
    lines.append("}")
    return _java_source("\n".join(lines) + "\n", f"{name}.java")


def _private_overloads(methods: int) -> str:
    rows: list[str] = []
    for index in range(methods):
        parameters = ", ".join(f"int value{index}_{slot}" for slot in range(index + 1))
        rows.append(f"    private int pick({parameters}) {{ return value{index}_0; }}")
    return "\n".join(rows)


def _instrument_imports(monkeypatch: pytest.MonkeyPatch) -> _Calls:
    calls = _Calls()
    original = JavaSemanticSyntax.imports

    def counted(self: JavaSemanticSyntax, context: TreeContext) -> tuple[ImportedName, ...]:
        calls.count += 1
        return original(self, context)

    monkeypatch.setattr(JavaSemanticSyntax, "imports", counted)
    return calls


def _instrument_overload_tables(monkeypatch: pytest.MonkeyPatch) -> _Calls:
    calls = _Calls()
    original = JavaSemanticSyntax._overload_table

    def counted(self: JavaSemanticSyntax, parent: Node, context: TreeContext) -> dict[str, int]:
        calls.count += 1
        return original(self, parent, context)

    monkeypatch.setattr(JavaSemanticSyntax, "_overload_table", counted)
    return calls


def _instrument_initializations(monkeypatch: pytest.MonkeyPatch) -> _Calls:
    calls = _Calls()
    original = JavaSemanticSyntax.__init__

    def counted(self: JavaSemanticSyntax) -> None:
        calls.count += 1
        original(self)

    monkeypatch.setattr(JavaSemanticSyntax, "__init__", counted)
    return calls


@pytest.mark.parametrize("identifiers", [10, 300])
@pytest.mark.parametrize(
    "policy",
    [_only_policy("type.broad", "type.assertion"), Policy()],
    ids=["typed", "full"],
)
def test_java_imports_are_extracted_once_per_snapshot(
    monkeypatch: pytest.MonkeyPatch, identifiers: int, policy: Policy
) -> None:
    calls = _instrument_imports(monkeypatch)
    findings = builtin_registry().analyze_sources((_dense_java(identifiers),), policy)
    assert calls.count == 1
    assert any(finding.rule == "type.broad" for finding in findings)


def test_java_imports_are_extracted_once_for_each_snapshot_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _instrument_imports(monkeypatch)
    sources = tuple(_dense_java(20, f"File{index}") for index in range(3))
    findings = builtin_registry().analyze_sources(sources, Policy())
    assert calls.count == 3
    assert any(finding.rule == "type.broad" for finding in findings)


def test_java_syntax_initialization_is_independent_of_type_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _instrument_initializations(monkeypatch)
    counts: list[int] = []
    for identifiers in (10, 300):
        calls.count = 0
        findings = builtin_registry().analyze_sources((_dense_java(identifiers),), Policy())
        assert any(finding.rule == "type.broad" for finding in findings)
        counts.append(calls.count)
    assert counts[0] == counts[1]
    assert counts[0] <= 2


@pytest.mark.parametrize("methods", [5, 40])
def test_java_overload_table_is_built_once_per_class_body(
    monkeypatch: pytest.MonkeyPatch, methods: int
) -> None:
    calls = _instrument_overload_tables(monkeypatch)
    content = "class Example {\n" + _private_overloads(methods) + "\n}\n"
    findings = builtin_registry().analyze_sources(
        (_java_source(content, "Example.java"),), _only_policy("unused.function")
    )
    assert calls.count == 1
    assert findings == ()


def test_java_overload_table_is_built_once_for_each_class_in_a_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _instrument_overload_tables(monkeypatch)
    content = (
        "class First {\n"
        + _private_overloads(3)
        + "\n}\nclass Second {\n"
        + _private_overloads(4)
        + "\n}\n"
    )
    findings = builtin_registry().analyze_sources(
        (_java_source(content, "Two.java"),), _only_policy("unused.function")
    )
    assert calls.count == 2
    assert findings == ()


def test_java_overload_tables_are_built_once_for_each_file_in_one_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _instrument_overload_tables(monkeypatch)
    first = _java_source("class First {\n" + _private_overloads(2) + "\n}\n", "First.java")
    second = _java_source("class Second {\n" + _private_overloads(3) + "\n}\n", "Second.java")
    findings = builtin_registry().analyze_sources((first, second), _only_policy("unused.function"))
    assert calls.count == 2
    assert findings == ()


def test_java_semantic_syntax_is_derived_per_session() -> None:
    parser = tree_parser(Language.JAVA)
    composed = JavaSemanticSyntax()
    source = Source("Example.java", b"class Example {}", Language.JAVA)
    first = AnalysisSession(Policy())
    first.prepare((source,), {Language.JAVA: SemanticBinding(parser, composed)})
    second = AnalysisSession(Policy())
    second.prepare((source,), {Language.JAVA: SemanticBinding(parser, composed)})
    first_syntax = first.context(source, parser).require_index().syntax
    second_syntax = second.context(source, parser).require_index().syntax
    assert isinstance(first_syntax, JavaSemanticSyntax)
    assert first_syntax is not composed
    assert isinstance(second_syntax, JavaSemanticSyntax)
    assert second_syntax is not composed
    assert second_syntax is not first_syntax


def test_java_overloaded_methods_are_exported_without_calls() -> None:
    content = (
        "class Example {\n"
        "    private int pick(int value) { return value; }\n"
        "    int pick(long value) { return value == 0 ? 0 : 1; }\n"
        "    @Deprecated int pick(String value) { return value.length(); }\n"
        "}\n"
    )
    source = _java_source(content, "Example.java")
    assert check(source, _only_policy("unused.function")) == ()


def test_java_single_private_method_reports_unused_function() -> None:
    content = "class Example {\n    private int pick(int value) { return value; }\n}\n"
    source = _java_source(content, "Example.java")
    findings = check(source, _only_policy("unused.function"))
    assert [(finding.rule, finding.line) for finding in findings] == [("unused.function", 2)]


def test_java_overloads_are_isolated_between_classes_in_one_file() -> None:
    content = (
        "class Overloaded {\n"
        "    private int pick(int value) { return value; }\n"
        "    int pick(long value) { return value == 0 ? 0 : 1; }\n"
        "}\n"
        "class Single {\n"
        "    private int pick(int value) { return value; }\n"
        "}\n"
    )
    source = _java_source(content, "Example.java")
    findings = check(source, _only_policy("unused.function"))
    assert [(finding.rule, finding.line) for finding in findings] == [("unused.function", 6)]


def test_java_overloads_and_single_methods_are_judged_per_file() -> None:
    overloaded = _java_source(
        "class Overloaded {\n"
        "    private int pick(int value) { return value; }\n"
        "    int pick(long value) { return value == 0 ? 0 : 1; }\n"
        "}\n",
        "Overloaded.java",
    )
    single = _java_source(
        "class Single {\n    private int pick(int value) { return value; }\n}\n",
        "Single.java",
    )
    findings = builtin_registry().analyze_sources(
        (overloaded, single), _only_policy("unused.function")
    )
    assert [(finding.path, finding.rule, finding.line) for finding in findings] == [
        ("Single.java", "unused.function", 2)
    ]


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("class Example { Object value; }", ["type.broad"]),
        ("class Example { java.lang.Object value; }", ["type.broad"]),
        ("class Example { java.util.List value; }", ["type.broad"]),
        ("import app.Object; class Example { Object value; }", []),
        ("class Object {} class Example { Object value; }", []),
        ("import java.util.List; class Example { List value; }", ["type.broad"]),
        ("import app.List; class Example { List value; }", []),
        ("class List {} class Example { List value; }", []),
    ],
)
def test_java_standard_names_and_custom_imports_resolve_type_broad(
    content: str, expected: list[str]
) -> None:
    findings = check(_java_source(content, "Example.java"), _only_policy("type.broad"))
    assert [finding.rule for finding in findings] == expected


@pytest.mark.parametrize(
    ("comment", "expected"),
    [
        ("// NOSONAR", 1),
        ("// nosonar", 1),
        ("// NoSonar", 1),
        ("/* checkstyle:off */", 1),
        ("// CHECKSTYLE:Off", 1),
        ("// noinspection unchecked", 1),
        ("// NOINSPECTION", 1),
        ("// xnoSonar", 0),
        ("// noinspectionX", 0),
        ("// sonar", 0),
    ],
)
def test_java_type_suppression_comments_are_case_insensitive(comment: str, expected: int) -> None:
    content = f"class Example {{ {comment}\nString value; }}"
    findings = check(_java_source(content, "Example.java"), Policy())
    rules = [finding.rule for finding in findings if finding.rule == "type.suppression"]
    assert rules == ["type.suppression"] * expected


def test_java_type_checks_require_semantic_index_for_simple_names() -> None:
    source = _java_source(
        "class Example { Object simple; java.lang.Object qualified; }", "Example.java"
    )
    context = tree_parser(Language.JAVA).parse(source, Policy())
    checks = JavaTypeChecks(context)
    simple = next(
        node
        for node in walk(context.root)
        if node.type == "type_identifier"
        and node.parent is not None
        and node.parent.type != "scoped_type_identifier"
        and spelling(node, source) == "Object"
    )
    with pytest.raises(AnalysisError, match="Semantic evidence was not prepared"):
        assert checks.issue(simple, source) is not None
    qualified = next(
        node
        for node in walk(context.root)
        if node.type == "scoped_type_identifier" and spelling(node, source) == "java.lang.Object"
    )
    assert checks.issue(qualified, source) == (
        BROAD_TYPE.name,
        "Use a concrete contract instead of Object",
    )


def test_java_registered_syntax_subclass_keeps_overrides_in_session_instances() -> None:
    class Hooks(JavaSemanticSyntax):
        def exported(self, node: Node, name: str, context: TreeContext) -> bool:
            return name == "onStart" or super().exported(node, name, context)

    java = {analyzer.definition.language: analyzer for analyzer in builtin_analyzers()}[
        Language.JAVA
    ]
    composed = Hooks()
    registry = AnalyzerRegistry()
    registry.register(replace(java, semantics=composed))
    source = _java_source(
        "class App {\n"
        "    private int onStart(){ return 1; }\n"
        "    private int pick(int a){ return a; }\n"
        "    private int pick(long a){ return 1; }\n"
        "}\n",
        "App.java",
    )
    findings = registry.analyze_sources((source,), Policy())
    assert "unused.function" not in {finding.rule for finding in findings}

    parser = tree_parser(Language.JAVA)
    bindings = {Language.JAVA: SemanticBinding(parser, composed)}
    first = AnalysisSession(Policy())
    first.prepare((source,), bindings)
    second = AnalysisSession(Policy())
    second.prepare((source,), bindings)
    first_syntax = first.context(source, parser).require_index().syntax
    second_syntax = second.context(source, parser).require_index().syntax
    assert isinstance(first_syntax, Hooks)
    assert isinstance(second_syntax, Hooks)
    assert first_syntax is not composed
    assert second_syntax is not composed
    assert second_syntax is not first_syntax
    assert composed._overload_tables == {}
    assert len(first_syntax._overload_tables) == 1
    assert len(second_syntax._overload_tables) == 1
    assert first_syntax._overload_tables is not second_syntax._overload_tables


def test_java_registered_syntax_subclass_keeps_instance_configuration() -> None:
    java = {analyzer.definition.language: analyzer for analyzer in builtin_analyzers()}[
        Language.JAVA
    ]
    composed = _ConfiguredSyntax()
    composed.entry = "onStart"
    registry = AnalyzerRegistry()
    registry.register(replace(java, semantics=composed))
    source = _java_source("class App { private int onStart(){ return 1; } }", "App.java")
    findings = registry.analyze_sources((source,), Policy())
    assert "unused.function" not in {finding.rule for finding in findings}

    parser = tree_parser(Language.JAVA)
    session = AnalysisSession(Policy())
    session.prepare((source,), {Language.JAVA: SemanticBinding(parser, composed)})
    syntax = session.context(source, parser).require_index().syntax
    assert isinstance(syntax, _ConfiguredSyntax)
    assert syntax.entry == "onStart"


@pytest.mark.parametrize(
    "composed",
    [_RequiredSyntax("onStart"), _FrozenSyntax("onStart")],
    ids=["required-constructor", "frozen-dataclass"],
)
def test_java_registered_syntax_with_required_constructor_derives_sessions(
    composed: JavaSemanticSyntax,
) -> None:
    java = {analyzer.definition.language: analyzer for analyzer in builtin_analyzers()}[
        Language.JAVA
    ]
    registry = AnalyzerRegistry()
    registry.register(replace(java, semantics=composed))
    source = _java_source("class App { private int onStart(){ return 1; } }", "App.java")
    findings = registry.analyze_sources((source,), Policy())
    assert "unused.function" not in {finding.rule for finding in findings}
