"""Behavioral contracts for transparent parentheses around assertion operands."""

import pytest

from pluvy.engine import check
from pluvy.plugins.builtins import builtin_deletion_gate
from pluvy.policy.models import Policy
from pluvy.source import Language, Source

_TEST_PATHS = {
    Language.PYTHON: "tests/test_sample.py",
    Language.JAVA: "SampleTest.java",
    Language.JAVASCRIPT: "sample.test.js",
    Language.TYPESCRIPT: "sample.test.ts",
    Language.TSX: "sample.test.tsx",
    Language.RUST: "tests/sample.rs",
}

_PYTHON_PARENTHESIZED = """def test_parenthesized(value, a, b):
    assert (True)
    assert (value == value)
    assert ((value is value))
    assert (value) == (value)
    self.assertTrue((True))
    self.assertEqual((value), value)
    self.assertIs(value, (value))
"""

_JAVA_PARENTHESIZED = """class SampleTest {
  @Test
  void checked() {
    assert (true);
    assert ((x) == x);
    assert (x == (x));
    assertEquals((x), x);
    assertSame((x), x);
    assertTrue((true));
  }
}
"""

_JAVASCRIPT_PARENTHESIZED = """test("parentheses", () => {
  expect((true)).toBe(true);
  expect((value)).toBe(value);
  expect(((a))).toStrictEqual(a);
  assert.equal((x), x);
  assert((true));
});
"""

_JAVASCRIPT_BOUNDARIES = """test("boundaries", () => {
  expect((true)).not.toBe(true);
  expect((a)).toBe(b);
  assert.notEqual((x), x);
  assertFalse((true));
});
"""

_RUST_PARENTHESIZED = """#[test]
fn test_parenthesized() {
    assert!((true));
    assert!(((value == value)));
    assert_eq!((x), x);
    debug_assert!((true));
    debug_assert_eq!((x), (x));
    assert_ne!((x), x);
    debug_assert_ne!((x), x);
}
"""

_RUST_GENERIC_OPERANDS = """#[test]
fn test_generic_operands() {
    assert!(Result::<i32, u8>::Ok == Result::<i32, u8>::Ok);
    assert!((Result::<i32, u8>::Ok == Result::<i32, u8>::Ok));
    debug_assert!((Result::<i32, u8>::Ok == Result::<i32, u8>::Ok));
    assert_eq!((Result::<i32, u8>::Ok), Result::<i32, u8>::Ok);
    assert_eq!(Result::<i32, u8>::Ok, (Result::<i32, u8>::Ok));
    debug_assert_eq!((Result::<i32, u8>::Ok), Result::<i32, u8>::Ok);
    debug_assert_eq!(Result::<i32, u8>::Ok, (Result::<i32, u8>::Ok));
    assert_eq!(Result::<i32, u8>::Ok, (Result::<i32, u8>::Err));
    assert!((x == x));
}
"""

_RUST_TUPLE_AND_ARRAY_OPERANDS = """#[test]
fn test_shapes() {
    assert!((true,));
    assert!((true, false));
    assert_eq!((x, y), (x, z));
    debug_assert_eq!([x, y], [x, z]);
    assert_eq!(((x, 2)), (x, 3));
    assert_eq!((x, y), (x, y));
    assert!((x) == x);
    assert!(x == (x));
    assert!((a, b) == (a, b));
    assert!((a, b) == (a, c));
}
"""


def _integrity_findings(language: Language, code: str) -> list[tuple[str, int, str]]:
    source = Source(_TEST_PATHS[language], code.encode(), language)
    return [
        (finding.rule, finding.line, finding.severity)
        for finding in check(source, Policy())
        if finding.rule.startswith("test.")
    ]


def _tautologies(language: Language, code: str) -> list[tuple[str, int, str]]:
    return [
        finding for finding in _integrity_findings(language, code) if finding[0] == "test.tautology"
    ]


def _lines(*numbers: int) -> list[tuple[str, int, str]]:
    return [("test.tautology", line, "error") for line in numbers]


