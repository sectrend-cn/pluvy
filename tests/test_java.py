"""Java grammar integration through the public analysis and CLI seams."""

from pathlib import Path

import pytest

from pluvy.cli import main
from pluvy.diagnostics import Finding, Report
from pluvy.engine import check
from pluvy.plugins.builtins import builtin_registry
from pluvy.policy.models import (
    Boundary,
    Checkers,
    DispatchOptions,
    FunctionSizeOptions,
    ImportOptions,
    Policy,
)
from pluvy.source import Language, Source


def _check(content: str, policy: Policy | None = None) -> tuple[Finding, ...]:
    return check(
        Source("Example.java", content.encode(), Language.JAVA),
        policy if policy is not None else Policy(),
    )


@pytest.mark.parametrize(
    ("declaration", "rule"),
    [
        ("Object value;", "type.broad"),
        ("java.lang.Object value;", "type.broad"),
        ("java.util.List<?> value;", "type.broad"),
        ("java.util.Map value;", "type.broad"),
        ("java.lang . Object value() { return null; }", "type.broad"),
        ("java.lang /* comment */ . Object value() { return null; }", "type.broad"),
        ("java.util /* package */ .List values() { return null; }", "type.broad"),
        ("java.util\n  .Map values() { return null; }", "type.broad"),
        ("String get(String value) { return (String) value; }", "type.assertion"),
        ('@SuppressWarnings("unchecked") String value;', "type.suppression"),
        (
            '@java.lang.SuppressWarnings({"rawtypes", "unchecked"}) String value;',
            "type.suppression",
        ),
        ("// NOSONAR\nString value;", "type.suppression"),
        ("/* CHECKSTYLE:OFF */ String value;", "type.suppression"),
        ("// noinspection unchecked\nString value;", "type.suppression"),
        ("// noqa\nString value;", "type.suppression"),
    ],
)
def test_java_type_and_suppression_diagnostics(declaration: str, rule: str) -> None:
    findings = _check("class Example { " + declaration + " }")
    assert len([finding for finding in findings if finding.rule == rule]) == 1


@pytest.mark.parametrize(
    "content",
    [
        "class Example { int convert(long value) { return (int) value; } }",
        "class Example { java.util.List<String> get(java.util.List<String> value) "
        "{ return value; } }",
        "class Example { java.util.List<? extends String> "
        "get(java.util.List<? extends String> value) { return value; } }",
        "class Example<Object> { Object get(Object value) { return value; } }",
        "class Object {} class Example { Object get(Object value) { return value; } }",
        "import app.Object; class Example { Object get(Object value) { return value; } }",
        "class List {} class Example { List get(List value) { return value; } }",
        "class Example { java.util /* package */ .List<String> values() { return null; } }",
        "class Example { String name() { return java.util /* package */ .List.class.getName(); } }",
        "class Example { com.example . Object value() { return null; } }",
        "class Example { com.example /* pkg */ .List values() { return null; } }",
        "class Example { Outer<java.util.List<String>>.Inner get() { return null; } }",
        "class java { static class util<T> { static class List {} } } "
        "class Example { java.util<String>.List values() { return null; } }",
        "class java<T> { static class lang { static class Object {} } } "
        "class Example { java<String>.lang.Object value() { return null; } }",
        'class Example { String get() { return "Object NOSONAR @SuppressWarnings"; } }',
        "interface Example { String get(String value); }",
        "record Example(int value) { Example { "
        "if (value < 0) throw new IllegalArgumentException(); } }",
    ],
)
def test_java_concrete_contracts_remain_clean(content: str) -> None:
    assert _check(content) == ()


def test_java_imported_raw_collection_is_reported() -> None:
    findings = _check("import java.util.List; class Example { List value; }")
    assert any(f.rule == "type.broad" and "List" in f.message for f in findings)


