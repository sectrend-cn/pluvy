"""Regression evidence for declaration-driven Java annotation sibling method references."""

import pytest

from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.engine import check
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    ExternalProfile,
    ExternalSemanticsOptions,
    SiblingMethodReference,
)
from pluvy.external_semantics.selection import DeclarationKey
from pluvy.languages.java.plugin import JavaLanguage
from pluvy.languages.java.semantic_syntax import JavaSemanticSyntax
from pluvy.policy.models import Policy
from pluvy.policy.validation import external_semantics_warnings
from pluvy.source import Language, Source

_METHOD_SOURCE_IMPORT = "import org.junit.jupiter.params.provider.MethodSource;\n"
_METHOD_SOURCE_WILDCARD_IMPORT = "import org.junit.jupiter.params.provider.*;\n"
_CUSTOM_DECLARATION_KEY: DeclarationKey = ("external_semantics/custom.json", "custom", 0)


def _method_source_class(annotation: str, modifier: str = "static ", extra: str = "") -> str:
    return (
        "class E {\n"
        f"    {annotation}\n"
        "    void test(int n) {\n"
        "        assert n > 0;\n"
        "    }\n\n"
        f"    private {modifier}int[] cases() {{\n"
        "        return new int[]{0};\n"
        "    }\n" + extra + "}\n"
    )


def _method_source_array_class(annotation: str) -> str:
    return (
        "class E {\n"
        f"    {annotation}\n"
        "    void test(int n) {\n"
        "        assert n > 0;\n"
        "    }\n\n"
        "    private static int[] casesA() {\n"
        "        return new int[]{0};\n"
        "    }\n\n"
        "    private static int[] casesB() {\n"
        "        return new int[]{1};\n"
        "    }\n"
        "}\n"
    )


_JUNIT_METHOD_SOURCE_EXPLICIT = _METHOD_SOURCE_IMPORT + _method_source_class(
    '@MethodSource("cases")'
)
_JUNIT_METHOD_SOURCE_VALUE = _METHOD_SOURCE_IMPORT + _method_source_class(
    '@MethodSource(value = "cases")'
)
_JUNIT_METHOD_SOURCE_QUALIFIED = _method_source_class(
    '@org.junit.jupiter.params.provider.MethodSource("cases")'
)
_JUNIT_METHOD_SOURCE_QUALIFIED_SHADOWED = "import app.MethodSource;\n" + _method_source_class(
    '@org.junit.jupiter.params.provider.MethodSource("cases")'
)
_JUNIT_METHOD_SOURCE_WILDCARD = _METHOD_SOURCE_WILDCARD_IMPORT + _method_source_class(
    '@MethodSource("cases")'
)
_WILDCARD_WITH_STATIC_IMPORT = (
    "import static org.junit.jupiter.params.provider.MethodSource.*;\n"
    + _METHOD_SOURCE_WILDCARD_IMPORT
    + _method_source_class('@MethodSource("cases")')
)
_JUNIT_METHOD_SOURCE_INSTANCE = (
    "import org.junit.jupiter.api.TestInstance;\n"
    + _METHOD_SOURCE_IMPORT
    + "@TestInstance(TestInstance.Lifecycle.PER_CLASS)\n"
    + _method_source_class('@MethodSource("cases")', "")
)
_JUNIT_METHOD_SOURCE_ARRAY = _METHOD_SOURCE_IMPORT + _method_source_array_class(
    '@MethodSource({"casesA", "casesB"})'
)
_JUNIT_METHOD_SOURCE_NAMED_ARRAY = _METHOD_SOURCE_IMPORT + _method_source_array_class(
    '@MethodSource(value = {"casesA", "casesB"})'
)
_QUALIFIED_METHOD_SOURCE_WITH_MEMBER_TYPE = _method_source_class(
    '@org.junit.jupiter.params.provider.MethodSource("cases")',
    extra="\n    @interface MethodSource { String value(); }\n",
)
_SIBLING_MEMBER_TYPE = _METHOD_SOURCE_IMPORT + _method_source_class(
    '@MethodSource("cases")',
    extra=(
        "\n    static class Sibling {\n        @interface MethodSource { String value(); }\n    }\n"
    ),
)
_JUNIT_METHOD_SOURCE_SPACED_IMPORT = (
    "import org.junit.jupiter.params.provider. MethodSource;\n"
    + _method_source_class('@MethodSource("cases")')
)
_JUNIT_METHOD_SOURCE_COMMENTED_QUALIFIED = _method_source_class(
    '@org.junit.jupiter.params.provider./*c*/MethodSource("cases")'
)
_JUNIT_METHOD_SOURCE_SPACED_WILDCARD = (
    "import org.junit.jupiter.params.provider. *;\n"
    + _method_source_class('@MethodSource("cases")')
)
_WILDCARD_WITH_STATIC_OTHER_IMPORT = (
    "import static app.Tags.Other;\n"
    + _METHOD_SOURCE_WILDCARD_IMPORT
    + _method_source_class('@MethodSource("cases")')
)

