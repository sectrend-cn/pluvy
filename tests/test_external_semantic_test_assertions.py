"""Verify declared assertion refinements and core assertion baselines."""

import pytest

from pluvy.analysis.session import AnalysisSession
from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.external_semantics.declarations import (
    AssertionApi,
    ConfiguredExternalProfile,
    ExpectationApi,
    ExternalDeclaration,
    ExternalProfile,
    ExternalSemanticsOptions,
)
from pluvy.external_semantics.declarations import (
    TestCallDeclaration as _TestCallDeclaration,
)
from pluvy.plugins.builtins import builtin_languages, builtin_registry
from pluvy.plugins.test_bindings import builtin_test_bindings
from pluvy.policy.models import Policy
from pluvy.semantics.testing.contracts import TestAssertion as _TestAssertion
from pluvy.source import Language, Source

_ORIGIN = "external_semantics/custom.json"
_BINDINGS = builtin_test_bindings(builtin_languages())


def _configured(
    identifier: str,
    language: str,
    declarations: tuple[ExternalDeclaration, ...],
    origin: str = _ORIGIN,
) -> ConfiguredExternalProfile:
    return ConfiguredExternalProfile(
        profile=ExternalProfile(
            schema_version=1,
            id=identifier,
            languages=(language,),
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


def _assertions(
    filename: str,
    language: Language,
    code: str,
    policy: Policy,
) -> tuple[_TestAssertion, ...]:
    binding = _BINDINGS[language]
    source = Source(filename, code.encode(), language)
    context = AnalysisSession(policy).context(source, binding.parser)
    evidence = binding.evidence()
    declarations = evidence.declarations(context, evidence.core.declarations(context.root))
    return tuple(
        assertion
        for declaration in declarations
        for assertion in evidence.assertions(context, declaration)
    )


def _findings(
    filename: str,
    language: Language,
    code: str,
    policy: Policy,
) -> tuple[Finding, ...]:
    return check(Source(filename, code.encode(), language), policy)


def _test_findings(findings: tuple[Finding, ...]) -> tuple[tuple[str, int, str], ...]:
    return tuple(
        (finding.rule, finding.line, finding.severity)
        for finding in findings
        if finding.rule.startswith("test.")
    )


@pytest.mark.parametrize(
    ("code", "expected_lines"),
    [
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "class SampleTest {\n"
            "  @Test\n"
            "  void mirrored() {\n"
            '    Assertions.assertEquals(value, value, "same");\n'
            "  }\n"
            "  @Test\n"
            "  void distinct() {\n"
            '    Assertions.assertEquals(value, other, "same");\n'
            "  }\n"
            "}\n",
            [5],
            id="jupiter-last",
        ),
        pytest.param(
            "import org.junit.Assert;\n"
            "class SampleTest {\n"
            "  @Test\n"
            "  void mirrored() {\n"
            '    Assert.assertEquals("same", value, value);\n'
            "  }\n"
            "  @Test\n"
            "  void reversed() {\n"
            '    Assert.assertEquals(value, value, "same");\n'
            "  }\n"
            "}\n",
            [5],
            id="junit4-first",
        ),
    ],
)
def test_java_three_argument_message_position_refines_mirrored_assertions(
    code: str, expected_lines: list[int]
) -> None:
    findings = _findings("SampleTest.java", Language.JAVA, code, Policy())
    assert _test_findings(findings) == tuple(
        ("test.tautology", line, "error") for line in expected_lines
    )


@pytest.mark.parametrize(
    ("code", "expected_assertions"),
    [
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "class SampleTest {\n"
            "  static class Assertions {\n"
            "    static void assertEquals(int left, int right, String message) {}\n"
            "  }\n"
            "  @Test\n"
            "  void checked() {\n"
            '    Assertions.assertEquals(week, week, "same");\n'
            "  }\n"
            "}\n",
            [("assertion", False)],
            id="member-type-shadow",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "class Outer {\n"
            "  static class Assertions {\n"
            "    static void assertEquals(int left, int right, String message) {}\n"
            "  }\n"
            "  static class Inner {\n"
            "    @Test\n"
            "    void checked() {\n"
            '      Assertions.assertEquals(week, week, "same");\n'
            "    }\n"
            "  }\n"
            "}\n",
            [("assertion", False)],
            id="enclosing-member-type-shadow",
        ),
        pytest.param(
            "import static org.junit.jupiter.api.Assertions.assertEquals;\n"
            "class SampleTest {\n"
            "  static void assertEquals(int left, int right, String message) {}\n"
            "  @Test\n"
            "  void checked() {\n"
            '    assertEquals(week, week, "same");\n'
            "  }\n"
            "}\n",
            [("assertion", False)],
            id="member-method-shadow",
        ),
        pytest.param(
            "import static org.junit.jupiter.api.Assertions.*;\n"
            "class Outer {\n"
            "  static void assertEquals(int left, int right, String message) {}\n"
            "  static class Inner {\n"
            "    @Test\n"
            "    void checked() {\n"
            '      assertEquals(week, week, "same");\n'
            "    }\n"
            "  }\n"
            "}\n",
            [("assertion", False)],
            id="enclosing-member-method-shadow-wildcard",
        ),
        pytest.param(
            "import static org.junit.jupiter.api.Assertions.assertEquals;\n"
            "class SampleTest {\n"
            "  static void assertEquals(int left) {}\n"
            "  @Test\n"
            "  void checked() {\n"
            '    assertEquals(week, week, "same");\n'
            "  }\n"
            "}\n",
            [("assertion", False)],
            id="member-method-overload-shadow",
        ),
    ],
)
def test_java_shadowed_assertion_names_stay_outside_declared_assertion_apis(
    code: str, expected_assertions: list[tuple[str, bool]]
) -> None:
    policy = Policy()
    findings = _findings("SampleTest.java", Language.JAVA, code, policy)
    assert _test_findings(findings) == ()
    assertions = _assertions("SampleTest.java", Language.JAVA, code, policy)
    assert [(assertion.kind, assertion.mirrored) for assertion in assertions] == (
        expected_assertions
    )