@pytest.mark.parametrize(
    "content",
    [
        "import java.util.List; class Example { String name() { return List.class.getName(); } }",
        "class Example { String name() { return java.util.List.class.getName(); } }",
        "import java.util.Map; class Example { String name() { return Map.class.getName(); } }",
        "import java.util.List; class Example { String name() { return List[].class.getName(); } }",
        "class Example { String name() { return java.util.List[].class.getName(); } }",
    ],
)
def test_java_class_literals_remain_clean(content: str) -> None:
    assert _check(content) == ()


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (
            "import java.util.List; class Example { List data; }",
            "Declare concrete type arguments for List",
        ),
        (
            "import java.util.Map; class Example { Map value; }",
            "Declare concrete type arguments for Map",
        ),
        (
            "import java.util.ArrayList; class Example { void run() { new ArrayList(); } }",
            "Declare concrete type arguments for ArrayList",
        ),
        (
            "class Example { void use(java.util.List<?> items) { items.clear(); } }",
            "An unbounded wildcard erases the element contract",
        ),
        (
            "class Example { void use(java.util.Map<?, ?> entries) { entries.clear(); } }",
            "An unbounded wildcard erases the element contract",
        ),
    ],
)
def test_java_raw_collections_and_wildcards_remain_reported(content: str, message: str) -> None:
    assert any(f.rule == "type.broad" and message in f.message for f in _check(content))


def test_java_lexical_reads_preserve_field_owners_and_parameter_scopes() -> None:
    findings = _check("""
class Example {
    private int used, written;
    Example(int value) { this.used = value; }
    int read(Example other, int ignored) { written = 1; return other.used; }
    private int dead(int value) { return value; }
    void run() { read(this, 1); }
}
class Other { private int used; }
""")
    assert {(f.rule, f.line) for f in findings} == {
        ("unused.field", 3),
        ("unused.parameter", 5),
        ("unused.function", 6),
        ("unused.return", 7),
        ("unused.field", 9),
    }
    assert next(f for f in findings if f.rule == "unused.return").severity == "warning"


def test_java_lambdas_varargs_and_receiver_parameters() -> None:
    findings = _check("""
class Example {
    void run(Example this, String... values) {
        java.util.function.Function<String, String> first = value -> value;
        java.util.function.Function<String, String> second = (ignored) -> "constant";
        System.out.println(values.length);
    }
}
""")
    assert len(findings) == 1
    assert findings[0].rule == "unused.parameter"
    assert "ignored" in findings[0].message


@pytest.mark.parametrize(
    ("content", "options", "rule", "actual"),
    [
        ("class E { E(int a, int b) {} }", FunctionSizeOptions(parameters=1), "size.parameters", 2),
        (
            "record E(int a, int b) { E {} }",
            FunctionSizeOptions(parameters=1),
            "size.parameters",
            2,
        ),
        (
            "class E { void f(E this, String... a) {} }",
            FunctionSizeOptions(parameters=1),
            "size.parameters",
            0,
        ),
        (
            "class E { void f() { int a = 1; a++; } }",
            FunctionSizeOptions(statements=1),
            "size.statements",
            2,
        ),
        (
            "class E { void f(int[] xs) { for (int x : xs) { if(x > 0) break; } } }",
            FunctionSizeOptions(nesting=1),
            "size.nesting",
            2,
        ),
        (
            "class E { int f(int x) { return switch(x) "
            "{ case 1 -> 2; case 2 -> 3; default -> 0; }; } }",
            FunctionSizeOptions(complexity=2),
            "size.complexity",
            3,
        ),
        (
            "class E { boolean f(boolean a, boolean b) { return a && b || a; } }",
            FunctionSizeOptions(complexity=2),
            "size.complexity",
            3,
        ),
    ],
)
def test_java_function_metrics(
    content: str,
    options: FunctionSizeOptions,
    rule: str,
    actual: int,
) -> None:
    findings = [
        f
        for f in _check(content, Policy(checkers=Checkers(function_size=options)))
        if f.rule == rule
    ]
    if actual == 0:
        assert findings == []
    else:
        assert len(findings) == 1
        assert f"is {actual};" in findings[0].message