_JUNIT_METHOD_SOURCE_SPARE = _METHOD_SOURCE_IMPORT + (
    "class E {\n"
    '    @MethodSource("cases")\n'
    "    void test(int n) {\n"
    "        assert n > 0;\n"
    "    }\n\n"
    "    private static int[] cases() {\n"
    "        return new int[]{0};\n"
    "    }\n\n"
    "    private static int[] spare() {\n"
    "        return new int[]{1};\n"
    "    }\n"
    "}\n"
)
_CUSTOM_METHOD_SOURCE = (
    "class E {\n"
    '    @MethodSource("cases")\n'
    "    void test(int n) {\n"
    "        assert n > 0;\n"
    "    }\n\n"
    "    private static int[] cases() {\n"
    "        return new int[]{0};\n"
    "    }\n"
    "}\n"
)
_EXTERNAL_METHOD_SOURCE = _METHOD_SOURCE_IMPORT + (
    "class E {\n"
    '    @MethodSource("Other#cases")\n'
    "    void test(int n) {\n"
    "        assert n > 0;\n"
    "    }\n\n"
    "    private static int[] cases() {\n"
    "        return new int[]{0};\n"
    "    }\n"
    "}\n"
)
_CONCATENATED_METHOD_SOURCE = _METHOD_SOURCE_IMPORT + (
    "class E {\n"
    '    @MethodSource("case" + "s")\n'
    "    void test(int n) {\n"
    "        assert n > 0;\n"
    "    }\n\n"
    "    private static int[] cases() {\n"
    "        return new int[]{0};\n"
    "    }\n"
    "}\n"
)
_ESCAPED_METHOD_SOURCE = _METHOD_SOURCE_IMPORT + _method_source_class(
    '@MethodSource("cases\\u0032")',
    extra="\n    private static int[] cases2() {\n        return new int[]{1};\n    }\n",
)
_STATIC_METHOD_SOURCE_IMPORT = (
    "import static org.junit.jupiter.params.provider.MethodSource.*;\n"
    + _method_source_class('@MethodSource("cases")')
)
_WILDCARD_SHADOWED_BY_IMPORT = (
    "import app.MethodSource;\n"
    + _METHOD_SOURCE_WILDCARD_IMPORT
    + _method_source_class('@MethodSource("cases")')
)
_WILDCARD_SHADOWED_BY_TYPE = (
    _METHOD_SOURCE_WILDCARD_IMPORT
    + "@interface MethodSource { String value(); }\n"
    + _method_source_class('@MethodSource("cases")')
)
_MEMBER_ANNOTATION_SHADOW = _METHOD_SOURCE_WILDCARD_IMPORT + _method_source_class(
    '@MethodSource("cases")',
    extra="\n    @interface MethodSource { String value(); }\n",
)
_ENCLOSING_MEMBER_TYPE_SHADOW = (
    _METHOD_SOURCE_WILDCARD_IMPORT
    + """class E {
    @interface MethodSource { String value(); }
    static class Inner {
        @MethodSource("cases")
        void test(int n) {
            assert n > 0;
        }

        private static int[] cases() {
            return new int[]{0};
        }
    }
}
"""
)
_ENUM_MEMBER_TYPE_SHADOW = (
    _METHOD_SOURCE_WILDCARD_IMPORT
    + """enum E {
    ONE;
    @interface MethodSource { String value(); }
    @MethodSource("cases")
    void test(int n) { assert n > 0; }
    private static int[] cases() { return new int[]{0}; }
}
"""
)
_ENUM_CONSTANT_SHADOW = (
    _METHOD_SOURCE_WILDCARD_IMPORT
    + """enum E {
    ONE {
        @MethodSource("cases")
        void test() { assert true; }
        private int[] cases() { return new int[]{0}; }
    };
    @interface MethodSource { String value(); }
}
"""
)
_NESTED_METHOD_SOURCE_FACTORY = _METHOD_SOURCE_IMPORT + (
    "class E {\n"
    '    @MethodSource("cases")\n'
    "    void test(int n) {\n"
    "        assert n > 0;\n"
    "    }\n\n"
    "    static class Nested {\n"
    "        private static int[] cases() {\n"
    "            return new int[]{0};\n"
    "        }\n"
    "    }\n"
    "}\n"
)
_STATIC_METHOD_SOURCE_TYPE_SHADOW = """package app;
import static app.Tags.MethodSource;
import org.junit.jupiter.params.provider.*;
class Tags { public @interface MethodSource { String value(); } }
class CTest {
    @MethodSource("cases") void helper() {}
    private static int[] cases() { return new int[] {1}; }
}
"""
_WILDCARD_SHADOWED_BY_SPACED_IMPORT = (
    "import app.Tags. MethodSource;\n"
    + _METHOD_SOURCE_WILDCARD_IMPORT
    + _method_source_class('@MethodSource("cases")')
)
_STATIC_WILDCARD_WITHOUT_JUNIT_IMPORT = "import static app.Tags.*;\n" + _method_source_class(
    '@MethodSource("cases")'
)

