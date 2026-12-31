"""Verify declared test frameworks, Java annotation evidence and Rust attribute paths."""

from dataclasses import dataclass

import pytest

from pluvy.analysis.session import AnalysisSession
from pluvy.diagnostics import Finding
from pluvy.external_semantics.declarations import (
    AnnotationSuppression,
    ConfiguredExternalProfile,
    ExternalDeclaration,
    ExternalProfile,
    ExternalSemanticsOptions,
    SiblingMethodReference,
)
from pluvy.external_semantics.declarations import (
    TestAnnotation as _TestAnnotation,
)
from pluvy.external_semantics.declarations import (
    TestAttribute as _TestAttribute,
)
from pluvy.external_semantics.declarations import (
    TestCallDeclaration as _TestCallDeclaration,
)
from pluvy.external_semantics.declarations import (
    TestDecoratorExclusion as _TestDecoratorExclusion,
)
from pluvy.external_semantics.selection import DeclarationKey
from pluvy.plugins.builtins import builtin_languages, builtin_registry
from pluvy.plugins.test_bindings import builtin_test_bindings
from pluvy.policy.models import Policy
from pluvy.source import Language, Source

_ORIGIN = "external_semantics/custom.json"
_BINDINGS = builtin_test_bindings(builtin_languages())


def _configured(
    identifier: str,
    languages: tuple[str, ...],
    declarations: tuple[ExternalDeclaration, ...],
    origin: str = _ORIGIN,
) -> ConfiguredExternalProfile:
    return ConfiguredExternalProfile(
        profile=ExternalProfile(
            schema_version=1,
            id=identifier,
            languages=languages,
            declarations=declarations,
        ),
        origin=origin,
    )


def _policy(
    *profiles: ConfiguredExternalProfile,
    disable: tuple[str, ...] = (),
) -> Policy:
    return Policy(
        external_semantics=ExternalSemanticsOptions(
            disable_builtin_profiles=disable,
            profiles=profiles,
        )
    )


def _key(identifier: str, index: int) -> DeclarationKey:
    return (_ORIGIN, identifier, index)


def _run(
    filename: str,
    language: Language,
    code: str,
    policy: Policy,
) -> tuple[tuple[Finding, ...], frozenset[DeclarationKey]]:
    source = Source(filename, code.encode(), language)
    session = AnalysisSession(policy)
    findings = builtin_registry().analyze_sources((source,), policy, session=session)
    return findings, session.external_semantic_usage.matched()


def _declarations(
    filename: str,
    language: Language,
    code: str,
    policy: Policy,
) -> tuple[str, ...]:
    binding = _BINDINGS[language]
    source = Source(filename, code.encode(), language)
    session = AnalysisSession(policy)
    context = session.context(source, binding.parser)
    evidence = binding.evidence()
    declarations = evidence.declarations(context, evidence.core.declarations(context.root))
    return tuple(declaration.name for declaration in declarations)


def _test_findings(findings: tuple[Finding, ...]) -> tuple[tuple[str, int, str], ...]:
    return tuple(
        (finding.rule, finding.line, finding.severity)
        for finding in findings
        if finding.rule.startswith("test.")
    )


@pytest.mark.parametrize(
    ("filename", "language", "code", "declarations", "findings"),
    [
        pytest.param(
            "SampleTest.java",
            Language.JAVA,
            "class SampleTest {\n  @Test\n  void checked() {\n    assert true;\n  }\n}\n",
            ("checked",),
            [("test.tautology", 4, "error")],
            id="java",
        ),
        pytest.param(
            "tests/test_sample.py",
            Language.PYTHON,
            (
                "import pytest\n\n"
                "@pytest.fixture\n"
                "def test_config():\n"
                "    return {}\n\n"
                "def test_ready():\n"
                "    assert value == 1\n"
            ),
            ("test_ready",),
            [],
            id="python",
        ),
        pytest.param(
            "sample.test.js",
            Language.JAVASCRIPT,
            (
                'it("one", () => { expect(value).toBe(1); });\n'
                'test("two", () => { expect(value).toBeTruthy(); });\n'
            ),
            ("one", "two"),
            [("test.vacuous", 2, "error")],
            id="javascript",
        ),
        pytest.param(
            "tests/sample.rs",
            Language.RUST,
            (
                "#[test]\n"
                "fn bare() {\n"
                "    assert_eq!(value, 2);\n"
                "}\n\n"
                "#[tokio::test]\n"
                "async fn tokio_check() {\n"
                "    assert!(ready());\n"
                "}\n"
            ),
            ("bare", "tokio_check"),
            [],
            id="rust",
        ),
    ],
)
def test_default_policy_keeps_test_declarations_and_diagnostics_unchanged(
    filename: str,
    language: Language,
    code: str,
    declarations: tuple[str, ...],
    findings: list[tuple[str, int, str]],
) -> None:
    policy = Policy()
    actual_findings, matched = _run(filename, language, code, policy)
    assert _declarations(filename, language, code, policy) == declarations
    assert _test_findings(actual_findings) == tuple(findings)
    assert matched == frozenset()


