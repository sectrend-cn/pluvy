"""Behavioral contracts for call operands in mirrored tautology detection."""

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
    Language.RUST: "tests/sample.rs",
}
_JUNIT4_IMPORTS = (
    "import org.junit.Test;",
    "import static org.junit.Assert.*;",
)


def _tautologies(language: Language, code: str) -> list[tuple[str, int, str]]:
    source = Source(_TEST_PATHS[language], code.encode(), language)
    return [
        (finding.rule, finding.line, finding.severity)
        for finding in check(source, Policy())
        if finding.rule == "test.tautology"
    ]


def _lines(*numbers: int) -> list[tuple[str, int, str]]:
    return [("test.tautology", line, "error") for line in numbers]


def _python(statement: str) -> str:
    return f"def test_case():\n    {statement}\n"


def _javascript(statement: str) -> str:
    return f'test("case", () => {{\n  {statement}\n}});\n'


def _java(imports: tuple[str, ...], statement: str) -> str:
    header = "".join(f"{entry}\n" for entry in imports)
    return header + f"class SampleTest {{\n  @Test void checked() {{\n    {statement}\n  }}\n}}\n"


def _rust(statement: str) -> str:
    return f"#[test]\nfn checks() {{\n    {statement}\n}}\n"


@pytest.mark.parametrize(
    "code",
    [
        pytest.param(
            _python("values = iter((1, 2))\n    assert next(values) == next(values)"),
            id="repeated-read",
        ),
        pytest.param(_python("assert _run() == _run()"), id="run"),
        pytest.param(_python("assert self.service.run() == self.service.run()"), id="method"),
        pytest.param(_python("self.assertEqual(len(items), len(items))"), id="equal"),
        pytest.param(
            _python('self.assertEqual(service.run(), service.run(), "message")'),
            id="equal-message",
        ),
        pytest.param(_python("self.assertIs(x.m(), x.m())"), id="assert-is"),
        pytest.param(_python("assert (next(values)) == (next(values))"), id="parenthesized"),
    ],
)
def test_python_call_operands_are_not_tautologies(code: str) -> None:
    assert _tautologies(Language.PYTHON, code) == []


@pytest.mark.parametrize(
    "code",
    [
        pytest.param(_python("assert x == x"), id="variable"),
        pytest.param(_python("assert a.b == a.b"), id="attribute"),
        pytest.param(_python("assert True"), id="literal-true"),
        pytest.param(_python("assert items[0] == items[0]"), id="index"),
        pytest.param(_python("self.assertEqual(x, x)"), id="equal"),
        pytest.param(_python('self.assertEqual(a.b, a.b, "msg")'), id="equal-message"),
        pytest.param(_python("self.assertTrue(True)"), id="assert-true"),
    ],
)
def test_python_non_call_mirrors_remain_tautologies(code: str) -> None:
    assert _tautologies(Language.PYTHON, code) == _lines(2)


@pytest.mark.parametrize(
    "language",
    [Language.JAVASCRIPT, Language.TYPESCRIPT, Language.TSX],
    ids=["javascript", "typescript", "tsx"],
)
@pytest.mark.parametrize(
    "code",
    [
        pytest.param(_javascript("expect(next(values)).toBe(next(values));"), id="expect-to-be"),
        pytest.param(
            _javascript("expect(service.run()).toEqual(service.run());"),
            id="expect-to-equal",
        ),
        pytest.param(
            _javascript("expect(service.load()).toStrictEqual(service.load());"),
            id="expect-to-strict-equal",
        ),
        pytest.param(
            _javascript("assert.equal(service.run(), service.run());"),
            id="assert-equal",
        ),
        pytest.param(
            _javascript('assert.strictEqual(a.m(), a.m(), "message");'),
            id="assert-strict-equal-message",
        ),
        pytest.param(
            _javascript("assert.deepStrictEqual(f(), f());"),
            id="assert-deep-strict-equal",
        ),
        pytest.param(
            _javascript("expect(new Date()).toBe(new Date());"),
            id="expect-new",
        ),
        pytest.param(
            _javascript("expect((new Date())).toBe(new Date());"),
            id="expect-parenthesized-new",
        ),
        pytest.param(
            _javascript("assert.strictEqual(new Date(), new Date());"),
            id="assert-strict-equal-new",
        ),
    ],
)
def test_javascript_call_operands_are_not_tautologies(language: Language, code: str) -> None:
    assert _tautologies(language, code) == []