_POSITIVE_CASES = [
    pytest.param(_JUNIT_METHOD_SOURCE_EXPLICIT, id="explicit"),
    pytest.param(_JUNIT_METHOD_SOURCE_VALUE, id="value"),
    pytest.param(_JUNIT_METHOD_SOURCE_QUALIFIED, id="qualified"),
    pytest.param(_JUNIT_METHOD_SOURCE_QUALIFIED_SHADOWED, id="qualified-import-shadow"),
    pytest.param(_JUNIT_METHOD_SOURCE_WILDCARD, id="wildcard"),
    pytest.param(_WILDCARD_WITH_STATIC_IMPORT, id="wildcard-static-import"),
    pytest.param(_JUNIT_METHOD_SOURCE_INSTANCE, id="instance"),
    pytest.param(_JUNIT_METHOD_SOURCE_ARRAY, id="array"),
    pytest.param(_JUNIT_METHOD_SOURCE_NAMED_ARRAY, id="named-array"),
    pytest.param(_QUALIFIED_METHOD_SOURCE_WITH_MEMBER_TYPE, id="qualified-with-member-type"),
    pytest.param(_SIBLING_MEMBER_TYPE, id="sibling-member-type"),
    pytest.param(_JUNIT_METHOD_SOURCE_SPACED_IMPORT, id="spaced-import"),
    pytest.param(_JUNIT_METHOD_SOURCE_COMMENTED_QUALIFIED, id="commented-qualified"),
    pytest.param(_JUNIT_METHOD_SOURCE_SPACED_WILDCARD, id="spaced-wildcard"),
    pytest.param(_WILDCARD_WITH_STATIC_OTHER_IMPORT, id="wildcard-static-other-import"),
]