_JAVA_DECLARATION_SOURCE = (
    "class SampleTest {\n  @Test\n  void checks() {\n    assert value == 1;\n  }\n}\n"
)
_PYTHON_DECLARATION_SOURCE = (
    "@pytest.fixture\n"
    "def test_config():\n"
    "    return {}\n\n"
    "def test_ready():\n"
    "    assert value == 1\n"
)
_JAVASCRIPT_DECLARATION_SOURCE = (
    'it("one", () => { expect(value).toBe(1); });\ntest("two", () => { expect(value).toBe(1); });\n'
)
_RUST_DECLARATION_SOURCE = (
    "#[tokio::test]\n"
    "async fn tokio_check() {\n"
    "    assert!(ready());\n"
    "}\n\n"
    "#[test]\n"
    "fn bare() {\n"
    "    assert!(ready());\n"
    "}\n"
)


@dataclass(frozen=True)
class _ProfileReplacementCase:
    filename: str
    language: Language
    code: str
    disabled_profile: str
    replacement: tuple[ExternalDeclaration, ...]
    disabled_declarations: tuple[str, ...]
    enabled_declarations: tuple[str, ...]


_REPLACEMENT_CASES = (
    pytest.param(
        _ProfileReplacementCase(
            "SampleTest.java",
            Language.JAVA,
            _JAVA_DECLARATION_SOURCE,
            "junit",
            (_TestAnnotation(annotation="Test", evidence="simple_name"),),
            (),
            ("checks",),
        ),
        id="java-junit",
    ),
    pytest.param(
        _ProfileReplacementCase(
            "tests/test_sample.py",
            Language.PYTHON,
            _PYTHON_DECLARATION_SOURCE,
            "pytest",
            (_TestDecoratorExclusion(decorator="pytest.fixture"),),
            ("test_config", "test_ready"),
            ("test_ready",),
        ),
        id="python-pytest",
    ),
    pytest.param(
        _ProfileReplacementCase(
            "sample.test.js",
            Language.JAVASCRIPT,
            _JAVASCRIPT_DECLARATION_SOURCE,
            "jest",
            (
                _TestCallDeclaration(call="it"),
                _TestCallDeclaration(call="test"),
            ),
            (),
            ("one", "two"),
        ),
        id="javascript-jest",
    ),
    pytest.param(
        _ProfileReplacementCase(
            "sample.test.ts",
            Language.TYPESCRIPT,
            _JAVASCRIPT_DECLARATION_SOURCE,
            "jest",
            (
                _TestCallDeclaration(call="it"),
                _TestCallDeclaration(call="test"),
            ),
            (),
            ("one", "two"),
        ),
        id="typescript-jest",
    ),
    pytest.param(
        _ProfileReplacementCase(
            "sample.test.tsx",
            Language.TSX,
            _JAVASCRIPT_DECLARATION_SOURCE,
            "jest",
            (
                _TestCallDeclaration(call="it"),
                _TestCallDeclaration(call="test"),
            ),
            (),
            ("one", "two"),
        ),
        id="tsx-jest",
    ),
    pytest.param(
        _ProfileReplacementCase(
            "tests/sample.rs",
            Language.RUST,
            _RUST_DECLARATION_SOURCE,
            "rust-test-attributes",
            (_TestAttribute(path="test", evidence="suffix"),),
            ("bare",),
            ("tokio_check", "bare"),
        ),
        id="rust-attributes",
    ),
)