@pytest.mark.parametrize(
    "code",
    [
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "class SampleTest {\n"
            "  @Test\n"
            "  void checked() {\n"
            '    Assertions.assertEquals(week, week, "same");\n'
            "  }\n"
            "}\n",
            id="identifier-receiver",
        ),
        pytest.param(
            "import static org.junit.jupiter.api.Assertions.assertEquals;\n"
            "class SampleTest {\n"
            "  @Test\n"
            "  void checked() {\n"
            '    assertEquals(week, week, "same");\n'
            "  }\n"
            "}\n",
            id="static-import",
        ),
        pytest.param(
            "import static org.junit.jupiter.api.Assertions.assertSame;\n"
            "class SampleTest {\n"
            "  @Test\n"
            "  void checked() {\n"
            '    assertSame(week, week, "same");\n'
            "  }\n"
            "}\n",
            id="static-import-assert-same",
        ),
    ],
)
def test_java_unshadowed_declared_assertion_calls_report_tautologies(code: str) -> None:
    policy = Policy()
    findings = _findings("SampleTest.java", Language.JAVA, code, policy)
    assert _test_findings(findings) == (("test.tautology", 5, "error"),)
    assertions = _assertions("SampleTest.java", Language.JAVA, code, policy)
    assert [(assertion.kind, assertion.mirrored) for assertion in assertions] == [
        ("assertion", True)
    ]


@pytest.mark.parametrize("superclass", ("org.junit.Assert", "junit.framework.TestCase"))
@pytest.mark.parametrize("method", ("assertEquals", "assertSame"))
def test_java_different_arity_member_overload_keeps_inherited_assertion(
    superclass: str, method: str
) -> None:
    code = (
        f"public class SampleTest extends {superclass} {{\n"
        f"  void {method}(int n) {{}}\n"
        "  @org.junit.Test\n"
        "  public void testValue() {\n"
        "    Object x = this;\n"
        f'    {method}("same", x, x);\n'
        f'    this.{method}("same", x, x);\n'
        "  }\n"
        "}\n"
    )
    policy = Policy()
    findings = _findings("SampleTest.java", Language.JAVA, code, policy)
    assert _test_findings(findings) == (
        ("test.tautology", 6, "error"),
        ("test.tautology", 7, "error"),
    )
    assert [
        (assertion.kind, assertion.mirrored)
        for assertion in _assertions("SampleTest.java", Language.JAVA, code, policy)
    ] == [("assertion", True), ("assertion", True)]