_NEGATIVE_CASES = [
    pytest.param(_JUNIT_METHOD_SOURCE_SPARE, 12, 26, "spare", id="unreferenced-sibling"),
    pytest.param(_CUSTOM_METHOD_SOURCE, 7, 26, "cases", id="non-junit-annotation"),
    pytest.param(_EXTERNAL_METHOD_SOURCE, 8, 26, "cases", id="external-factory"),
    pytest.param(_CONCATENATED_METHOD_SOURCE, 8, 26, "cases", id="concatenation"),
    pytest.param(_STATIC_METHOD_SOURCE_IMPORT, 8, 26, "cases", id="static-import-not-evidence"),
    pytest.param(
        _WILDCARD_SHADOWED_BY_IMPORT, 9, 26, "cases", id="wildcard-explicit-import-shadow"
    ),
    pytest.param(_WILDCARD_SHADOWED_BY_TYPE, 9, 26, "cases", id="wildcard-type-declaration-shadow"),
    pytest.param(_MEMBER_ANNOTATION_SHADOW, 8, 26, "cases", id="member-type-declaration-shadow"),
    pytest.param(_ENCLOSING_MEMBER_TYPE_SHADOW, 10, 30, "cases", id="enclosing-member-type-shadow"),
    pytest.param(_ENUM_MEMBER_TYPE_SHADOW, 7, 26, "cases", id="enum-member-type-shadow"),
    pytest.param(_ENUM_CONSTANT_SHADOW, 6, 23, "cases", id="enum-constant-member-type-shadow"),
    pytest.param(_NESTED_METHOD_SOURCE_FACTORY, 9, 30, "cases", id="nested-class-factory"),
    pytest.param(_STATIC_METHOD_SOURCE_TYPE_SHADOW, 7, 26, "cases", id="static-type-import-shadow"),
    pytest.param(_WILDCARD_SHADOWED_BY_SPACED_IMPORT, 9, 26, "cases", id="spaced-import-shadow"),
    pytest.param(
        _STATIC_WILDCARD_WITHOUT_JUNIT_IMPORT,
        8,
        26,
        "cases",
        id="static-wildcard-not-evidence",
    ),
]


@pytest.mark.parametrize("content", _POSITIVE_CASES)
def test_java_annotation_references_keep_private_factories_used(content: str) -> None:
    assert check(Source("E.java", content.encode(), Language.JAVA), Policy()) == ()


@pytest.mark.parametrize(("content", "line", "column", "name"), _NEGATIVE_CASES)
def test_java_unresolved_annotation_references_remain_unused(
    content: str, line: int, column: int, name: str
) -> None:
    findings = check(Source("E.java", content.encode(), Language.JAVA), Policy())
    assert [(f.rule, f.line, f.column, f.severity) for f in findings] == [
        ("unused.function", line, column, "error")
    ]
    assert f"'{name}'" in findings[0].message


def test_java_escaped_annotation_literal_keeps_factories_reported() -> None:
    findings = check(Source("E.java", _ESCAPED_METHOD_SOURCE.encode(), Language.JAVA), Policy())
    assert [(f.rule, f.line, f.column, f.severity) for f in findings] == [
        ("unused.function", 8, 26, "error"),
        ("unused.function", 12, 26, "error"),
    ]
    assert "'cases'" in findings[0].message
    assert "'cases2'" in findings[1].message


_DEFAULT_NAME_ANNOTATIONS = [
    pytest.param("@MethodSource", id="marker"),
    pytest.param("@MethodSource()", id="empty-arguments"),
    pytest.param("@MethodSource(/* comment */)", id="commented-arguments"),
    pytest.param("@MethodSource(// comment\n    )", id="line-commented-arguments"),
]


@pytest.mark.parametrize("annotation", _DEFAULT_NAME_ANNOTATIONS)
def test_java_default_annotation_reference_uses_annotated_method_name(annotation: str) -> None:
    content = (
        _METHOD_SOURCE_IMPORT
        + "class E {\n"
        + f"    {annotation}\n"
        + "    void test(int n) {\n"
        + "        assert n > 0;\n"
        + "    }\n\n"
        + "    private static int[] test() {\n"
        + "        return new int[]{0};\n"
        + "    }\n"
        + "}\n"
    )
    assert check(Source("E.java", content.encode(), Language.JAVA), Policy()) == ()


@pytest.mark.parametrize("annotation", _DEFAULT_NAME_ANNOTATIONS)
def test_java_default_annotation_reference_records_same_name_factory(
    annotation: str,
) -> None:
    parser = JavaLanguage().parser
    content = (
        _METHOD_SOURCE_IMPORT
        + "class E {\n"
        + f"    {annotation}\n"
        + "    void test() {}\n\n"
        + "    private static int[] test(int n) {\n"
        + "        return new int[]{n};\n"
        + "    }\n"
        + "}\n"
    )
    source = Source("E.java", content.encode(), Language.JAVA)
    session = AnalysisSession(Policy())
    session.prepare((source,), {Language.JAVA: SemanticBinding(parser, JavaSemanticSyntax())})
    syntax = session.context(source, parser).require_index().syntax
    assert isinstance(syntax, JavaSemanticSyntax)
    collected = {
        name
        for table in syntax._annotation_references._referenced_methods.values()
        for name in table
    }
    assert collected == {"test"}