@pytest.mark.parametrize(
    "language",
    [Language.JAVASCRIPT, Language.TYPESCRIPT, Language.TSX],
    ids=["javascript", "typescript", "tsx"],
)
@pytest.mark.parametrize(
    "code",
    [
        pytest.param(_javascript("expect(x).toBe(x);"), id="expect-to-be"),
        pytest.param(_javascript("expect(a.b).toEqual(a.b);"), id="expect-to-equal"),
        pytest.param(_javascript("assert.equal(x, x);"), id="assert-equal"),
        pytest.param(_javascript("assert.strictEqual(a.b, a.b);"), id="assert-strict-equal"),
        pytest.param(
            _javascript("assert.strictEqual(v[0], v[0]);"), id="assert-strict-equal-index"
        ),
    ],
)
def test_javascript_non_call_mirrors_remain_tautologies(language: Language, code: str) -> None:
    assert _tautologies(language, code) == _lines(2)


@pytest.mark.parametrize(
    ("imports", "statement"),
    [
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertEquals;",),
            "assertEquals(service.run(), service.run());",
            id="equal",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertSame;",),
            "assertSame(a.m(), a.m());",
            id="same",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertEquals;",),
            'assertEquals(service.run(), service.run(), "message");',
            id="jupiter-message",
        ),
        pytest.param(
            ("import static org.junit.Assert.assertEquals;",),
            'assertEquals("message", service.run(), service.run());',
            id="junit4-message",
        ),
        pytest.param((), "assert service.run() == service.run();", id="assert-statement"),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertSame;",),
            "assertSame(new CTest(), new CTest());",
            id="same-new",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertEquals;",),
            "assertEquals(new CTest(), new CTest());",
            id="equal-new",
        ),
        pytest.param((), "assert new CTest() == new CTest();", id="assert-statement-new"),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertSame;",),
            "assertSame((new CTest()), new CTest());",
            id="same-parenthesized-new",
        ),
    ],
)
def test_java_call_operands_are_not_tautologies(imports: tuple[str, ...], statement: str) -> None:
    assert _tautologies(Language.JAVA, _java(imports, statement)) == []


@pytest.mark.parametrize(
    ("imports", "statement", "expected"),
    [
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertEquals;",),
            "assertEquals(x, x);",
            _lines(4),
            id="equal",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertSame;",),
            "assertSame(a.b, a.b);",
            _lines(4),
            id="same",
        ),
        pytest.param((), "assert x == x;", _lines(3), id="assert-statement"),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertTrue;",),
            "assertTrue(true);",
            _lines(4),
            id="assert-true",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertEquals;",),
            "assertEquals(a.b, a.b);",
            _lines(4),
            id="equal-attribute",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertSame;",),
            "assertSame(x, x);",
            _lines(4),
            id="same-variable",
        ),
    ],
)
def test_java_non_call_mirrors_remain_tautologies(
    imports: tuple[str, ...], statement: str, expected: list[tuple[str, int, str]]
) -> None:
    assert _tautologies(Language.JAVA, _java(imports, statement)) == expected


@pytest.mark.parametrize(
    "code",
    [
        pytest.param(_rust("assert_eq!(values.next(), values.next());"), id="method"),
        pytest.param(
            _rust("assert_eq!(pick::<u8, u8>(value), pick::<u8, u8>(value));"),
            id="turbofish",
        ),
        pytest.param(_rust("assert!(service.run() == service.run());"), id="assert-equality"),
        pytest.param(
            _rust("assert_eq!(Result::<i32, u8>::Ok(1), Result::<i32, u8>::Ok(1));"),
            id="tuple-variant",
        ),
        pytest.param(_rust("assert_eq!(Vec::<u8>::new(), Vec::<u8>::new());"), id="associated-fn"),
        pytest.param(
            _rust("debug_assert_eq!(values.next(), values.next());"),
            id="debug-equality",
        ),
        pytest.param(
            _rust("debug_assert!(service.run() == service.run());"),
            id="debug-assert-equality",
        ),
        pytest.param(_rust("assert_eq!((values.next()), (values.next()));"), id="parenthesized"),
    ],
)
def test_rust_call_operands_are_not_tautologies(code: str) -> None:
    assert _tautologies(Language.RUST, code) == []


@pytest.mark.parametrize(
    "code",
    [
        pytest.param(_rust("assert_eq!(x, x);"), id="variable"),
        pytest.param(_rust("assert!(x == x);"), id="assert-equality"),
        pytest.param(_rust("assert_eq!(v[0], v[0]);"), id="index"),
        pytest.param(_rust("assert_eq!(Point { x: 1 }, Point { x: 1 });"), id="struct-literal"),
        pytest.param(_rust("assert!(true);"), id="literal-true"),
    ],
)
def test_rust_non_call_mirrors_remain_tautologies(code: str) -> None:
    assert _tautologies(Language.RUST, code) == _lines(3)