@pytest.mark.parametrize("superclass", ("org.junit.Assert", "junit.framework.TestCase"))
@pytest.mark.parametrize("method", ("assertEquals", "assertSame"))
def test_java_outer_type_member_method_does_not_shadow_inner_inherited_assertion(
    superclass: str, method: str
) -> None:
    code = (
        "class Outer {\n"
        f"  static void {method}(String why, Object a, Object b) {{}}\n"
        f"  static class Inner extends {superclass} {{\n"
        "    @org.junit.Test\n"
        "    public void testValue() {\n"
        "      Object x = this;\n"
        f'      {method}("same", x, x);\n'
        f'      this.{method}("same", x, x);\n'
        "    }\n"
        "  }\n"
        "}\n"
    )
    policy = Policy()
    findings = _findings("SampleTest.java", Language.JAVA, code, policy)
    assert _test_findings(findings) == (
        ("test.tautology", 7, "error"),
        ("test.tautology", 8, "error"),
    )
    assert [
        (assertion.kind, assertion.mirrored)
        for assertion in _assertions("SampleTest.java", Language.JAVA, code, policy)
    ] == [("assertion", True), ("assertion", True)]


def test_java_multi_owner_three_argument_call_records_liveness_without_tautology() -> None:
    junit4 = _configured(
        "custom-junit4",
        "java",
        (AssertionApi(owner="org.junit.Assert", message_position="first"),),
        origin="external_semantics/junit4.json",
    )
    jupiter = _configured(
        "custom-jupiter",
        "java",
        (
            AssertionApi(
                owner="org.junit.jupiter.api.Assertions",
                message_position="last",
            ),
        ),
        origin="external_semantics/jupiter.json",
    )
    policy = _policy(junit4, jupiter, disable=("junit4", "junit5"))
    code = (
        "import static org.junit.jupiter.api.Assertions.assertEquals;\n"
        "class SampleTest extends org.junit.Assert {\n"
        "  @org.junit.Test\n"
        "  void checked() {\n"
        '    assertEquals(value, value, "same");\n'
        "  }\n"
        "}\n"
    )
    session = AnalysisSession(policy)
    source = Source("SampleTest.java", code.encode(), Language.JAVA)
    findings = builtin_registry().analyze_sources((source,), policy, session=session)
    assert _test_findings(findings) == ()
    assertions = _assertions("SampleTest.java", Language.JAVA, code, policy)
    assert [(assertion.kind, assertion.mirrored) for assertion in assertions] == [
        ("assertion", False)
    ]
    assert session.external_semantic_usage.matched() == frozenset(
        {
            ("external_semantics/junit4.json", "custom-junit4", 0),
            ("external_semantics/jupiter.json", "custom-jupiter", 0),
        }
    )


def test_java_two_and_one_argument_core_assertion_semantics_remain_unchanged() -> None:
    code = (
        "class SampleTest {\n"
        "  @Test\n"
        "  void two_arg() {\n"
        "    Assertions.assertEquals(value, value);\n"
        "  }\n"
        "  @Test\n"
        "  void one_arg() {\n"
        "    Assertions.assertTrue(true);\n"
        "  }\n"
        "  @Test\n"
        "  void three_arg_distinct() {\n"
        '    Assertions.assertEquals(value, other, "message");\n'
        "  }\n"
        "}\n"
    )
    findings = _findings("SampleTest.java", Language.JAVA, code, Policy())
    assert _test_findings(findings) == (
        ("test.tautology", 4, "error"),
        ("test.tautology", 8, "error"),
    )


def test_java_field_access_receivers_must_match_assertion_owner_exactly() -> None:
    code = (
        "class SampleTest {\n"
        "  @Test\n"
        "  void this_receiver() {\n"
        '    this.org.junit.Assert.assertEquals("reason", x, x);\n'
        "  }\n"
        "  @Test\n"
        "  void call_receiver() {\n"
        '    org.junit().Assert.assertEquals("reason", x, x);\n'
        "  }\n"
        "  @Test\n"
        "  void exact_receiver() {\n"
        '    org.junit.Assert.assertEquals("reason", x, x);\n'
        "  }\n"
        "}\n"
    )
    findings = _findings("SampleTest.java", Language.JAVA, code, Policy())
    assert _test_findings(findings) == (("test.tautology", 12, "error"),)