def test_java_comments_do_not_count_as_function_lines() -> None:
    content = "class E {\nvoid run() {\n/* long\ncomment */\n// rationale\n}\n}"
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(lines=2)))
    assert _check(content, policy) == ()


def test_java_nested_lambda_has_independent_complexity() -> None:
    content = "class E { void run() { Runnable r = () -> { if (ready()) work(); }; } }"
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(complexity=1)))
    findings = [f for f in _check(content, policy) if f.rule == "size.complexity"]
    assert len(findings) == 1
    assert findings[0].column == content.index("() ->") + 1


@pytest.mark.parametrize("target", ["vendor.Api", "static vendor.Api.send", "vendor.*"])
def test_java_imports_enforce_architecture_boundaries(target: str) -> None:
    boundary = Boundary(name="restricted", sources=("*.java",), forbidden_imports=("vendor.*",))
    policy = Policy(checkers=Checkers(architecture_import=ImportOptions(boundaries=(boundary,))))
    findings = _check(f"import {target}; class Example {{}}", policy)
    assert len(findings) == 1
    assert findings[0].rule == "architecture.import"
    assert findings[0].line == 1
    assert findings[0].column == 1


@pytest.mark.parametrize(
    "expression",
    [
        "language == Kind.JAVA",
        'language == "java"',
        'language.equals("java")',
        '"java".equals(language)',
        "switch(language) { default -> false; }",
    ],
)
def test_java_identity_dispatch(expression: str) -> None:
    content = "class E { boolean select(String language) { return " + expression + "; } }"
    assert any(f.rule == "architecture.dispatch" for f in _check(content))


@pytest.mark.parametrize(
    "expression",
    [
        "kind == Kind.JAVA",
        'kind.equals("java")',
        '"java".equals(kind)',
        "switch(kind) { default -> false; }",
    ],
)
def test_java_configured_selector_dispatch(expression: str) -> None:
    content = "class E { boolean select(String kind) { return " + expression + "; } }"
    policy = Policy(checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("kind",))))
    assert [f.rule for f in _check(content, policy)] == ["architecture.dispatch"]


@pytest.mark.parametrize(
    "body",
    [
        'assert language == "java";',
        'assert language.equals("java");',
        'assert language.equals("java") : "language";',
        'assertTrue(language.equals("java"));',
        'assertFalse(language.equals("java"));',
        'assertEquals(language.equals("java"), true);',
    ],
)
def test_java_assertion_predicates_are_not_identity_dispatch(body: str) -> None:
    content = "class E { void run(String language) { " + body + " } }"
    assert _check(content) == ()


@pytest.mark.parametrize(
    "body",
    [
        (
            'assertThrows(Exception.class, () -> { if (language.equals("java")) '
            "throw new Exception(); });"
        ),
        'assertEquals(1, switch(language) { case "java" -> 1; default -> 2; });',
    ],
)
def test_java_assertion_context_does_not_exempt_control_flow(body: str) -> None:
    content = "class E { void run(String language) { " + body + " } }"
    findings = _check(content)
    assert [finding.rule for finding in findings if finding.rule == "architecture.dispatch"] == [
        "architecture.dispatch"
    ]


def test_java_control_flow_comparisons_stay_identity_dispatch() -> None:
    content = (
        'class E { boolean run(String language) { if (language.equals("java")) '
        "{ return true; } return false; } }"
    )
    findings = _check(content)
    assert [finding.rule for finding in findings if finding.rule == "architecture.dispatch"] == [
        "architecture.dispatch"
    ]


def test_java_returned_assertion_predicate_is_identity_dispatch() -> None:
    content = (
        'class E { boolean run(String language) { return assertTrue(language.equals("java")); } }'
    )
    findings = _check(content)
    assert [finding.rule for finding in findings if finding.rule == "architecture.dispatch"] == [
        "architecture.dispatch"
    ]


