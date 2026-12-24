"""Behavioral contracts for failure messages and wrapped operands in assertions."""

import pytest

from pluvy.engine import check
from pluvy.policy.models import Policy
from pluvy.source import Language, Source

_TEST_PATHS = {
    Language.PYTHON: "tests/test_sample.py",
    Language.JAVA: "SampleTest.java",
    Language.JAVASCRIPT: "sample.test.js",
    Language.TYPESCRIPT: "sample.test.ts",
    Language.TSX: "sample.test.tsx",
}

_PYTHON_FAILURE_MESSAGES = """from unittest import TestCase
class Audit(TestCase):
    def test_total(self) -> None:
        self.assertEqual(1, 1, "total")
        self.assertIs(None, None, msg="same")
"""

_JAVA_FAILURE_MESSAGES = """import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.Assertions;
class CartTest {
    @Test void total() {
        Assertions.assertEquals(1, 1, "total");
        Assertions.assertSame(this, this, "same");
    }
}
"""

_JAVASCRIPT_FAILURE_MESSAGES = """import { test } from "node:test";
import assert from "node:assert";
test("total", () => {
  assert.equal(1, 1, "total");
  assert.strictEqual(1, 1, "total");
  assert.deepEqual(1, 1, "total");
  assert.deepStrictEqual(1, 1, "total");
});
"""


def _tautologies(language: Language, code: str) -> list[tuple[str, int, str]]:
    source = Source(_TEST_PATHS[language], code.encode(), language)
    return [
        (finding.rule, finding.line, finding.severity)
        for finding in check(source, Policy())
        if finding.rule == "test.tautology"
    ]


def _lines(*numbers: int) -> list[tuple[str, int, str]]:
    return [("test.tautology", line, "error") for line in numbers]


@pytest.mark.parametrize(
    ("language", "code", "expected"),
    [
        (Language.PYTHON, _PYTHON_FAILURE_MESSAGES, _lines(4, 5)),
        (Language.JAVA, _JAVA_FAILURE_MESSAGES, _lines(5, 6)),
        (Language.JAVASCRIPT, _JAVASCRIPT_FAILURE_MESSAGES, _lines(4, 5, 6, 7)),
        (Language.TYPESCRIPT, _JAVASCRIPT_FAILURE_MESSAGES, _lines(4, 5, 6, 7)),
        (Language.TSX, _JAVASCRIPT_FAILURE_MESSAGES, _lines(4, 5, 6, 7)),
    ],
    ids=["python", "java", "javascript", "typescript", "tsx"],
)
def test_positive_equality_failure_messages_report_tautologies(
    language: Language, code: str, expected: list[tuple[str, int, str]]
) -> None:
    assert _tautologies(language, code) == expected


@pytest.mark.parametrize(
    ("language", "code"),
    [
        (
            Language.PYTHON,
            """def test_boundaries(a, b, x, delta):
    self.assertNotEqual(1, 1, "m")
    self.assertFalse(True, "m")
    self.assertTrue(True, "m")
    self.assertTrue(True, msg="m")
    self.assertEqual(a, b, "m")
    self.assertEqual(x, x, delta)
""",
        ),
        (
            Language.JAVA,
            """class SampleTest {
  @Test
  void boundaries() {
    Assertions.assertNotEquals(1, 1, "m");
    Assertions.assertTrue(true, "m");
    Assertions.assertEquals(1.0, 1.0, 0.0, "m");
    Assertions.assertEquals(1.0, 1.0, 0.0);
    Assertions.assertEquals(value, 42, "m");
  }
}
""",
        ),
        (
            Language.JAVASCRIPT,
            """test("boundaries", () => {
  assert.notEqual(x, x, "m");
  assertFalse(true, "m");
  assert(true, "m");
  assert.equal(x, x, value);
  assert.equal(x, x, "m", "extra");
});
""",
        ),
    ],
    ids=["python", "java", "javascript"],
)
def test_message_argument_boundaries_stay_outside_tautologies(
    language: Language, code: str
) -> None:
    assert _tautologies(language, code) == []