def _custom_policy(
    argument: str = "value",
    default_to_annotated_name: bool = False,
    *,
    annotation: str = "example.Factory",
    origin: str | None = None,
) -> Policy:
    profile = ExternalProfile(
        schema_version=1,
        id="custom",
        languages=("java",),
        declarations=(
            SiblingMethodReference(
                annotation=annotation,
                argument=argument,
                default_to_annotated_name=default_to_annotated_name,
            ),
        ),
    )
    return Policy(
        external_semantics=ExternalSemanticsOptions(
            disable_builtin_profiles=("junit5",),
            profiles=(ConfiguredExternalProfile(profile=profile, origin=origin),),
        )
    )


def _matched_declarations(policy: Policy, content: str) -> frozenset[DeclarationKey]:
    source = Source("E.java", content.encode(), Language.JAVA)
    session = AnalysisSession(policy)
    parser = JavaLanguage().parser
    session.prepare((source,), {Language.JAVA: SemanticBinding(parser, JavaSemanticSyntax())})
    return session.external_semantic_usage.matched()


def test_custom_declaration_argument_and_array_references_are_honored() -> None:
    content = """import example.Factory;
class E {
    @Factory(names = {"casesA", "casesB"})
    void test() {}

    private static int[] casesA() { return new int[]{0}; }

    private static int[] casesB() { return new int[]{1}; }
}
"""
    policy = _custom_policy(argument="names")
    assert check(Source("E.java", content.encode(), Language.JAVA), policy) == ()


def test_custom_declaration_rejects_wrong_argument_key() -> None:
    wrong_key = """import example.Factory;
class E {
    @Factory(value = "cases")
    void test() {}

    private static int[] cases() { return new int[]{0}; }
}
"""
    policy = _custom_policy(argument="names")
    wrong = check(Source("E.java", wrong_key.encode(), Language.JAVA), policy)
    assert [(f.rule, f.line) for f in wrong] == [("unused.function", 6)]


@pytest.mark.parametrize(
    "annotation",
    [
        pytest.param('@Factory("cases")', id="positional-string"),
        pytest.param('@Factory({"cases"})', id="positional-array"),
    ],
)
def test_custom_declaration_non_value_argument_rejects_positional_shorthand(
    annotation: str,
) -> None:
    content = (
        "import example.Factory;\n"
        "class E {\n"
        f"    {annotation}\n"
        "    void test() {}\n\n"
        "    private static int[] cases() { return new int[]{0}; }\n"
        "}\n"
    )
    policy = _custom_policy(argument="names", origin="external_semantics/custom.json")
    findings = check(Source("E.java", content.encode(), Language.JAVA), policy)
    assert [(f.rule, f.line, f.severity) for f in findings] == [("unused.function", 6, "error")]
    assert _matched_declarations(policy, content) == frozenset()


def test_custom_declaration_default_to_annotated_name_flag_controls_marker_names() -> None:
    content = """import example.Factory;
class E {
    @Factory
    void test() {}

    @Factory()
    void other() {}

    private static int[] test(int n) { return new int[]{n}; }

    private static int[] other(int n) { return new int[]{n}; }
}
"""
    assert _recorded_annotation_names(_custom_policy(argument="names"), content) == set()
    assert _recorded_annotation_names(
        _custom_policy(argument="names", default_to_annotated_name=True), content
    ) == {"test", "other"}


_LIVENESS_CASES = [
    pytest.param(
        "import example.Factory;\n"
        "class E {\n"
        '    @Factory("cases")\n'
        "    void test() {}\n\n"
        "    @Deprecated\n"
        "    private static int[] spare() { return new int[]{1}; }\n\n"
        "    static int[] cases() { return new int[]{0}; }\n"
        "}\n",
        id="non-private-factory",
    ),
    pytest.param(
        "import example.Factory;\n"
        "class E {\n"
        '    @Factory("cases")\n'
        "    void test() {}\n\n"
        "    @Deprecated\n"
        "    private static int[] cases() { return new int[]{0}; }\n"
        "}\n",
        id="annotated-private-factory",
    ),
    pytest.param(
        "import example.Factory;\n"
        "class E {\n"
        '    @Factory("cases")\n'
        "    void test() {}\n\n"
        "    private static int[] cases() { return new int[]{0}; }\n"
        "    private static int[] cases(int n) { return new int[]{n}; }\n"
        "}\n",
        id="overloaded-factory",
    ),
    pytest.param(
        "import example.Factory;\n"
        "class E {\n"
        '    @Factory("cases")\n'
        "    void test() {}\n\n"
        "    static int[] cases() { return new int[]{0}; }\n"
        "}\n",
        id="no-private-methods",
    ),
]