@pytest.mark.parametrize(
    "expression",
    [
        'provider == ("local")',
        'provider.equals(("local"))',
        '("local").equals(provider)',
        '(provider) == "local"',
        '(provider).equals("local")',
        'provider == (/* default */ "local")',
        '(/* selected */ provider) == "local"',
        'provider.equals((/* default */ "local"))',
        '(/* selected */ provider).equals("local")',
        'provider.equals(/* default */ "local")',
    ],
)
def test_java_parenthesized_identity_comparisons_are_dispatch(expression: str) -> None:
    content = "class E { boolean run(String provider) { return " + expression + "; } }"
    policy = Policy(
        checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("provider",)))
    )
    assert [f.rule for f in _check(content, policy)] == ["architecture.dispatch"]


def test_java_configured_selectors_replace_the_default_identities() -> None:
    content = 'class E { boolean select(String language) { return language.equals("java"); } }'
    policy = Policy(checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("kind",))))
    assert _check(content, policy) == ()


@pytest.mark.parametrize(
    "expression",
    [
        "this.PROVIDER == selected",
        "this.PROVIDER.equals(selected)",
        "selected.equals(this.PROVIDER)",
    ],
)
def test_java_uppercase_selector_comparisons_with_runtime_values_pass(expression: str) -> None:
    content = "class E { boolean select(String selected) { return " + expression + "; } }"
    policy = Policy(
        checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("PROVIDER",)))
    )
    assert _check(content, policy) == ()


@pytest.mark.parametrize(
    "expression",
    [
        "this.PROVIDER == Kind.GITHUB",
        "this.PROVIDER.equals(Kind.GITHUB)",
        "Kind.GITHUB.equals(this.PROVIDER)",
    ],
)
def test_java_uppercase_selector_detects_a_constant_on_the_other_operand(
    expression: str,
) -> None:
    content = (
        "class E { boolean select(String selected) { return ("
        + expression
        + ") && selected.isEmpty(); } }"
    )
    policy = Policy(
        checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("PROVIDER",)))
    )
    assert [f.rule for f in _check(content, policy)] == ["architecture.dispatch"]


def test_java_extends_and_implements_share_resolved_parameter_reads() -> None:
    findings = _check("""
interface Contract { int call(int value); }
class Base { int call(int input) { return input; } }
class Example extends Base implements Contract { int call(int unused) { return 1; } }
""")
    assert findings == ()


def test_java_explicit_import_links_peer_fields() -> None:
    sources = (
        Source(
            "domain/Value.java",
            b"package domain; public class Value { public int number; }",
            Language.JAVA,
        ),
        Source(
            "app/Example.java",
            b"package app; import domain.Value; "
            b"class Example { int read(Value value) { return value.number; } }",
            Language.JAVA,
        ),
    )
    assert builtin_registry().analyze_sources(sources, Policy()) == ()


def test_java_third_party_result_requires_ingress_conversion() -> None:
    content = "import vendor.Api; class Example { String run() { return Api.fetch(); } }"
    findings = _check(content, Policy(third_party_modules=("vendor.Api",)))
    assert len(findings) == 1
    assert findings[0].rule == "type.boundary"


def test_java_discovery_and_cli_preserve_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text("{}\n")
    source = tmp_path / "Example.java"
    content = b"class Example { Object value; }"
    source.write_bytes(content)
    assert builtin_registry().language_for(source.name) == Language.JAVA
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.files == 1
    assert any(f.rule == "type.broad" for f in report.findings)
    assert source.read_bytes() == content


def test_java_recovered_syntax_warns_and_keeps_type_findings(
    caplog: pytest.LogCaptureFixture,
) -> None:
    findings = _check("class Example { Object value; void broken( { }")
    assert any(f.rule == "type.broad" for f in findings)
    assert "syntax" in caplog.text.lower()
    assert not any(f.rule.startswith("unused.") for f in findings)