_RUST_CALL_OPERANDS = (
    pytest.param("values.next()", id="method"),
    pytest.param("pick::<u8, u8>(value)", id="turbofish"),
    pytest.param("pick::<Vec<Vec<u8>>, u8>(value)", id="nested-turbofish"),
    pytest.param("Result::<i32, u8>::Ok(1)", id="tuple-variant"),
    pytest.param("Vec::<u8>::new()", id="associated-fn"),
    pytest.param("Vec::<Vec<u8>>::new()", id="nested-associated-fn"),
    pytest.param("f(1)(2)", id="chained-call"),
    pytest.param("(|| 1)()", id="closure-call"),
    pytest.param("self.f()", id="self-method"),
    pytest.param("arr[0].clone()", id="indexed-method"),
    pytest.param("x.0.clone()", id="tuple-field-method"),
    pytest.param("v.iter().next()", id="iterator-chain"),
)

_RUST_NON_CALL_OPERANDS = (
    pytest.param("x", id="variable"),
    pytest.param("v[0]", id="index"),
    pytest.param("Foo { a: 1 }", id="struct-literal"),
    pytest.param("(a, b)", id="tuple"),
    pytest.param("x > (y)", id="greater-than"),
    pytest.param("x >> (y)", id="right-shift"),
    pytest.param("x << (y)", id="left-shift"),
    pytest.param("x > y + 1", id="greater-than-sum"),
    pytest.param("&mut (x)", id="mutable-reference"),
    pytest.param("f() + 1", id="call-plus-one"),
    pytest.param("(f()) + 1", id="parenthesized-call-plus-one"),
    pytest.param("f().field", id="call-field"),
    pytest.param("f()[0]", id="call-index"),
    pytest.param("&f()", id="call-reference"),
    pytest.param("x as u8", id="cast"),
    pytest.param("if (x) { 1 } else { 2 }", id="conditional"),
    pytest.param('format!("{}", x)', id="macro-invocation"),
)


@pytest.mark.parametrize(
    "macro",
    ["assert_eq!", "debug_assert_eq!"],
    ids=["assert-eq", "debug-assert-eq"],
)
@pytest.mark.parametrize("operand", _RUST_CALL_OPERANDS)
def test_rust_equality_macro_call_operands_are_not_tautologies(macro: str, operand: str) -> None:
    assert _tautologies(Language.RUST, _rust(f"{macro}({operand}, {operand});")) == []


@pytest.mark.parametrize(
    "macro",
    ["assert_eq!", "debug_assert_eq!"],
    ids=["assert-eq", "debug-assert-eq"],
)
@pytest.mark.parametrize("operand", _RUST_NON_CALL_OPERANDS)
def test_rust_equality_macro_non_call_mirrors_remain_tautologies(macro: str, operand: str) -> None:
    assert _tautologies(Language.RUST, _rust(f"{macro}({operand}, {operand});")) == _lines(3)


@pytest.mark.parametrize(
    "macro",
    ["assert!", "debug_assert!"],
    ids=["assert", "debug-assert"],
)
@pytest.mark.parametrize("operand", _RUST_CALL_OPERANDS)
def test_rust_equality_assertion_call_operands_are_not_tautologies(
    macro: str, operand: str
) -> None:
    assert _tautologies(Language.RUST, _rust(f"{macro}({operand} == {operand});")) == []


@pytest.mark.parametrize(
    "macro",
    ["assert!", "debug_assert!"],
    ids=["assert", "debug-assert"],
)
@pytest.mark.parametrize("operand", _RUST_NON_CALL_OPERANDS)
def test_rust_equality_assertion_non_call_mirrors_remain_tautologies(
    macro: str, operand: str
) -> None:
    assert _tautologies(Language.RUST, _rust(f"{macro}({operand} == {operand});")) == _lines(3)


@pytest.mark.parametrize(
    ("imports", "statement"),
    [
        pytest.param((), "assert new int[0] == new int[0];", id="assert-array"),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertEquals;",),
            "assertEquals(new int[0], new int[0]);",
            id="equal-array",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertSame;",),
            "assertSame(new int[0], new int[0]);",
            id="same-array",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertSame;",),
            'assertSame(new int[0], new int[0], "message");',
            id="same-array-message",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertSame;",),
            "assertSame((new int[0]), new int[0]);",
            id="same-parenthesized-array",
        ),
    ],
)
def test_java_array_identity_operands_are_not_tautologies(
    imports: tuple[str, ...], statement: str
) -> None:
    assert _tautologies(Language.JAVA, _java(imports, statement)) == []