@pytest.mark.parametrize("case", _REPLACEMENT_CASES)
def test_disabling_and_replacing_builtin_test_profiles(
    case: _ProfileReplacementCase,
) -> None:
    assert (
        _declarations(case.filename, case.language, case.code, Policy())
        == case.enabled_declarations
    )
    disabled_policy = _policy(disable=(case.disabled_profile,))
    assert (
        _declarations(case.filename, case.language, case.code, disabled_policy)
        == case.disabled_declarations
    )
    profile = _configured(
        "custom-replacement",
        (case.language.value,),
        case.replacement,
    )
    restored_policy = _policy(profile, disable=(case.disabled_profile,))
    assert (
        _declarations(case.filename, case.language, case.code, restored_policy)
        == case.enabled_declarations
    )


def _java_annotated_member(indent: str) -> str:
    return (
        f"{indent}@Test\n"
        f"{indent}@Suppress\n"
        f'{indent}@MethodSource("cases")\n'
        f"{indent}void checks() {{}}\n\n"
        f"{indent}private static int[] cases() {{ return new int[]{{0}}; }}\n"
    )


def _line_of(code: str, needle: str) -> int:
    return next(index + 1 for index, line in enumerate(code.splitlines()) if needle in line)


_UNIFIED_PROFILE = _configured(
    "unified-java",
    ("java",),
    (
        SiblingMethodReference(annotation="pkg.MethodSource", argument="value"),
        AnnotationSuppression(annotation="pkg.Suppress", evidence="resolved"),
        _TestAnnotation(annotation="pkg.Test", evidence="resolved"),
    ),
)
_UNIFIED_POLICY = _policy(_UNIFIED_PROFILE, disable=("junit",))
_UNIFIED_KEYS = frozenset(
    {
        _key("unified-java", 0),
        _key("unified-java", 1),
        _key("unified-java", 2),
    }
)


@pytest.mark.parametrize(
    ("code", "proven"),
    [
        pytest.param(
            "import pkg.Test;\n"
            "import pkg.Suppress;\n"
            "import pkg.MethodSource;\n"
            "class E {\n" + _java_annotated_member("    ") + "}\n",
            True,
            id="single-type-import",
        ),
        pytest.param(
            "import pkg.*;\nclass E {\n" + _java_annotated_member("    ") + "}\n",
            True,
            id="wildcard-import",
        ),
        pytest.param(
            "import pkg.*;\n"
            "@interface Test {}\n"
            "@interface Suppress {}\n"
            "@interface MethodSource { String value(); }\n"
            "class E {\n" + _java_annotated_member("    ") + "}\n",
            False,
            id="top-level-type-shadow",
        ),
        pytest.param(
            "import pkg.*;\n"
            "class Outer {\n"
            "    @interface Test {}\n"
            "    @interface Suppress {}\n"
            "    @interface MethodSource { String value(); }\n"
            "    static class E {\n" + _java_annotated_member("        ") + "    }\n"
            "}\n",
            False,
            id="enclosing-member-type-shadow",
        ),
    ],
)
def test_java_annotation_resolution_is_consistent_across_declaration_consumers(
    code: str, proven: bool
) -> None:
    findings, matched = _run("SampleTest.java", Language.JAVA, code, _UNIFIED_POLICY)
    declarations = _declarations("SampleTest.java", Language.JAVA, code, _UNIFIED_POLICY)
    suppressions = tuple(
        (finding.rule, finding.line, finding.severity)
        for finding in findings
        if finding.rule == "type.suppression"
    )
    unused = tuple(
        (finding.rule, finding.line, finding.severity)
        for finding in findings
        if finding.rule == "unused.function"
    )
    suppress_line = _line_of(code, "@Suppress")
    cases_line = _line_of(code, "int[] cases()")
    if proven:
        assert declarations == ("checks",)
        assert suppressions == (("type.suppression", suppress_line, "error"),)
        assert unused == ()
        assert matched == _UNIFIED_KEYS
    else:
        assert declarations == ()
        assert suppressions == ()
        assert unused == (("unused.function", cases_line, "error"),)
        assert matched == frozenset()