@pytest.mark.parametrize("content", _LIVENESS_CASES)
def test_java_external_semantic_liveness_records_resolved_annotations(content: str) -> None:
    policy = _custom_policy(origin="external_semantics/custom.json")
    assert check(Source("E.java", content.encode(), Language.JAVA), policy) == ()
    matched = _matched_declarations(policy, content)
    assert matched == frozenset({_CUSTOM_DECLARATION_KEY})
    assert external_semantics_warnings(policy, matched) == ()


def test_java_commented_default_annotation_records_liveness_match() -> None:
    content = (
        "import example.Factory;\n"
        "class E {\n"
        "    @Factory(/* comment */)\n"
        "    void test() {}\n\n"
        "    private static int[] test(int n) { return new int[]{n}; }\n"
        "}\n"
    )
    policy = _custom_policy(
        default_to_annotated_name=True,
        origin="external_semantics/custom.json",
    )
    assert check(Source("E.java", content.encode(), Language.JAVA), policy) == ()
    matched = _matched_declarations(policy, content)
    assert matched == frozenset({_CUSTOM_DECLARATION_KEY})
    assert _recorded_annotation_names(policy, content) == {"test"}


def test_java_default_annotation_with_same_name_sibling_records_liveness_match() -> None:
    content = (
        "import example.Factory;\n"
        "class E {\n"
        "    @Factory\n"
        "    void run(int n) { assert n > 0; }\n\n"
        "    private static int[] run(int n, int extra) { return new int[]{n, extra}; }\n"
        "}\n"
    )
    policy = _custom_policy(
        default_to_annotated_name=True,
        origin="external_semantics/custom.json",
    )
    assert check(Source("E.java", content.encode(), Language.JAVA), policy) == ()
    matched = _matched_declarations(policy, content)
    assert matched == frozenset({_CUSTOM_DECLARATION_KEY})
    assert external_semantics_warnings(policy, matched) == ()
    assert _recorded_annotation_names(policy, content) == {"run"}


def test_java_default_annotation_without_same_name_sibling_records_no_liveness_match() -> None:
    content = (
        "import example.Factory;\n"
        "class E {\n"
        "    @Factory\n"
        "    void run(int n) { assert n > 0; }\n"
        "}\n"
    )
    policy = _custom_policy(
        default_to_annotated_name=True,
        origin="external_semantics/custom.json",
    )
    assert check(Source("E.java", content.encode(), Language.JAVA), policy) == ()
    matched = _matched_declarations(policy, content)
    assert matched == frozenset()
    warnings = external_semantics_warnings(policy, matched)
    assert [(w.rule, w.path, w.line, w.column) for w in warnings] == [
        ("policy.external_semantics", "external_semantics/custom.json", 1, 1)
    ]
    assert _recorded_annotation_names(policy, content) == set()


def test_java_explicit_self_annotation_reference_records_no_liveness_match() -> None:
    content = (
        "import example.Factory;\n"
        "class E {\n"
        '    @Factory("run")\n'
        "    void run(int n) { assert n > 0; }\n"
        "}\n"
    )
    policy = _custom_policy(origin="external_semantics/custom.json")
    assert check(Source("E.java", content.encode(), Language.JAVA), policy) == ()
    matched = _matched_declarations(policy, content)
    assert matched == frozenset()
    warnings = external_semantics_warnings(policy, matched)
    assert [(w.rule, w.path, w.line, w.column) for w in warnings] == [
        ("policy.external_semantics", "external_semantics/custom.json", 1, 1)
    ]
    assert _recorded_annotation_names(policy, content) == set()