def test_java_custom_field_access_assertion_receivers_record_only_exact_owner_liveness() -> None:
    profile = _configured(
        "custom-assertions",
        "java",
        (
            AssertionApi(owner="org.junit.Assert", message_position="first"),
            AssertionApi(owner="pkg.Assertions", message_position="first"),
        ),
    )
    policy = _policy(profile, disable=("junit4", "junit5"))
    code = (
        "class SampleTest {\n"
        "  @Test\n"
        "  void this_junit() {\n"
        '    this.org.junit.Assert.assertEquals("reason", x, x);\n'
        "  }\n"
        "  @Test\n"
        "  void call_junit() {\n"
        '    org.junit().Assert.assertEquals("reason", x, x);\n'
        "  }\n"
        "  @Test\n"
        "  void exact_junit() {\n"
        '    org.junit.Assert.assertEquals("reason", x, x);\n'
        "  }\n"
        "  @Test\n"
        "  void this_pkg() {\n"
        '    this.pkg.Assertions.assertEquals("reason", x, x);\n'
        "  }\n"
        "  @Test\n"
        "  void call_pkg() {\n"
        '    pkg().Assertions.assertEquals("reason", x, x);\n'
        "  }\n"
        "  @Test\n"
        "  void exact_pkg() {\n"
        '    pkg.Assertions.assertEquals("reason", x, x);\n'
        "  }\n"
        "}\n"
    )
    session = AnalysisSession(policy)
    source = Source("SampleTest.java", code.encode(), Language.JAVA)
    findings = builtin_registry().analyze_sources((source,), policy, session=session)
    assert _test_findings(findings) == (
        ("test.tautology", 12, "error"),
        ("test.tautology", 24, "error"),
    )
    assert session.external_semantic_usage.matched() == frozenset(
        {(_ORIGIN, "custom-assertions", 0), (_ORIGIN, "custom-assertions", 1)}
    )


_JUNIT4_SUBCLASS = (
    "import org.junit.jupiter.api.Test;\n"
    "import static org.junit.Assert.assertEquals;\n"
    "class SampleTest extends org.junit.Assert {\n"
    "{declaration}"
    "  @Test\n"
    "  void checkValue() {\n"
    '    Object status = "FAIL";\n'
    "{calls}"
    "  }\n"
    "}\n"
)


def _subclass(declaration: str, calls: str) -> str:
    """Build a JUnit 4 subclass whose test method places ``calls`` from line 8 onward."""
    return _JUNIT4_SUBCLASS.replace("{declaration}", declaration).replace("{calls}", calls)


_BARE_CALL = '    assertEquals("OK", status, status);\n'
_THIS_CALL = '    this.assertEquals("OK", status, status);\n'


def _declaration(parameters: str) -> str:
    return f"  public static void assertEquals({parameters}) {{}}\n"


@pytest.mark.parametrize(
    ("declaration", "expected_lines"),
    [
        pytest.param(
            _declaration("String expected, Object actual, Object detail"),
            [],
            id="hiding-declaration-displaces-inherited-and-static-import",
        ),
        pytest.param(
            _declaration("int expected, int actual, int delta"),
            [8, 9],
            id="int-overload-cannot-bind-string-message",
        ),
        pytest.param(
            _declaration("double expected, double actual, double tolerance"),
            [8, 9],
            id="double-overload-cannot-bind-string-message",
        ),
        pytest.param(
            _declaration("Boolean flag, Object actual, Object detail"),
            [8, 9],
            id="boolean-wrapper-overload-cannot-bind-string-message",
        ),
        pytest.param(
            _declaration("String message, Integer actual, Integer detail"),
            [],
            id="unknown-identifier-arguments-never-exclude-declaration",
        ),
        pytest.param(
            _declaration("String message, Object actual, Object... details"),
            [],
            id="variable-arity-declaration-may-bind",
        ),
        pytest.param(
            _declaration("boolean... flags, Object actual, Object detail"),
            [8, 9],
            id="variable-arity-element-rejects-string-message",
        ),
        pytest.param(
            _declaration("String expected, Object actual, Object detail")
            + _declaration("int expected, int actual, int delta"),
            [],
            id="any-may-bind-declaration-displaces",
        ),
        pytest.param(
            _declaration("String expected, Object actual, Object detail, String note"),
            [8, 9],
            id="other-arity-declaration-is-ignored",
        ),
        pytest.param(
            "  public static void assertSame(String expected, Object actual, Object detail) {}\n",
            [8, 9],
            id="other-name-declaration-is-ignored",
        ),
    ],
)
def test_java_enclosing_declaration_displaces_inherited_assertion_only_when_it_may_bind(
    declaration: str, expected_lines: list[int]
) -> None:
    for calls, lines in (
        (_BARE_CALL + _THIS_CALL, expected_lines),
        (_BARE_CALL, expected_lines[:1]),
        (_THIS_CALL, expected_lines[:1]),
    ):
        code = _subclass(declaration, calls)
        findings = _findings("SampleTest.java", Language.JAVA, code, Policy())
        assert _test_findings(findings) == tuple(
            ("test.tautology", line, "error") for line in lines
        )


