"""Verify Java assertion superclass resolution respects member and top-level type shadowing."""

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


@pytest.mark.parametrize(
    "code",
    [
        pytest.param(
            "import org.junit.Assert;\n"
            "import org.junit.jupiter.api.Test;\n"
            "\n"
            "class Outer {\n"
            "  static class Assert {\n"
            "    static void assertSame(String expected, Object actual, Object detail) {\n"
            "      if (expected != actual) throw new AssertionError(detail);\n"
            "    }\n"
            "  }\n"
            "\n"
            "  static class SampleTest extends Assert {\n"
            "    @Test\n"
            "    void checkValue() {\n"
            '      Object status = "FAIL";\n'
            '      assertSame("OK", status, status);\n'
            '      this.assertSame("OK", status, status);\n'
            "    }\n"
            "  }\n"
            "}\n",
            id="enclosing-member-type",
        ),
        pytest.param(
            "import org.junit.Assert;\n"
            "import org.junit.jupiter.api.Test;\n"
            "\n"
            "class Outer {\n"
            "  static class Middle {\n"
            "    static class Assert {\n"
            "      static void assertSame(String expected, Object actual, Object detail) {\n"
            "        if (expected != actual) throw new AssertionError(detail);\n"
            "      }\n"
            "    }\n"
            "\n"
            "    static class SampleTest extends Assert {\n"
            "      @Test\n"
            "      void checkValue() {\n"
            '        Object status = "FAIL";\n'
            '        assertSame("OK", status, status);\n'
            '        this.assertSame("OK", status, status);\n'
            "      }\n"
            "    }\n"
            "  }\n"
            "}\n",
            id="nested-enclosing-member-type",
        ),
        pytest.param(
            "import org.junit.Assert;\n"
            "import org.junit.jupiter.api.Test;\n"
            "\n"
            "class Assert {\n"
            "  static void assertSame(String expected, Object actual, Object detail) {\n"
            "    if (expected != actual) throw new AssertionError(detail);\n"
            "  }\n"
            "}\n"
            "\n"
            "class SampleTest extends Assert {\n"
            "  @Test\n"
            "  void checkValue() {\n"
            '    Object status = "FAIL";\n'
            '    assertSame("OK", status, status);\n'
            '    this.assertSame("OK", status, status);\n'
            "  }\n"
            "}\n",
            id="top-level-type-declaration",
        ),
    ],
)
def test_shadowed_superclass_assertions_are_not_tautologies(code: str) -> None:
    assert _tautology_findings(code) == ()


@pytest.mark.parametrize(
    ("code", "expected_lines"),
    [
        pytest.param(
            "import org.junit.Assert;\n"
            "import org.junit.jupiter.api.Test;\n"
            "\n"
            "class RealTest extends Assert {\n"
            "  @Test\n"
            "  void check() {\n"
            '    assertSame("msg", x, x);\n'
            '    this.assertSame("msg", x, x);\n'
            "  }\n"
            "}\n",
            (7, 8),
            id="imported-superclass",
        ),
        pytest.param(
            "import org.junit.jupiter.api.Test;\n"
            "\n"
            "class Outer {\n"
            "  static class Assert {\n"
            "  }\n"
            "\n"
            "  static class SampleTest extends org.junit.Assert {\n"
            "    @Test\n"
            "    void check() {\n"
            '      assertSame("msg", x, x);\n'
            '      this.assertSame("msg", x, x);\n'
            "    }\n"
            "  }\n"
            "}\n",
            (10, 11),
            id="qualified-superclass",
        ),
    ],
)
def test_resolved_junit_assert_superclass_reports_tautologies(
    code: str, expected_lines: tuple[int, ...]
) -> None:
    assert _tautology_findings(code) == tuple(
        ("test.tautology", line, "error") for line in expected_lines
    )