def test_java_missing_sibling_target_records_no_liveness_match() -> None:
    content = (
        "import example.Factory;\n"
        "class E {\n"
        '    @Factory("missing")\n'
        "    void test() {}\n\n"
        "    private static int[] cases() { return new int[]{0}; }\n"
        "}\n"
    )
    policy = _custom_policy(origin="external_semantics/custom.json")
    findings = check(Source("E.java", content.encode(), Language.JAVA), policy)
    assert [(f.rule, f.line, f.severity) for f in findings] == [("unused.function", 6, "error")]
    assert "'cases'" in findings[0].message
    matched = _matched_declarations(policy, content)
    assert matched == frozenset()
    assert len(external_semantics_warnings(policy, matched)) == 1


@pytest.mark.parametrize(
    "imports",
    [
        pytest.param(
            "import app.Tags.Factory;\nimport static app.Tags.Factory;\n",
            id="single-type-then-static",
        ),
        pytest.param(
            "import static app.Tags.Factory;\nimport app.Tags.Factory;\n",
            id="static-then-single-type",
        ),
    ],
)
def test_single_type_import_takes_precedence_over_same_type_static_import(
    imports: str,
) -> None:
    content = (
        imports + "class E {\n"
        '    @Factory("cases")\n'
        "    void test() {}\n\n"
        "    private static int[] cases() { return new int[]{0}; }\n"
        "}\n"
    )
    policy = _custom_policy(
        annotation="app.Tags.Factory",
        origin="external_semantics/custom.json",
    )
    assert check(Source("E.java", content.encode(), Language.JAVA), policy) == ()
    assert _matched_declarations(policy, content) == frozenset({_CUSTOM_DECLARATION_KEY})


def test_wildcard_import_still_shadowed_by_static_import_of_different_type() -> None:
    content = (
        "import app.Tags.*;\n"
        "import static app.Other.Factory;\n"
        "class E {\n"
        '    @Factory("cases")\n'
        "    void test() {}\n\n"
        "    private static int[] cases() { return new int[]{0}; }\n"
        "}\n"
    )
    policy = _custom_policy(
        annotation="app.Tags.Factory",
        origin="external_semantics/custom.json",
    )
    findings = check(Source("E.java", content.encode(), Language.JAVA), policy)
    assert [(f.rule, f.line, f.severity) for f in findings] == [("unused.function", 7, "error")]
    assert "'cases'" in findings[0].message
    assert _matched_declarations(policy, content) == frozenset()


def _recorded_annotation_names(policy: Policy, content: str) -> set[str]:
    parser = JavaLanguage().parser
    source = Source("E.java", content.encode(), Language.JAVA)
    session = AnalysisSession(policy)
    session.prepare((source,), {Language.JAVA: SemanticBinding(parser, JavaSemanticSyntax())})
    syntax = session.context(source, parser).require_index().syntax
    assert isinstance(syntax, JavaSemanticSyntax)
    return {
        name
        for table in syntax._annotation_references._referenced_methods.values()
        for name in table
    }


def test_java_annotation_reference_tables_are_isolated_between_sessions() -> None:
    parser = JavaLanguage().parser
    composed = JavaSemanticSyntax()
    source = Source("E.java", _JUNIT_METHOD_SOURCE_EXPLICIT.encode(), Language.JAVA)
    bindings = {Language.JAVA: SemanticBinding(parser, composed)}
    first = AnalysisSession(Policy())
    first.prepare((source,), bindings)
    second = AnalysisSession(
        Policy(external_semantics=ExternalSemanticsOptions(disable_builtin_profiles=("junit5",)))
    )
    second.prepare((source,), bindings)
    first_syntax = first.context(source, parser).require_index().syntax
    second_syntax = second.context(source, parser).require_index().syntax
    assert isinstance(first_syntax, JavaSemanticSyntax)
    assert isinstance(second_syntax, JavaSemanticSyntax)
    assert first_syntax is not composed
    assert second_syntax is not composed
    assert first_syntax is not second_syntax
    assert composed._annotation_references._referenced_methods == {}
    assert len(first_syntax._annotation_references._referenced_methods) == 1
    assert (
        first_syntax._annotation_references._referenced_methods
        is not second_syntax._annotation_references._referenced_methods
    )
    assert check(source, Policy()) == ()
    assert [
        finding.rule
        for finding in check(
            source,
            Policy(
                external_semantics=ExternalSemanticsOptions(disable_builtin_profiles=("junit5",))
            ),
        )
    ] == ["unused.function"]