def test_java_instance_overload_displaces_inherited_assertion() -> None:
    declaration = "  public void assertEquals(String label, int expected, int actual) {}\n"
    calls = '    assertEquals("OK", 1, 1);\n    this.assertEquals("OK", 1, 1);\n'
    control = _subclass(declaration.replace("assertEquals", "checkEqual"), calls)
    hidden = _subclass(declaration, calls)
    assert _test_findings(_findings("SampleTest.java", Language.JAVA, control, Policy())) == (
        ("test.tautology", 8, "error"),
        ("test.tautology", 9, "error"),
    )
    assert _test_findings(_findings("SampleTest.java", Language.JAVA, hidden, Policy())) == ()


def test_java_outer_type_declaration_displaces_plain_inner_class_bare_calls_only() -> None:
    def sample(inner: str, calls: str) -> str:
        return (
            "import org.junit.jupiter.api.Test;\n"
            "import static org.junit.Assert.assertEquals;\n"
            "class SampleTest extends org.junit.Assert {\n"
            "  public static void assertEquals(String expected, Object actual, Object detail) {}\n"
            f"  class Inner{inner} {{\n"
            "    @Test\n"
            "    void checkValue() {\n"
            '      Object status = "FAIL";\n'
            f"{calls}"
            "    }\n"
            "  }\n"
            "}\n"
        )

    calls = (
        '      assertEquals("OK", status, status);\n'
        '      this.assertEquals("OK", status, status);\n'
    )
    plain = sample("", calls)
    inheriting = sample(" extends org.junit.Assert", calls)
    assert _test_findings(_findings("SampleTest.java", Language.JAVA, plain, Policy())) == ()
    assert _test_findings(_findings("SampleTest.java", Language.JAVA, inheriting, Policy())) == (
        ("test.tautology", 9, "error"),
        ("test.tautology", 10, "error"),
    )


def test_java_sibling_type_declaration_does_not_displace_inherited_assertion() -> None:
    code = (
        "import org.junit.jupiter.api.Test;\n"
        "import static org.junit.Assert.assertEquals;\n"
        "class OtherTest extends org.junit.Assert {\n"
        "  public static void assertEquals(String expected, Object actual, Object detail) {}\n"
        "}\n"
        "class SampleTest extends org.junit.Assert {\n"
        "  @Test\n"
        "  void checkValue() {\n"
        '    Object status = "FAIL";\n'
        '    assertEquals("OK", status, status);\n'
        "  }\n"
        "}\n"
    )
    assert _test_findings(_findings("SampleTest.java", Language.JAVA, code, Policy())) == (
        ("test.tautology", 10, "error"),
    )


def test_java_jupiter_subclass_declaration_displaces_message_last_assertion() -> None:
    code = (
        "import org.junit.jupiter.api.Test;\n"
        "import static org.junit.jupiter.api.Assertions.assertEquals;\n"
        "class SampleTest extends org.junit.jupiter.api.Assertions {\n"
        "  public static void assertEquals(Object expected, Object actual, String detail) {}\n"
        "  @Test\n"
        "  void checkValue() {\n"
        '    Object status = "FAIL";\n'
        '    assertEquals(status, status, "OK");\n'
        "  }\n"
        "}\n"
    )
    assert _test_findings(_findings("SampleTest.java", Language.JAVA, code, Policy())) == ()
    overload = code.replace(
        "(Object expected, Object actual, String detail)",
        "(int expected, int actual, int delta)",
    )
    assert _test_findings(_findings("SampleTest.java", Language.JAVA, overload, Policy())) == (
        ("test.tautology", 8, "error"),
    )