@pytest.mark.parametrize(
    "code",
    [
        pytest.param(
            "class SampleTest {\n  @Tag(Labels.Test) void helper() {}\n}\n",
            id="annotation-argument",
        ),
        pytest.param(
            "class SampleTest {\n  @interface Test {}\n  void helper() {}\n}\n",
            id="nested-annotation-type",
        ),
        pytest.param(
            "class SampleTest {\n"
            "  @interface Test {}\n"
            "  @interface Cases { Test[] value(); }\n"
            "  @Cases({@Test}) void helper() {}\n"
            "}\n",
            id="nested-annotation-value",
        ),
    ],
)
def test_non_declaration_annotation_forms_are_not_tests(code: str) -> None:
    policy = Policy()
    findings, matched = _run("SampleTest.java", Language.JAVA, code, policy)
    assert _declarations("SampleTest.java", Language.JAVA, code, policy) == ()
    assert _test_findings(findings) == ()
    assert matched == frozenset()


_RUST_ATTRIBUTE_FORMS = (
    pytest.param("#[tokio :: test]", id="spaced"),
    pytest.param("#[tokio /* c */ :: test]", id="commented"),
    pytest.param("#[cfg_attr(test, tokio :: test)]", id="cfg-attr"),
)


def _rust_attributed_code(attribute: str) -> str:
    return (
        f"{attribute}\n"
        "async fn checks() {\n"
        "    assert!(ready());\n"
        "}\n"
        "fn ready() -> bool {\n"
        "    true\n"
        "}\n"
    )


@pytest.mark.parametrize("attribute", _RUST_ATTRIBUTE_FORMS)
def test_rust_attribute_paths_normalize_whitespace_and_comments(attribute: str) -> None:
    code = _rust_attributed_code(attribute)
    findings, _ = _run("tests/sample.rs", Language.RUST, code, Policy())
    assert _declarations("tests/sample.rs", Language.RUST, code, Policy()) == ("checks",)
    assert _test_findings(findings) == ()


@pytest.mark.parametrize("attribute", _RUST_ATTRIBUTE_FORMS)
def test_rust_normalized_attribute_path_records_exact_path_liveness(
    attribute: str,
) -> None:
    profile = _configured(
        "exact-rust-path",
        ("rust",),
        (_TestAttribute(path="tokio::test", evidence="path"),),
    )
    policy = _policy(profile, disable=("rust-test-attributes",))
    code = _rust_attributed_code(attribute)
    findings, matched = _run("tests/sample.rs", Language.RUST, code, policy)
    assert _declarations("tests/sample.rs", Language.RUST, code, policy) == ("checks",)
    assert _test_findings(findings) == ()
    assert matched == frozenset({_key("exact-rust-path", 0)})


def test_rust_test_attribute_suffix_does_not_swallow_bare_test() -> None:
    profile = _configured(
        "suffix-rust-path",
        ("rust",),
        (_TestAttribute(path="test", evidence="suffix"),),
    )
    policy = _policy(profile, disable=("rust-test-attributes",))
    bare = _rust_attributed_code("#[test]")
    qualified = _rust_attributed_code("#[other::test]")
    _, bare_matched = _run("tests/sample.rs", Language.RUST, bare, policy)
    assert _declarations("tests/sample.rs", Language.RUST, bare, policy) == ("checks",)
    assert bare_matched == frozenset()
    _, qualified_matched = _run("tests/sample.rs", Language.RUST, qualified, policy)
    assert _declarations("tests/sample.rs", Language.RUST, qualified, policy) == ("checks",)
    assert qualified_matched == frozenset({_key("suffix-rust-path", 0)})


_RUST_KEYWORD_ATTRIBUTE_FORMS = (
    pytest.param("#[crate::test]", id="crate"),
    pytest.param("#[cfg_attr(test, crate::test)]", id="crate-cfg-attr"),
    pytest.param("#[self::test]", id="self"),
    pytest.param("#[cfg_attr(test, self::test)]", id="self-cfg-attr"),
    pytest.param("#[super::test]", id="super"),
    pytest.param("#[cfg_attr(test, super::test)]", id="super-cfg-attr"),
)


