"""Verify Java assertion receivers respect visible lexical declarations."""

import pytest

from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.policy.models import Policy
from pluvy.source import Language, Source


def _tautology_findings(code: str) -> tuple[tuple[str, int, str], ...]:
    findings: tuple[Finding, ...] = check(
        Source("SampleTest.java", code.encode(), Language.JAVA), Policy()
    )
    return tuple(
        (finding.rule, finding.line, finding.severity)
        for finding in findings
        if finding.rule == "test.tautology"
    )


_CHECK_CLASS = (
    "  static class Check {\n"
    "    static void assertEquals(int x, int y, String m) {\n"
    "      if (x == y) throw new IllegalArgumentException(m);\n"
    "    }\n"
    "  }\n"
)


@pytest.mark.parametrize(
    "code",
    [
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    Check Assertions = new Check();\n"
            '    Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            id="local-variable",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n"
            "  @Test void verify() {\n"
            "    class Assertions {\n"
            "      static void assertEquals(int x, int y, String m) {\n"
            "        if (x == y) throw new IllegalArgumentException(m);\n"
            "      }\n"
            "    }\n"
            '    Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            id="local-class",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Check Assertions) {\n"
            '    Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            id="method-parameter",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Check... Assertions) {\n"
            '    Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            id="varargs-parameter",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  Check Assertions;\n"
            "  @Test void verify() {\n"
            '    Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            id="enclosing-field",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "interface SampleTest {\n" + _CHECK_CLASS + "  Check Assertions = new Check();\n"
            "  @Test default void verify() {\n"
            '    Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            id="interface-constant",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "record SampleTest(Check Assertions) {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            '    Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            id="record-component",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    try {\n"
            "      throw new Check();\n"
            "    } catch (Check Assertions) {\n"
            '      Assertions.assertEquals(1, 1, "m");\n'
            "    }\n"
            "  }\n"
            "}\n",
            id="catch-parameter",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Check[] items) {\n"
            "    for (Check Assertions : items) {\n"
            '      Assertions.assertEquals(1, 1, "m");\n'
            "    }\n"
            "  }\n"
            "}\n",
            id="enhanced-for-variable",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    for (Check Assertions = new Check(); Assertions != null; Assertions = null) {\n"
            '      Assertions.assertEquals(1, 1, "m");\n'
            "    }\n"
            "  }\n"
            "}\n",
            id="for-init-variable",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    Runnable body = (Check Assertions) -> {\n"
            '      Assertions.assertEquals(1, 1, "m");\n'
            "    };\n"
            "  }\n"
            "}\n",
            id="typed-lambda-parameter",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    Runnable body = Assertions -> {\n"
            '      Assertions.assertEquals(1, 1, "m");\n'
            "    };\n"
            "  }\n"
            "}\n",
            id="inferred-lambda-single-parameter",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    try (Check Assertions = new Check()) {\n"
            '      Assertions.assertEquals(1, 1, "m");\n'
            "    }\n"
            "  }\n"
            "}\n",
            id="try-with-resources-variable",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    Runnable body = (Assertions) -> {\n"
            '      Assertions.assertEquals(1, 1, "m");\n'
            "    };\n"
            "  }\n"
            "}\n",
            id="inferred-lambda-parameter",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    Runnable body = (Assertions, i) -> {\n"
            '      Assertions.assertEquals(1, 1, "m");\n'
            "    };\n"
            "  }\n"
            "}\n",
            id="inferred-lambda-parameters",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(int value) {\n"
            "    switch (value) {\n"
            "      case 1:\n"
            "        Check Assertions = new Check();\n"
            '        Assertions.assertEquals(1, 1, "m");\n'
            "        break;\n"
            "    }\n"
            "  }\n"
            "}\n",
            id="switch-group-variable",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(int value) {\n"
            "    switch (value) {\n"
            "      case 1:\n"
            "        class Assertions {\n"
            "          static void assertEquals(int x, int y, String m) {\n"
            "            if (x == y) throw new IllegalArgumentException(m);\n"
            "          }\n"
            "        }\n"
            '        Assertions.assertEquals(1, 1, "m");\n'
            "        break;\n"
            "    }\n"
            "  }\n"
            "}\n",
            id="switch-group-local-class",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    enum E {\n"
            "      Assertions;\n"
            "      void run() {\n"
            '        Assertions.assertEquals(1, 1, "m");\n'
            "      }\n"
            "    }\n"
            "  }\n"
            "}\n",
            id="enum-constant",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    enum E {\n"
            "      X {\n"
            "        void run() {\n"
            '          Assertions.assertEquals(1, 1, "m");\n'
            "        }\n"
            "      };\n"
            "      Check Assertions = new Check();\n"
            "    }\n"
            "  }\n"
            "}\n",
            id="enum-field-in-constant-body",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x) {\n"
            "    if (x instanceof Check Assertions) {\n"
            '      Assertions.assertEquals(1, 1, "m");\n'
            "    }\n"
            "  }\n"
            "}\n",
            id="instanceof-if-branch",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x) {\n"
            "    while (x instanceof Check Assertions) {\n"
            '      Assertions.assertEquals(1, 1, "m");\n'
            "    }\n"
            "  }\n"
            "}\n",
            id="instanceof-while-body",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x) {\n"
            "    Object result = x instanceof Check Assertions ? "
            'Assertions.assertEquals(1, 1, "m") : null;\n'
            "  }\n"
            "}\n",
            id="instanceof-ternary-consequence",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n"
            + _CHECK_CLASS
            + "  @Test void verify(Object x, boolean flag) {\n"
            "    if (flag && x instanceof Check Assertions && "
            'Assertions.assertEquals(1, 1, "m")) { }\n'
            "  }\n"
            "}\n",
            id="instanceof-and-right-operand",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x) {\n"
            "    switch (x) {\n"
            '      case Check Assertions -> Assertions.assertEquals(1, 1, "m");\n'
            "      default -> { }\n"
            "    }\n"
            "  }\n"
            "}\n",
            id="switch-arrow-pattern-rule",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x) {\n"
            "    switch (x) {\n"
            "      case Check Assertions:\n"
            '        Assertions.assertEquals(1, 1, "m");\n'
            "        break;\n"
            "      default:\n"
            "        break;\n"
            "    }\n"
            "  }\n"
            "}\n",
            id="switch-group-pattern-label",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x) {\n"
            "    switch (x) {\n"
            "      case Check Assertions when "
            'Assertions.assertEquals(1, 1, "m") -> { }\n'
            "      default -> { }\n"
            "    }\n"
            "  }\n"
            "}\n",
            id="switch-guard-label-binding",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x, Object y) {\n"
            "    switch (x) {\n"
            "      case Check other when y instanceof Check Assertions -> "
            'Assertions.assertEquals(1, 1, "m");\n'
            "      default -> { }\n"
            "    }\n"
            "  }\n"
            "}\n",
            id="switch-guard-binding-in-body",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x, Object y) {\n"
            "    switch (x) {\n"
            "      case Check other when y instanceof Check Assertions:\n"
            '        Assertions.assertEquals(1, 1, "m");\n'
            "        break;\n"
            "      default:\n"
            "        break;\n"
            "    }\n"
            "  }\n"
            "}\n",
            id="switch-group-guard-binding-in-body",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x) {\n"
            "    for (; x instanceof Check Assertions; "
            'x = null, Assertions.assertEquals(1, 1, "m")) {\n'
            '      Assertions.assertSame(1, 1, "m");\n'
            "    }\n"
            "  }\n"
            "}\n",
            id="for-condition-body-and-update",
        ),
    ],
)
def test_shadowed_assertion_receivers_are_not_tautologies(code: str) -> None:
    assert _tautology_findings(code) == ()


@pytest.mark.parametrize(
    ("code", "expected_lines"),
    [
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    {\n"
            "      Check Assertions = new Check();\n"
            "    }\n"
            '    Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            (13,),
            id="previous-block-declaration",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            '    Assertions.assertEquals(1, 1, "m");\n'
            "    Check Assertions = new Check();\n"
            "  }\n"
            "}\n",
            (10,),
            id="later-declaration-in-block",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    Check Assertions = new Check();\n"
            '    org.junit.jupiter.api.Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            (11,),
            id="qualified-receiver-with-local-variable",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    Check other = new Check();\n"
            '    Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            (11,),
            id="different-name-local-variable",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    Runnable body = (Check Assertions) -> { };\n"
            '    Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            (11,),
            id="lambda-scope-ended",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    try {\n"
            "      throw new Check();\n"
            "    } catch (Check Assertions) {\n"
            "    }\n"
            '    Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            (14,),
            id="catch-scope-ended",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n"
            "  @Test void verify() {\n"
            '    Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            (5,),
            id="unshadowed-imported-receiver",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    for (Runnable Assertions : new Runnable[] { "
            '() -> Assertions.assertEquals(1, 1, "m") }) { }\n'
            "  }\n"
            "}\n",
            (10,),
            id="enhanced-for-iterable-expression",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    for (Runnable a = () -> "
            'Assertions.assertEquals(1, 1, "m"), Assertions = a; ; ) { break; }\n'
            "  }\n"
            "}\n",
            (10,),
            id="for-init-earlier-declarator",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    try (Runnable a = () -> "
            'Assertions.assertEquals(1, 1, "m"); Runnable Assertions = a) { }\n'
            "  }\n"
            "}\n",
            (10,),
            id="resource-earlier-initializer",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify() {\n"
            "    try (Check Assertions = new Check()) {\n"
            "    } catch (Exception e) {\n"
            '      Assertions.assertEquals(1, 1, "m");\n'
            "    } finally {\n"
            '      Assertions.assertEquals(1, 1, "m");\n'
            "    }\n"
            "  }\n"
            "}\n",
            (12, 14),
            id="resource-scope-excludes-catch-and-finally",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x) {\n"
            "    if (x instanceof Check Assertions) {\n"
            "    } else {\n"
            '      Assertions.assertEquals(1, 1, "m");\n'
            "    }\n"
            "  }\n"
            "}\n",
            (12,),
            id="instanceof-else-branch",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x) {\n"
            "    if (x instanceof Check Assertions) { }\n"
            '    Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            (11,),
            id="instanceof-after-if",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n"
            + _CHECK_CLASS
            + "  @Test void verify(Object x, boolean flag) {\n"
            "    if (flag || x instanceof Check Assertions) {\n"
            '      Assertions.assertEquals(1, 1, "m");\n'
            "    }\n"
            "  }\n"
            "}\n",
            (11,),
            id="instanceof-or-condition",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x) {\n"
            "    if (!(x instanceof Check Assertions)) {\n"
            '      Assertions.assertEquals(1, 1, "m");\n'
            "    }\n"
            "  }\n"
            "}\n",
            (11,),
            id="instanceof-negated-condition",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x) {\n"
            "    Object result = x instanceof Check Assertions ? null : "
            'Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            (10,),
            id="instanceof-ternary-alternative",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x) {\n"
            "    switch (x) {\n"
            "      case Check Assertions -> { }\n"
            '      default -> Assertions.assertEquals(1, 1, "m");\n'
            "    }\n"
            "  }\n"
            "}\n",
            (12,),
            id="switch-arrow-following-rule",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x) {\n"
            "    switch (x) {\n"
            "      case Check Assertions:\n"
            "        break;\n"
            "      default:\n"
            '        Assertions.assertEquals(1, 1, "m");\n'
            "        break;\n"
            "    }\n"
            "  }\n"
            "}\n",
            (14,),
            id="switch-group-following-branch",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x) {\n"
            "    switch (x) {\n"
            "      case Check Assertions -> { }\n"
            "    }\n"
            '    Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            (13,),
            id="after-switch",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x) {\n"
            "    for (; x instanceof Check Assertions; ) { }\n"
            '    Assertions.assertEquals(1, 1, "m");\n'
            "  }\n"
            "}\n",
            (11,),
            id="after-for",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Assertions;\n"
            "import org.junit.jupiter.api.Test;\n"
            "class SampleTest {\n" + _CHECK_CLASS + "  @Test void verify(Object x) {\n"
            '    for (Assertions.assertEquals(1, 1, "m"); '
            "x instanceof Check Assertions; ) { }\n"
            "  }\n"
            "}\n",
            (10,),
            id="for-init-precedes-pattern",
        ),
    ],
)
def test_visible_or_qualified_assertion_receivers_report_tautologies(
    code: str, expected_lines: tuple[int, ...]
) -> None:
    assert _tautology_findings(code) == tuple(
        ("test.tautology", line, "error") for line in expected_lines
    )