def test_java_displaced_call_records_no_assertion_api_liveness() -> None:
    junit4 = _configured(
        "custom-junit4",
        "java",
        (AssertionApi(owner="org.junit.Assert", message_position="first"),),
        origin="external_semantics/junit4.json",
    )
    policy = _policy(junit4, disable=("junit4",))
    hiding = _subclass(_declaration("String expected, Object actual, Object detail"), _BARE_CALL)
    overload = _subclass(_declaration("int expected, int actual, int delta"), _BARE_CALL)
    key = ("external_semantics/junit4.json", "custom-junit4", 0)
    for code, expected in (
        (hiding, ((), frozenset())),
        (overload, ((("test.tautology", 8, "error"),), frozenset({key}))),
    ):
        session = AnalysisSession(policy)
        source = Source("SampleTest.java", code.encode(), Language.JAVA)
        findings = builtin_registry().analyze_sources((source,), policy, session=session)
        assert (_test_findings(findings), session.external_semantic_usage.matched()) == expected


def test_python_raises_api_generates_raises_assertion_and_keeps_assert_raises_core() -> None:
    pytest_code = "def test_failure():\n    with pytest.raises(ValueError):\n        fail()\n"
    unittest_code = (
        "class FooTest(TestCase):\n"
        "    def test_failure(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            fail()\n"
    )
    assert tuple(
        assertion.kind
        for assertion in _assertions("tests/test_sample.py", Language.PYTHON, pytest_code, Policy())
    ) == ("raises",)
    assert (
        _test_findings(_findings("tests/test_sample.py", Language.PYTHON, pytest_code, Policy()))
        == ()
    )
    for policy in (Policy(), _policy(disable=("pytest",))):
        assert tuple(
            assertion.kind
            for assertion in _assertions(
                "tests/test_sample.py", Language.PYTHON, unittest_code, policy
            )
        ) == ("raises",)


@pytest.mark.parametrize(
    ("code", "policy"),
    [
        pytest.param(
            "def test_warns():\n    with pytest.warns(UserWarning):\n        work()\n",
            Policy(),
            id="undeclared-warns-family",
        ),
        pytest.param(
            "def test_failure():\n    with pytest.raises(ValueError):\n        fail()\n",
            _policy(disable=("pytest",)),
            id="pytest-profile-disabled",
        ),
    ],
)
def test_python_undeclared_raises_family_generates_no_raises_assertion(
    code: str, policy: Policy
) -> None:
    assertions = _assertions("tests/test_sample.py", Language.PYTHON, code, policy)
    assert assertions == ()


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        pytest.param(
            "expect(value).toBeDefined();",
            ("matcher", True, False, False),
            id="toBeDefined-always-true",
        ),
        pytest.param(
            "expect(value).toBeTruthy();",
            ("matcher", True, False, False),
            id="toBeTruthy-always-true",
        ),
        pytest.param(
            "expect(value).not.toBeTruthy();",
            ("matcher", False, False, False),
            id="negated-toBeTruthy",
        ),
        pytest.param(
            "expect(callback).not.toThrow();",
            ("matcher", True, False, False),
            id="negated-no-arg-toThrow",
        ),
        pytest.param(
            "expect(callback).toThrow();",
            ("matcher", False, False, False),
            id="plain-toThrow",
        ),
        pytest.param(
            'expect(callback).not.toThrow("message");',
            ("matcher", False, False, False),
            id="negated-arg-toThrow",
        ),
        pytest.param(
            "expect(value).toBe(value);",
            ("matcher", False, True, False),
            id="toBe-mirrored",
        ),
        pytest.param(
            "expect(value).toEqual(value);",
            ("matcher", False, True, False),
            id="toEqual-mirrored",
        ),
        pytest.param(
            "expect(value).toStrictEqual(other);",
            ("matcher", False, False, False),
            id="toStrictEqual-distinct",
        ),
        pytest.param(
            "expect(value).toMatchSnapshot();",
            ("matcher", False, False, True),
            id="toMatchSnapshot",
        ),
        pytest.param(
            "expect(value).toMatchInlineSnapshot();",
            ("matcher", False, False, True),
            id="toMatchInlineSnapshot",
        ),
        pytest.param(
            "expect(value).toContain(1);",
            ("matcher", False, False, False),
            id="unlisted-matcher",
        ),
    ],
)
def test_javascript_jest_matcher_flags(
    statement: str, expected: tuple[str, bool, bool, bool]
) -> None:
    code = f'it("x", () => {{\n  {statement}\n}});\n'
    assertions = _assertions("sample.test.js", Language.JAVASCRIPT, code, Policy())
    assert [
        (
            assertion.kind,
            assertion.always_true,
            assertion.mirrored,
            assertion.snapshot,
        )
        for assertion in assertions
    ] == [expected]