def test_python_keyword_argument_does_not_hide_mirrored_operands() -> None:
    code = "def test_x(x):\n    self.assertEqual(x, x, delta=0.1)\n"
    assert _tautologies(Language.PYTHON, code) == _lines(2)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (
            """def test_total() -> None:
    assert (1 ==  # expected
            1)
""",
            _lines(2),
        ),
        (
            """def test_x() -> None:
    assert 2 == \\
        2
    assert \\
        True
""",
            _lines(2, 4),
        ),
        (
            """from unittest import TestCase
class Audit(TestCase):
    def test_total(self) -> None:
        self.assertEqual(1, \\
            1)
        self.assertTrue(\\
            True)
""",
            _lines(4, 6),
        ),
        (
            """def test_x():
    assert 1 == 1, "msg"
""",
            _lines(2),
        ),
        (
            """def test_x():
    assert 1 == 1, \\
        "msg"
""",
            _lines(2),
        ),
        (
            """def test_x():
    assert 1 == 1  # comment
""",
            _lines(2),
        ),
    ],
    ids=[
        "parenthesized-comment",
        "explicit-continuation",
        "call-arguments-continuation",
        "single-line-message",
        "wrapped-message",
        "trailing-comment",
    ],
)
def test_python_wrapped_assertions_report_at_statement_lines(
    code: str, expected: list[tuple[str, int, str]]
) -> None:
    assert _tautologies(Language.PYTHON, code) == expected


@pytest.mark.parametrize(
    "code",
    [
        """def test_x(value):
    assert (value, \\
        )
""",
        """def test_x(value):
    assert (value,  # comment
    )
""",
        """def test_x(a, b):
    assert a == b == a  # comment
""",
        """def test_x(a):
    assert not (a == a)
""",
    ],
    ids=["tuple-continuation", "tuple-comment", "chain-comment", "negated"],
)
def test_python_wrapped_boundaries_stay_outside_tautologies(code: str) -> None:
    assert _tautologies(Language.PYTHON, code) == []


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (
            """import org.junit.Assert;
class SampleTest {
  @Test void total(String result) {
    Assert.assertEquals(result, result, "OK");
  }
}
""",
            [],
        ),
        (
            """import static org.junit.Assert.assertSame;
class SampleTest {
  @Test void total(String result) {
    assertSame(result, result, "OK");
  }
}
""",
            [],
        ),
        (
            """import org.junit.jupiter.api.Assertions;
class SampleTest {
  @Test void total() {
    Assertions.assertEquals(1, 1, "total");
  }
}
""",
            _lines(4),
        ),
        (
            """import static org.junit.jupiter.api.Assertions.assertEquals;
class SampleTest {
  @Test void total(String result) {
    assertEquals(result, result, "OK");
  }
}
""",
            _lines(4),
        ),
        (
            """import org.junit.jupiter.api.Test;
import static org.junit.Assert.assertEquals;
class SampleTest {
  @Test void total(String status) {
    assertEquals(status, status, "OK");
  }
}
""",
            [],
        ),
        (
            """import static org.junit.jupiter.api.Assertions.*;
class SampleTest {
  @Test void total(String result) {
    assertEquals(result, result, "OK");
  }
}
""",
            _lines(4),
        ),
        (
            """import static org.junit.Assert.*;
class SampleTest {
  @Test void total(String result) {
    assertEquals(result, result, "OK");
  }
}
""",
            [],
        ),
        (
            """import static org.junit.Assert.*;
class SampleTest {
  @Test void total(String result) {
    assertEquals("OK", result, result);
  }
}
""",
            _lines(4),
        ),
        (
            """class SampleTest {
  @Test void total(String result) {
    assertEquals(result, result, "OK");
  }
}
""",
            [],
        ),
        (
            """import static com.example.Helpers.assertEquals;
class SampleTest {
  @Test void total(String result) {
    assertEquals(result, result, "OK");
  }
}
""",
            [],
        ),
        (
            """class SampleTest {
  @Test void total(String result) {
    assertEquals(result, result);
  }
}
""",
            _lines(3),
        ),
        (
            """import static org.junit.Assert.assertEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
class SampleTest {
  @Test void total(String result) {
    assertEquals(result, result, "OK");
  }
}
""",
            [],
        ),
        (
            """import junit.framework.TestCase;
import static org.junit.jupiter.api.Assertions.assertEquals;
class SampleTest extends TestCase {
  @Test void total(String status) {
    assertEquals(status, status, "OK");
  }
}
""",
            [],
        ),
        (
            """import junit.framework.TestCase;
import static org.junit.Assert.assertEquals;
class SampleTest extends TestCase {
  @Test void total(String result) {
    assertEquals("OK", result, result);
  }
}
""",
            _lines(5),
        ),
        (
            """import junit.framework.TestCase;
class SampleTest extends TestCase {
  @Test void total(String result) {
    assertEquals(result, result, "OK");
  }
}
""",
            [],
        ),
        (
            """import junit.framework.TestCase;
class SampleTest extends TestCase {
  @Test void total(String result) {
    this.assertEquals(result, result, "OK");
  }
}
""",
            [],
        ),
        (
            """class SampleTest {
  @Test void total(String result) {
    org.junit.Assert.assertEquals(result, result, "OK");
  }
}
""",
            [],
        ),
        (
            """class SampleTest {
  @Test void total(String result) {
    org.junit.jupiter.api.Assertions.assertEquals(result, result, "OK");
  }
}
""",
            _lines(3),
        ),
        (
            """import static org.junit.Assert.assertEquals;
class SampleTest {
  @Test void total() {
    assertEquals(1.0, 1.0, 0.0);
  }
}
""",
            [],
        ),
        (
            """import static org.junit.Assert.assertEquals;
class SampleTest {
  @Test void total() {
    assertEquals("OK", 1.0, 1.0, 0.0);
  }
}
""",
            [],
        ),
        (
            """import org.junit.jupiter.api.Assertions.*;
class SampleTest {
  @Test void total(String result) {
    Assertions.assertEquals(result, result, "OK");
    assertEquals(result, result, "OK");
  }
}
""",
            [],
        ),
    ],
    ids=[
        "junit4-explicit-receiver",
        "junit4-static-same",
        "jupiter-explicit-receiver",
        "jupiter-static-import",
        "jupiter-annotation-junit4-static",
        "jupiter-wildcard-static",
        "junit4-wildcard-message-last",
        "junit4-wildcard-message-first",
        "unresolved-bare",
        "unresolved-helper-import",
        "unresolved-two-arguments",
        "conflicting-member-imports",
        "extends-testcase-jupiter-static",
        "extends-testcase-junit4-static-agrees",
        "extends-testcase-message-last",
        "this-extends-testcase-message-last",
        "qualified-junit4",
        "qualified-jupiter",
        "junit4-delta",
        "junit4-four-arguments",
        "nonstatic-wildcard-ignored",
    ],
)
def test_java_equality_assertions_follow_resolved_assertion_api(
    code: str, expected: list[tuple[str, int, str]]
) -> None:
    assert _tautologies(Language.JAVA, code) == expected


