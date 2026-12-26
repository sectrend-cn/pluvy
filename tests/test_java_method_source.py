"""Regression evidence for Java JUnit @MethodSource factory recognition."""

import pytest

from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.engine import check
from pluvy.languages.java.plugin import JavaLanguage
from pluvy.languages.java.semantic_syntax import JavaSemanticSyntax
from pluvy.policy.models import Policy
from pluvy.source import Language, Source

_METHOD_SOURCE_IMPORT = "import org.junit.jupiter.params.provider.MethodSource;\n"

_METHOD_SOURCE_WILDCARD_IMPORT = "import org.junit.jupiter.params.provider.*;\n"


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


_JUNIT_METHOD_SOURCE_EXPLICIT = _METHOD_SOURCE_IMPORT + _method_source_class(
    '@MethodSource("cases")'
)

_JUNIT_METHOD_SOURCE_VALUE = _METHOD_SOURCE_IMPORT + _method_source_class(
    '@MethodSource(value = "cases")'
)

_JUNIT_METHOD_SOURCE_QUALIFIED = _method_source_class(
    '@org.junit.jupiter.params.provider.MethodSource("cases")'
)

_JUNIT_METHOD_SOURCE_WILDCARD = _METHOD_SOURCE_WILDCARD_IMPORT + _method_source_class(
    '@MethodSource("cases")'
)