@pytest.mark.parametrize(
    ("language", "filename"),
    [
        pytest.param(Language.JAVASCRIPT, "sample.test.js", id="javascript"),
        pytest.param(Language.TYPESCRIPT, "sample.test.ts", id="typescript"),
        pytest.param(Language.TSX, "sample.test.tsx", id="tsx"),
    ],
)
def test_javascript_negated_assertions_are_not_tautologies(
    language: Language, filename: str
) -> None:
    code = (
        'test("checks", () => {\n'
        "  assert.not.equal(x, x);\n"
        "  _assert.not.ok(true);\n"
        "  assert.equal(x, x);\n"
        "});\n"
    )
    assert _test_findings(_findings(filename, language, code, Policy())) == (
        ("test.tautology", 4, "error"),
    )


@pytest.mark.parametrize(
    ("language", "filename"),
    [
        pytest.param(Language.JAVASCRIPT, "sample.test.js", id="javascript"),
        pytest.param(Language.TYPESCRIPT, "sample.test.ts", id="typescript"),
        pytest.param(Language.TSX, "sample.test.tsx", id="tsx"),
    ],
)
def test_disabling_and_replacing_jest_profile_changes_assertions(
    language: Language, filename: str
) -> None:
    code = 'it("x", () => {\n  expect(value).toBe(value);\n});\n'
    default_assertions = _assertions(filename, language, code, Policy())
    assert [(a.kind, a.mirrored) for a in default_assertions] == [("matcher", True)]
    assert _test_findings(_findings(filename, language, code, Policy())) == (
        ("test.tautology", 2, "error"),
    )
    disabled_policy = _policy(disable=("jest",))
    assert _assertions(filename, language, code, disabled_policy) == ()
    assert _test_findings(_findings(filename, language, code, disabled_policy)) == ()
    replacement = _configured(
        "custom-jest",
        language.value,
        (
            _TestCallDeclaration(call="it"),
            _TestCallDeclaration(call="test"),
            ExpectationApi(
                factory="expect",
                equality_matchers=("toBe", "toEqual", "toStrictEqual"),
                always_true_matchers=("toBeDefined", "toBeTruthy"),
                negated_throw_matchers=("toThrow",),
                snapshot_matchers=("toMatchSnapshot", "toMatchInlineSnapshot"),
            ),
        ),
    )
    restored_policy = _policy(replacement, disable=("jest",))
    restored = _assertions(filename, language, code, restored_policy)
    assert [(a.kind, a.mirrored) for a in restored] == [("matcher", True)]
    assert _test_findings(_findings(filename, language, code, restored_policy)) == (
        ("test.tautology", 2, "error"),
    )


def test_rust_core_assertion_semantics_remain_unchanged() -> None:
    code = (
        "#[test]\nfn checks() {\n    assert_eq!(value, value);\n    assert_ne!(value, value);\n}\n"
    )
    assertions = _assertions("tests/sample.rs", Language.RUST, code, Policy())
    assert [
        (
            assertion.kind,
            assertion.always_true,
            assertion.mirrored,
            assertion.snapshot,
        )
        for assertion in assertions
    ] == [
        ("assertion", False, True, False),
        ("assertion", False, False, False),
    ]
    findings = _findings("tests/sample.rs", Language.RUST, code, Policy())
    assert _test_findings(findings) == (("test.tautology", 3, "error"),)


def test_go_core_assertion_semantics_remain_unchanged() -> None:
    checked = (
        "package sample\n\n"
        'import "testing"\n\n'
        "func TestChecked(t *testing.T) {\n"
        '    t.Errorf("bad")\n'
        "}\n"
    )
    empty = (
        "package sample\n\n"
        'import "testing"\n\n'
        "func TestEmpty(t *testing.T) {\n"
        "    value := 1\n"
        "    _ = value\n"
        "}\n"
    )
    assertions = _assertions("sample_test.go", Language.GO, checked, Policy())
    assert [
        (
            assertion.kind,
            assertion.always_true,
            assertion.mirrored,
            assertion.snapshot,
        )
        for assertion in assertions
    ] == [("fatal", False, False, False)]
    assert _test_findings(_findings("sample_test.go", Language.GO, checked, Policy())) == ()
    assert _test_findings(_findings("sample_test.go", Language.GO, empty, Policy())) == (
        ("test.vacuous", 5, "error"),
    )