@pytest.mark.parametrize("attribute", _RUST_KEYWORD_ATTRIBUTE_FORMS)
def test_rust_keyword_root_attribute_paths_match_default_profile_and_ignore_when_disabled(
    attribute: str,
) -> None:
    code = _rust_attributed_code(attribute)
    default_findings, _ = _run("tests/sample.rs", Language.RUST, code, Policy())
    assert _declarations("tests/sample.rs", Language.RUST, code, Policy()) == ("checks",)
    assert _test_findings(default_findings) == ()
    disabled_policy = _policy(disable=("rust-test-attributes",))
    disabled_findings, matched = _run("tests/sample.rs", Language.RUST, code, disabled_policy)
    assert _declarations("tests/sample.rs", Language.RUST, code, disabled_policy) == ()
    assert _test_findings(disabled_findings) == ()
    assert matched == frozenset()


@pytest.mark.parametrize(
    "attribute",
    [
        pytest.param("#[crate::helper::check]", id="crate-path"),
        pytest.param("#[cfg_attr(test, crate::helper::check)]", id="crate-path-cfg-attr"),
    ],
)
def test_rust_keyword_root_attribute_paths_preserve_exact_external_liveness(
    attribute: str,
) -> None:
    profile = _configured(
        "exact-rust-keyword-path",
        ("rust",),
        (_TestAttribute(path="crate::helper::check", evidence="path"),),
    )
    policy = _policy(profile, disable=("rust-test-attributes",))
    code = _rust_attributed_code(attribute)
    findings, matched = _run("tests/sample.rs", Language.RUST, code, policy)
    assert _declarations("tests/sample.rs", Language.RUST, code, policy) == ("checks",)
    assert _test_findings(findings) == ()
    assert matched == frozenset({_key("exact-rust-keyword-path", 0)})


def _python_fixture_code(decorator: str) -> str:
    return (
        "import pytest\n\n"
        f"{decorator}\n"
        "def test_config():\n"
        "    return {}\n\n"
        "def test_ready():\n"
        "    assert value == 1\n"
    )


@pytest.mark.parametrize(
    "decorator",
    [
        pytest.param("@(pytest.fixture)", id="parenthesized"),
        pytest.param("@(pytest.fixture())", id="parenthesized-call"),
        pytest.param("@(pytest.fixture)()", id="call-of-parenthesized"),
        pytest.param("@((pytest.fixture)())", id="parenthesized-call-of-parenthesized"),
        pytest.param("@( # note\n pytest.fixture)", id="parenthesized-leading-comment"),
        pytest.param("@(pytest.fixture # note\n)", id="parenthesized-trailing-comment"),
        pytest.param("@ # note\npytest.fixture", id="decorator-comment"),
    ],
)
def test_python_parenthesized_fixture_decorators_are_excluded(decorator: str) -> None:
    policy = Policy()
    code = _python_fixture_code(decorator)
    findings, matched = _run("tests/test_sample.py", Language.PYTHON, code, policy)
    assert _declarations("tests/test_sample.py", Language.PYTHON, code, policy) == ("test_ready",)
    assert _test_findings(findings) == ()
    assert matched == frozenset()


@pytest.mark.parametrize(
    "decorator",
    [
        pytest.param("@(other.mark)", id="parenthesized-unmatched"),
        pytest.param("@(pytest.fixture, other)", id="parenthesized-tuple"),
    ],
)
def test_python_unmatched_parenthesized_decorators_remain_tests(decorator: str) -> None:
    policy = Policy()
    code = _python_fixture_code(decorator)
    findings, matched = _run("tests/test_sample.py", Language.PYTHON, code, policy)
    assert _declarations("tests/test_sample.py", Language.PYTHON, code, policy) == (
        "test_config",
        "test_ready",
    )
    assert _test_findings(findings) == (("test.vacuous", 4, "error"),)
    assert matched == frozenset()