_JUNIT_METHOD_SOURCE_INSTANCE = (
    "import org.junit.jupiter.api.TestInstance;\n"
    + _METHOD_SOURCE_IMPORT
    + "@TestInstance(TestInstance.Lifecycle.PER_CLASS)\n"
    + _method_source_class('@MethodSource("cases")', "")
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


_JUNIT_METHOD_SOURCE_ARRAY = _METHOD_SOURCE_IMPORT + _method_source_array_class(
    '@MethodSource({"casesA", "casesB"})'
)

_JUNIT_METHOD_SOURCE_NAMED_ARRAY = _METHOD_SOURCE_IMPORT + _method_source_array_class(
    '@MethodSource(value = {"casesA", "casesB"})'
)

_JUNIT_METHOD_SOURCE_QUALIFIED_SHADOWED = "import app.MethodSource;\n" + _method_source_class(
    '@org.junit.jupiter.params.provider.MethodSource("cases")'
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

_QUALIFIED_METHOD_SOURCE_WITH_MEMBER_TYPE = _method_source_class(
    '@org.junit.jupiter.params.provider.MethodSource("cases")',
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

_SIBLING_MEMBER_TYPE = _METHOD_SOURCE_IMPORT + _method_source_class(
    '@MethodSource("cases")',
    extra=(
        "\n    static class Sibling {\n        @interface MethodSource { String value(); }\n    }\n"
    ),
)

_STATIC_METHOD_SOURCE_IMPORT = (
    "import static org.junit.jupiter.params.provider.MethodSource.*;\n"
    + _method_source_class('@MethodSource("cases")')
)

_WILDCARD_WITH_STATIC_IMPORT = (
    "import static app.MethodSource.*;\n"
    + _METHOD_SOURCE_WILDCARD_IMPORT
    + _method_source_class('@MethodSource("cases")')
)

_NESTED_METHOD_SOURCE_FACTORY = (
    _METHOD_SOURCE_IMPORT
    + """class E {
    @MethodSource("cases")
    void test(int n) {
        assert n > 0;
    }

    static class Nested {
        private static int[] cases() {
            return new int[]{0};
        }
    }
}
"""
)

_JUNIT_METHOD_SOURCE_SPARE = (
    _METHOD_SOURCE_IMPORT
    + """class E {
    @MethodSource("cases")
    void test(int n) {
        assert n > 0;
    }

    private static int[] cases() {
        return new int[]{0};
    }

    private static int[] spare() {
        return new int[]{1};
    }
}
"""
)

_CUSTOM_METHOD_SOURCE = """class E {
    @MethodSource("cases")
    void test(int n) {
        assert n > 0;
    }

    private static int[] cases() {
        return new int[]{0};
    }
}
"""

_EXTERNAL_METHOD_SOURCE = (
    _METHOD_SOURCE_IMPORT
    + """class E {
    @MethodSource("Other#cases")
    void test(int n) {
        assert n > 0;
    }

    private static int[] cases() {
        return new int[]{0};
    }
}
"""
)

_CONCATENATED_METHOD_SOURCE = (
    _METHOD_SOURCE_IMPORT
    + """class E {
    @MethodSource("case" + "s")
    void test(int n) {
        assert n > 0;
    }

    private static int[] cases() {
        return new int[]{0};
    }
}
"""
)

_ESCAPED_METHOD_SOURCE = _METHOD_SOURCE_IMPORT + _method_source_class(
    '@MethodSource("cases\\u0032")',
    extra="\n    private static int[] cases2() {\n        return new int[]{1};\n    }\n",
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


@pytest.mark.parametrize(
    "content",
    [
        _JUNIT_METHOD_SOURCE_EXPLICIT,
        _JUNIT_METHOD_SOURCE_VALUE,
        _JUNIT_METHOD_SOURCE_QUALIFIED,
        _JUNIT_METHOD_SOURCE_QUALIFIED_SHADOWED,
        _JUNIT_METHOD_SOURCE_WILDCARD,
        _WILDCARD_WITH_STATIC_IMPORT,
        _JUNIT_METHOD_SOURCE_INSTANCE,
        _JUNIT_METHOD_SOURCE_ARRAY,
        _JUNIT_METHOD_SOURCE_NAMED_ARRAY,
        _QUALIFIED_METHOD_SOURCE_WITH_MEMBER_TYPE,
        _SIBLING_MEMBER_TYPE,
        _JUNIT_METHOD_SOURCE_SPACED_IMPORT,
        _JUNIT_METHOD_SOURCE_COMMENTED_QUALIFIED,
        _JUNIT_METHOD_SOURCE_SPACED_WILDCARD,
        _WILDCARD_WITH_STATIC_OTHER_IMPORT,
    ],
    ids=[
        "explicit",
        "value",
        "qualified",
        "qualified-import-shadow",
        "wildcard",
        "wildcard-static-import",
        "instance",
        "array",
        "named-array",
        "qualified-with-member-type",
        "sibling-member-type",
        "spaced-import",
        "commented-qualified",
        "spaced-wildcard",
        "wildcard-static-other-import",
    ],
)
def test_java_junit_method_source_keeps_private_factories_used(content: str) -> None:
    assert check(Source("E.java", content.encode(), Language.JAVA), Policy()) == ()


@pytest.mark.parametrize(
    ("content", "line", "column", "name"),
    [
        pytest.param(_JUNIT_METHOD_SOURCE_SPARE, 12, 26, "spare", id="unreferenced-sibling"),
        pytest.param(_CUSTOM_METHOD_SOURCE, 7, 26, "cases", id="non-junit-annotation"),
        pytest.param(_EXTERNAL_METHOD_SOURCE, 8, 26, "cases", id="external-factory"),
        pytest.param(_CONCATENATED_METHOD_SOURCE, 8, 26, "cases", id="concatenation"),
        pytest.param(_STATIC_METHOD_SOURCE_IMPORT, 8, 26, "cases", id="static-import-not-evidence"),
        pytest.param(
            _WILDCARD_SHADOWED_BY_IMPORT, 9, 26, "cases", id="wildcard-explicit-import-shadow"
        ),
        pytest.param(
            _WILDCARD_SHADOWED_BY_TYPE, 9, 26, "cases", id="wildcard-type-declaration-shadow"
        ),
        pytest.param(
            _MEMBER_ANNOTATION_SHADOW, 8, 26, "cases", id="member-type-declaration-shadow"
        ),
        pytest.param(
            _ENCLOSING_MEMBER_TYPE_SHADOW, 10, 30, "cases", id="enclosing-member-type-shadow"
        ),
        pytest.param(_ENUM_MEMBER_TYPE_SHADOW, 7, 26, "cases", id="enum-member-type-shadow"),
        pytest.param(_ENUM_CONSTANT_SHADOW, 6, 23, "cases", id="enum-constant-member-type-shadow"),
        pytest.param(_NESTED_METHOD_SOURCE_FACTORY, 9, 30, "cases", id="nested-class-factory"),
        pytest.param(
            _STATIC_METHOD_SOURCE_TYPE_SHADOW, 7, 26, "cases", id="static-type-import-shadow"
        ),
        pytest.param(
            _WILDCARD_SHADOWED_BY_SPACED_IMPORT, 9, 26, "cases", id="spaced-import-shadow"
        ),
        pytest.param(
            _STATIC_WILDCARD_WITHOUT_JUNIT_IMPORT,
            8,
            26,
            "cases",
            id="static-wildcard-not-evidence",
        ),
    ],
)
def test_java_unresolved_method_source_factories_remain_unused(
    content: str, line: int, column: int, name: str
) -> None:
    findings = check(Source("E.java", content.encode(), Language.JAVA), Policy())
    assert [(f.rule, f.line, f.column, f.severity) for f in findings] == [
        ("unused.function", line, column, "error")
    ]
    assert f"'{name}'" in findings[0].message


def test_java_escaped_method_source_literal_keeps_factories_reported() -> None:
    findings = check(Source("E.java", _ESCAPED_METHOD_SOURCE.encode(), Language.JAVA), Policy())
    assert [(f.rule, f.line, f.column, f.severity) for f in findings] == [
        ("unused.function", 8, 26, "error"),
        ("unused.function", 12, 26, "error"),
    ]
    assert "'cases'" in findings[0].message
    assert "'cases2'" in findings[1].message


@pytest.mark.parametrize(
    "annotation",
    [
        pytest.param("@MethodSource", id="marker"),
        pytest.param("@MethodSource()", id="empty-arguments"),
    ],
)
def test_java_default_method_source_same_name_factory_is_not_reported(annotation: str) -> None:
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


def _default_method_source_with_spare(annotation: str) -> str:
    return (
        _METHOD_SOURCE_IMPORT
        + "class E {\n"
        + f"    {annotation}\n"
        + "    void test() {}\n\n"
        + "    private static int[] spare() {\n"
        + "        return new int[]{0};\n"
        + "    }\n"
        + "}\n"
    )


@pytest.mark.parametrize(
    "annotation",
    [
        pytest.param("@MethodSource", id="marker"),
        pytest.param("@MethodSource()", id="empty-arguments"),
    ],
)
def test_java_default_method_source_records_same_name_factory(annotation: str) -> None:
    parser = JavaLanguage().parser
    source = Source("E.java", _default_method_source_with_spare(annotation).encode(), Language.JAVA)
    session = AnalysisSession(Policy())
    session.prepare((source,), {Language.JAVA: SemanticBinding(parser, JavaSemanticSyntax())})
    syntax = session.context(source, parser).require_index().syntax
    assert isinstance(syntax, JavaSemanticSyntax)
    collected = {
        name
        for table in syntax._method_source_tables.values()
        for names in table.values()
        for name in names
    }
    assert len(syntax._method_source_tables) == 1
    assert collected == {"test"}


def test_java_method_source_tables_are_isolated_between_sessions() -> None:
    parser = JavaLanguage().parser
    composed = JavaSemanticSyntax()
    source = Source("E.java", _JUNIT_METHOD_SOURCE_EXPLICIT.encode(), Language.JAVA)
    bindings = {Language.JAVA: SemanticBinding(parser, composed)}
    first = AnalysisSession(Policy())
    first.prepare((source,), bindings)
    second = AnalysisSession(Policy())
    second.prepare((source,), bindings)
    first_syntax = first.context(source, parser).require_index().syntax
    second_syntax = second.context(source, parser).require_index().syntax
    assert isinstance(first_syntax, JavaSemanticSyntax)
    assert isinstance(second_syntax, JavaSemanticSyntax)
    assert first_syntax is not composed
    assert second_syntax is not composed
    assert first_syntax is not second_syntax
    assert composed._method_source_tables == {}
    assert len(first_syntax._method_source_tables) == 1
    assert len(second_syntax._method_source_tables) == 1
    assert first_syntax._method_source_tables is not second_syntax._method_source_tables