@pytest.mark.parametrize(
    ("language", "code", "expected"),
    [
        (Language.PYTHON, _PYTHON_PARENTHESIZED, _lines(2, 3, 4, 5, 6, 7, 8)),
        (Language.JAVA, _JAVA_PARENTHESIZED, _lines(4, 5, 6, 7, 8, 9)),
        (Language.JAVASCRIPT, _JAVASCRIPT_PARENTHESIZED, _lines(2, 3, 4, 5, 6)),
        (Language.TYPESCRIPT, _JAVASCRIPT_PARENTHESIZED, _lines(2, 3, 4, 5, 6)),
        (Language.TSX, _JAVASCRIPT_PARENTHESIZED, _lines(2, 3, 4, 5, 6)),
        (Language.RUST, _RUST_PARENTHESIZED, _lines(3, 4, 5, 6, 7)),
    ],
    ids=["python", "java", "javascript", "typescript", "tsx", "rust"],
)
def test_parenthesized_forms_report_the_same_tautologies(
    language: Language, code: str, expected: list[tuple[str, int, str]]
) -> None:
    assert _tautologies(language, code) == expected


@pytest.mark.parametrize(
    ("language", "code"),
    [
        (
            Language.PYTHON,
            """def test_boundaries(value, a, b):
    assert (value,)
    assert not (value == value)
    assert (a == b)
    self.assertFalse((True))
    self.assertNotEqual((value), value)
""",
        ),
        (
            Language.JAVA,
            """class SampleTest {
  @Test
  void boundaries() {
    assert (a == b);
    assert !(true);
    assertNotEquals((x), x);
  }
}
""",
        ),
        (Language.JAVASCRIPT, _JAVASCRIPT_BOUNDARIES),
        (Language.TYPESCRIPT, _JAVASCRIPT_BOUNDARIES),
        (Language.TSX, _JAVASCRIPT_BOUNDARIES),
        (
            Language.RUST,
            """#[test]
fn test_boundaries() {
    assert!((value,));
    assert!(!(true));
    assert!((a == b));
    assert_ne!((x), x);
    debug_assert_ne!(((x)), x);
}
""",
        ),
    ],
    ids=["python", "java", "javascript", "typescript", "tsx", "rust"],
)
def test_non_mirroring_parenthesized_forms_stay_outside_tautologies(
    language: Language, code: str
) -> None:
    assert _tautologies(language, code) == []


def test_rust_parenthesized_operands_keep_whole_tuple_and_array_bytes() -> None:
    assert _tautologies(Language.RUST, _RUST_TUPLE_AND_ARRAY_OPERANDS) == _lines(8, 9, 10, 11)


def test_rust_generic_operands_keep_turbofish_commas_inside_one_argument() -> None:
    assert _tautologies(Language.RUST, _RUST_GENERIC_OPERANDS) == _lines(3, 4, 5, 6, 7, 8, 9, 11)


@pytest.mark.parametrize(
    "language",
    [Language.JAVASCRIPT, Language.TYPESCRIPT, Language.TSX],
    ids=["javascript", "typescript", "tsx"],
)
def test_parenthesized_callbacks_remain_test_declarations(language: Language) -> None:
    code = (
        'test("arrow", (() => expect(1).toBe(1)));\n'
        'test("function", ((function () { expect(1).toBe(1); })));\n'
    )
    assert _tautologies(language, code) == _lines(1, 2)
    assert _integrity_findings(language, 'test("empty", (() => {}));\n') == [
        ("test.vacuous", 1, "error")
    ]


@pytest.mark.parametrize(
    ("language", "path"),
    [
        (Language.JAVASCRIPT, "sample.test.js"),
        (Language.TYPESCRIPT, "sample.test.ts"),
        (Language.TSX, "sample.test.tsx"),
    ],
    ids=["javascript", "typescript", "tsx"],
)
def test_parenthesized_callback_does_not_report_test_deletion(
    language: Language, path: str
) -> None:
    gate = builtin_deletion_gate()
    baseline = Source(
        path,
        b'test("x", () => {\n  expect(1).toBe(1);\n});\n',
        language,
    )
    current = Source(
        path,
        b'test("x", (() => {\n  expect(1).toBe(1);\n}));\n',
        language,
    )
    findings = gate.evaluate((), (baseline,), (current,), (path,), Policy())
    assert [finding for finding in findings if finding.rule == "test.deletion"] == []