@pytest.mark.parametrize(
    "code",
    [
        """import org.junit.Assert;
class SampleTest {
  @Test void total(String result) {
    Assert.assertEquals("OK", result, result);
  }
}
""",
        """import org.junit.Assert;
class SampleTest {
  @Test void total(String result) {
    Assert.assertSame("OK", result, result);
  }
}
""",
        """import static org.junit.Assert.assertEquals;
class SampleTest {
  @Test void total(String result) {
    assertEquals("OK", result, result);
  }
}
""",
        """import static org.junit.Assert.assertSame;
class SampleTest {
  @Test void total(String result) {
    assertSame("OK", result, result);
  }
}
""",
        """import junit.framework.TestCase;
class SampleTest extends TestCase {
  @Test void total(String result) {
    assertEquals("OK", result, result);
  }
}
""",
        """import junit.framework.TestCase;
class SampleTest extends TestCase {
  @Test void total(String result) {
    assertSame("OK", result, result);
  }
}
""",
        """import junit.framework.TestCase;
class SampleTest extends TestCase {
  @Test void total(String result) {
    this.assertEquals("OK", result, result);
  }
}
""",
        """import junit.framework.TestCase;
class SampleTest extends TestCase {
  @Test void total(String result) {
    this.assertSame("OK", result, result);
  }
}
""",
    ],
    ids=[
        "explicit-assertEquals",
        "explicit-assertSame",
        "static-assertEquals",
        "static-assertSame",
        "inherited-assertEquals",
        "inherited-assertSame",
        "this-assertEquals",
        "this-assertSame",
    ],
)
def test_java_junit4_message_first_mirrors_report_tautologies(code: str) -> None:
    assert _tautologies(Language.JAVA, code) == _lines(4)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (
            """class SampleTest extends junit.framework.TestCase {
  @Test void total(String result) {
    assertEquals(result, result, "OK");
    assertEquals("OK", result, result);
  }
}
""",
            _lines(4),
        ),
        (
            """import static org.junit.jupiter.api.Assertions.assertEquals;
class SampleTest extends junit.framework.TestCase {
  @Test void total(String result) {
    assertEquals(result, result, "OK");
    assertEquals("OK", result, result);
  }
}
""",
            [],
        ),
        (
            """import junit.framework.TestCase;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
class OuterTest extends TestCase {
  @Nested class Inner {
    @Test void status(String result) {
      assertEquals(result, result, "OK");
      assertEquals("OK", result, result);
    }
  }
}
""",
            _lines(8),
        ),
        (
            """import junit.framework.TestCase;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.assertEquals;
class OuterTest extends TestCase {
  @Nested class Inner {
    @Test void status(String result) {
      assertEquals(result, result, "OK");
      assertEquals("OK", result, result);
    }
  }
}
""",
            [],
        ),
        (
            """import junit.framework.TestCase;
import static org.junit.jupiter.api.Assertions.assertEquals;
class LocalTest {
  @Test void status() {
    class Legacy extends TestCase {
      void verify(String result) {
        assertEquals(result, result, "OK");
        assertEquals("OK", result, result);
      }
    }
    new Legacy().verify("OK");
  }
}
""",
            [],
        ),
        (
            """import junit.framework.TestCase;
class LocalTest {
  @Test void status() {
    class Legacy extends TestCase {
      void verify(String result) {
        assertEquals(result, result, "OK");
        assertEquals("OK", result, result);
      }
    }
    new Legacy().verify("OK");
  }
}
""",
            _lines(7),
        ),
        (
            """class SampleTest extends junit.framework.TestCase {
  @Test void total(String result) {
    this.assertEquals(result, result, "OK");
    this.assertEquals("OK", result, result);
  }
}
""",
            _lines(4),
        ),
        (
            """import junit.framework.TestCase;
import org.junit.jupiter.api.Assertions;
class SampleTest extends TestCase {
  @Test void total(String result) {
    Assertions.assertEquals(result, result, "OK");
    org.junit.Assert.assertEquals(result, result, "OK");
    org.junit.jupiter.api.Assertions.assertEquals(result, result, "OK");
  }
}
""",
            _lines(5, 7),
        ),
        (
            """import junit.framework.TestCase;
class SampleTest extends TestCase {
  @Test void total(String result) {
    new Runnable() {
      public void run() {
        assertEquals(result, result, "OK");
        assertEquals("OK", result, result);
      }
    };
  }
}
""",
            [],
        ),
        (
            """import static org.junit.jupiter.api.Assertions.assertEquals;
class SampleTest {
  @Test void total(String result) {
    new Runnable() {
      public void run() {
        assertEquals(result, result, "OK");
      }
    };
  }
}
""",
            [],
        ),
        (
            """import junit.framework.TestCase;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
class OuterTest extends TestCase {
  @Nested class Inner {
    @Test void status(String result) {
      this.assertEquals("OK", result, result);
    }
  }
}
""",
            [],
        ),
        (
            """import junit.framework.TestCase;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.assertEquals;
class LocalTest {
  @Test void status(String result) {
    class Legacy extends TestCase {
      void verify(String result) {
        assertEquals(result, result, "OK");
      }
    }
    assertEquals(result, result, "OK");
  }
}
""",
            _lines(11),
        ),
        (
            """import junit.framework.TestCase;
import org.junit.jupiter.api.Test;
class SampleTest extends TestCase {
  @Test void total(String result) {
    Runnable first = () -> assertEquals(result, result, "OK");
    Runnable second = () -> assertEquals("OK", result, result);
  }
}
""",
            _lines(6),
        ),
        (
            """import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.assertEquals;
class SampleTest extends BaseTest {
  @Test void total(String result) {
    assertEquals(result, result, "OK");
  }
}
""",
            [],
        ),
    ],
    ids=[
        "fully-qualified-superclass",
        "fully-qualified-superclass-jupiter-static",
        "nested-inner-class",
        "nested-inner-class-jupiter-static",
        "local-class-jupiter-static",
        "local-class",
        "this-qualified-superclass",
        "explicit-receivers",
        "anonymous-class-body",
        "anonymous-class-body-jupiter-static",
        "this-nested-inner-nearest-only",
        "same-method-local-and-outer-calls",
        "lambda-keeps-enclosing-class",
        "unknown-superclass-overrides-static-import",
    ],
)
def test_java_inherited_assertion_sources_follow_enclosing_class_chain(
    code: str, expected: list[tuple[str, int, str]]
) -> None:
    assert _tautologies(Language.JAVA, code) == expected


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (
            """class SampleTest extends BaseTest {
  @Test void total(String result) {
    assertEquals(result, result, "OK");
    assertEquals(result, result);
  }
}
""",
            _lines(4),
        ),
        (
            """import com.x.BaseTest;
class SampleTest extends BaseTest {
  @Test void total(String result) {
    assertEquals(result, result, "OK");
    assertEquals(result, result);
  }
}
""",
            _lines(5),
        ),
        (
            """class SampleTest extends BaseTest<String> {
  @Test void total(String result) {
    assertEquals(result, result, "OK");
    assertEquals(result, result);
  }
}
""",
            _lines(4),
        ),
    ],
    ids=["unimported-short-name", "imported-short-name", "generic-superclass"],
)
def test_java_unknown_superclasses_leave_three_argument_sources_unresolved(
    code: str, expected: list[tuple[str, int, str]]
) -> None:
    assert _tautologies(Language.JAVA, code) == expected