@pytest.mark.parametrize(
    ("imports", "statement", "expected"),
    [
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertEquals;",),
            "assertEquals(1, 1);",
            _lines(4),
            id="equal-integers",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertEquals;",),
            'assertEquals("a", "a");',
            _lines(4),
            id="equal-strings",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertTrue;",),
            "assertTrue(true);",
            _lines(4),
            id="assert-true",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertEquals;",),
            "assertEquals(x, x);",
            _lines(4),
            id="equal-variable",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertSame;",),
            "assertSame(a.b, a.b);",
            _lines(4),
            id="same-attribute",
        ),
        pytest.param((), "assert x == x;", _lines(3), id="assert-variable"),
    ],
)
def test_java_value_mirrors_remain_tautologies(
    imports: tuple[str, ...], statement: str, expected: list[tuple[str, int, str]]
) -> None:
    assert _tautologies(Language.JAVA, _java(imports, statement)) == expected


@pytest.mark.parametrize(
    "pattern",
    [
        pytest.param("assert {value} is {value}", id="is"),
        pytest.param("assert ({value} is {value})", id="parenthesized-is"),
        pytest.param("self.assertIs({value}, {value})", id="assert-is"),
        pytest.param('self.assertIs({value}, {value}, "message")', id="assert-is-message"),
        pytest.param("self.assertIs(({value}), ({value}))", id="assert-is-parenthesized"),
    ],
)
@pytest.mark.parametrize(
    "expression",
    [
        pytest.param("[]", id="list"),
        pytest.param("{}", id="dictionary"),
        pytest.param("{1}", id="set"),
        pytest.param("[1]", id="nonempty-list"),
        pytest.param("[x for x in y]", id="list-comprehension"),
        pytest.param("{k: v for k, v in y}", id="dictionary-comprehension"),
        pytest.param("{x for x in y}", id="set-comprehension"),
    ],
)
def test_python_identity_mutable_displays_are_not_tautologies(
    pattern: str, expression: str
) -> None:
    statement = pattern.format(value=expression)
    assert _tautologies(Language.PYTHON, _python(statement)) == []


@pytest.mark.parametrize(
    "statement",
    [
        pytest.param("assert [] == []", id="list-equality"),
        pytest.param("assert {} == {}", id="dictionary-equality"),
        pytest.param("assert {1} == {1}", id="set-equality"),
        pytest.param("assert [1] == [1]", id="nonempty-list-equality"),
        pytest.param("self.assertEqual([], [])", id="assert-equal-list"),
        pytest.param("self.assertEquals({}, {})", id="assertEquals-dictionary"),
        pytest.param("assert x == x", id="variable"),
        pytest.param("assert a.b == a.b", id="attribute"),
        pytest.param("assert True", id="literal-true"),
        pytest.param("self.assertTrue(True)", id="assert-true"),
        pytest.param("self.assertIs(x, x)", id="assert-is-variable"),
    ],
)
def test_python_value_mirrors_remain_tautologies(statement: str) -> None:
    assert _tautologies(Language.PYTHON, _python(statement)) == _lines(2)


@pytest.mark.parametrize(
    "language",
    [Language.JAVASCRIPT, Language.TYPESCRIPT, Language.TSX],
    ids=["javascript", "typescript", "tsx"],
)
@pytest.mark.parametrize(
    "statement",
    [
        pytest.param("assert.equal([], []);", id="equal-list"),
        pytest.param("assert.strictEqual({}, {});", id="strict-equal-dictionary"),
        pytest.param("assert.strictEqual([], []);", id="strict-equal-list"),
        pytest.param("assert.equal({}, {});", id="equal-dictionary"),
        pytest.param('assert.strictEqual([], [], "message");', id="strict-equal-message"),
        pytest.param("assert.equal(([]), []);", id="parenthesized"),
    ],
)
def test_javascript_identity_collection_literals_are_not_tautologies(
    language: Language, statement: str
) -> None:
    assert _tautologies(language, _javascript(statement)) == []