def test_java_cross_file_type_text_uses_declaration_source() -> None:
    declaration = (
        b"package dep;\nimport java.util.List;\npublic class Factory {\n"
        b"    public List<String> items() { return null; }\n}\n"
    )
    offset = declaration.index(b"List<String>")
    caller = (
        b"package app;\nimport dep.Factory;\n//".ljust(offset + 2)
        + "规\n".encode()
        + b"class Use { boolean empty(Factory factory) { return factory.items().isEmpty(); } }"
    )
    sources = (
        Source("dep/Factory.java", declaration, Language.JAVA),
        Source("app/Use.java", caller, Language.JAVA),
    )
    assert builtin_registry().analyze_sources(sources, Policy()) == ()


@pytest.mark.parametrize(
    ("declaration_import", "caller_import", "expected"),
    [
        ("com.google.gson.Gson", "custom.Gson", 1),
        ("custom.Gson", "com.google.gson.Gson", 0),
    ],
)
@pytest.mark.parametrize("include_source", [False, True])
def test_java_cross_file_serializer_uses_declaration_import(
    declaration_import: str, caller_import: str, expected: int, include_source: bool
) -> None:
    declaration = (
        f"package dep;\nimport {declaration_import};\n"
        "public class Factory { public Gson codec() { return null; } }\n"
    )
    caller = (
        f"package app;\nimport dep.Factory;\nimport {caller_import};\n"
        "class Use { void run(Factory factory, Value value) {\n"
        "String encoded = factory.codec().toJson(value); consume(encoded); } "
        "void consume(String text) { System.out.println(text); } }\nclass Value {}\n"
    )
    sources = [
        Source("dep/Factory.java", declaration.encode(), Language.JAVA),
        Source("app/Use.java", caller.encode(), Language.JAVA),
    ]
    if include_source:
        package = declaration_import.rsplit(".", 1)[0]
        gson = (
            f"package {package}; public class Gson {{ "
            "public String toJson(Object v) { return v.toString(); } }"
        )
        sources.append(
            Source(declaration_import.replace(".", "/") + ".java", gson.encode(), Language.JAVA)
        )
    findings = builtin_registry().analyze_sources(tuple(sources), Policy())
    locations = [
        (finding.line, finding.column)
        for finding in findings
        if finding.path == "app/Use.java"
        and finding.rule == "type.broad"
        and "com.google.gson.Gson.toJson" in finding.message
    ]
    assert locations == [(5, 18)] * expected


@pytest.mark.parametrize("step", ["Chain step() { return this; }", ""])
def test_java_deep_chain_completes_analysis(step: str) -> None:
    content = (
        f"class Chain {{ Object marker; {step} void run(Chain start) {{\n"
        + "start"
        + ".step()" * 512
        + "; } }"
    )
    source = Source("Chain.java", content.encode(), Language.JAVA)
    findings = builtin_registry().analyze_sources((source,), Policy())
    assert any(f.rule == "type.broad" and f.line == 1 and "Object" in f.message for f in findings)


def test_java_type_parameter_shadows_linked_serializer_import() -> None:
    caller = (
        b"import com.google.gson.Gson;\n"
        b"interface Encoder { String toJson(Value v); } class Value {}\n"
        b"class Use<Gson extends Encoder> { void run(Gson codec, Value v) {\n"
        b"String encoded = codec.toJson(v); consume(encoded); }\n"
        b"void consume(String text) { System.out.println(text); } }"
    )
    sources = (
        Source("Use.java", caller, Language.JAVA),
        Source(
            "com/google/gson/Gson.java",
            b"package com.google.gson; public class Gson {}",
            Language.JAVA,
        ),
    )
    findings = builtin_registry().analyze_sources(sources, Policy())
    assert not any(f.path == "Use.java" and f.rule == "type.broad" for f in findings)