@pytest.mark.parametrize(
    "language",
    [Language.JAVASCRIPT, Language.TYPESCRIPT, Language.TSX],
    ids=["javascript", "typescript", "tsx"],
)
@pytest.mark.parametrize(
    "statement",
    [
        pytest.param("assert.deepEqual([], []);", id="deep-equal-list"),
        pytest.param("assert.deepStrictEqual({}, {});", id="deep-strict-equal-dictionary"),
        pytest.param("assert.equal(1, 1);", id="equal-integers"),
        pytest.param("assert.equal(x, x);", id="equal-variable"),
        pytest.param("assert.strictEqual(a.b, a.b);", id="strict-equal-attribute"),
        pytest.param("assert.strictEqual(v[0], v[0]);", id="strict-equal-index"),
        pytest.param("assertTrue(true);", id="assert-true"),
    ],
)
def test_javascript_value_mirrors_remain_tautologies(language: Language, statement: str) -> None:
    assert _tautologies(language, _javascript(statement)) == _lines(2)


@pytest.mark.parametrize(
    "statement",
    [
        pytest.param(
            "assertEquals(new Object[0], new Object[0]);",
            id="object-array",
        ),
        pytest.param(
            'assertEquals("msg", new Object[0], new Object[0]);',
            id="object-array-message",
        ),
        pytest.param(
            'assertEquals(new String[]{"x"}, new String[]{"x"});',
            id="string-array",
        ),
        pytest.param(
            'assertEquals("msg", new int[0][0], new int[0][0]);',
            id="nested-primitive-array-message",
        ),
        pytest.param(
            "assertEquals(new int[][]{{1}}, new int[][]{{1}});",
            id="nested-primitive-initializer-array",
        ),
        pytest.param(
            "assertEquals(new int[][]{}, new int[][]{});",
            id="nested-primitive-empty-array",
        ),
        pytest.param(
            'assertEquals("msg", new int[][]{}, new int[][]{});',
            id="nested-primitive-empty-array-message-first",
        ),
        pytest.param(
            "assertEquals(new int[0][0], new int[0][0]);",
            id="nested-primitive-sized-array",
        ),
    ],
)
def test_java_junit4_array_content_mirrors_are_tautologies(statement: str) -> None:
    assert _tautologies(Language.JAVA, _java(_JUNIT4_IMPORTS, statement)) == _lines(5)


@pytest.mark.parametrize(
    "statement",
    [
        pytest.param(
            'assertEquals(new Object[0], new Object[0], "msg");',
            id="object-array-message-last",
        ),
        pytest.param(
            'assertEquals(new int[0][0], new int[0][0], "msg");',
            id="nested-primitive-array-message-last",
        ),
        pytest.param(
            'assertEquals(new int[][]{{1}}, new int[][]{{1}}, "msg");',
            id="nested-primitive-initializer-array-message-last",
        ),
    ],
)
def test_java_message_last_array_content_mirrors_are_tautologies(statement: str) -> None:
    imports = ("import static org.junit.jupiter.api.Assertions.assertEquals;",)
    assert _tautologies(Language.JAVA, _java(imports, statement)) == _lines(4)


@pytest.mark.parametrize(
    ("imports", "statement"),
    [
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertSame;",),
            "assertSame(new Object[0], new Object[0]);",
            id="same-object-array",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertSame;",),
            'assertSame(new Object[0], new Object[0], "msg");',
            id="same-object-array-message-last",
        ),
        pytest.param(
            _JUNIT4_IMPORTS,
            'assertSame("msg", new Object[0], new Object[0]);',
            id="same-object-array-message-first",
        ),
        pytest.param((), "assert new Object[0] == new Object[0];", id="assert-object-array"),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertEquals;",),
            "assertEquals(new int[0], new int[0]);",
            id="equal-primitive-array",
        ),
        pytest.param(
            _JUNIT4_IMPORTS,
            'assertEquals("msg", new int[0], new int[0]);',
            id="equal-primitive-array-message-first",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertEquals;",),
            'assertEquals(new int[0], new int[0], "msg");',
            id="equal-primitive-array-message-last",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertEquals;",),
            "assertEquals(new int[]{1}, new int[]{1});",
            id="equal-primitive-initializer",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertEquals;",),
            "assertEquals(new int[]{a[0]}, new int[]{a[0]});",
            id="equal-primitive-initializer-element",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertSame;",),
            "assertSame(new int[][]{}, new int[][]{});",
            id="same-nested-primitive-empty-array",
        ),
        pytest.param(
            ("import static org.junit.jupiter.api.Assertions.assertSame;",),
            "assertSame(new int[0][0], new int[0][0]);",
            id="same-nested-primitive-sized-array",
        ),
    ],
)
def test_java_array_identity_and_primitive_array_equality_are_not_tautologies(
    imports: tuple[str, ...], statement: str
) -> None:
    assert _tautologies(Language.JAVA, _java(imports, statement)) == []
