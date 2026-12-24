"""Behavioral contracts for assertions inside nested test declarations."""

import pytest

from pluvy.engine import check
from pluvy.languages.python.plugin import PythonLanguage
from pluvy.languages.python.test_syntax import PythonTestSyntax
from pluvy.policy.models import Policy
from pluvy.source import Language, Source

_TEST_PATHS = {
    Language.PYTHON: "tests/test_x.py",
    Language.JAVA: "SampleTest.java",
    Language.JAVASCRIPT: "sample.test.js",
    Language.TYPESCRIPT: "sample.test.ts",
    Language.TSX: "sample.test.tsx",
}

_PYTHON_NESTED = (
    "from unittest import TestCase\n"
    "def test_outer():\n"
    "    class Local(TestCase):\n"
    "        def test_inner(self):\n"
    "            self.assertEqual(1, 1)\n"
)

_JAVA_NESTED = (
    "class SampleTest {\n"
    "  @Test void outer() {\n"
    "    class Local { @Test void inner() { Assertions.assertEquals(1, 1); } }\n"
    "  }\n"
    "}\n"
)

_JAVASCRIPT_NESTED = (
    'import {test} from "node:test"; import assert from "node:assert";\n'
    'test("outer", async () => {\n'
    '  await test("inner", () => {\n'
    "    assert.equal(1, 1);\n"
    "  });\n"
    "});\n"
)

_PYTHON_DEFAULT_ARGUMENT = (
    "from unittest import TestCase\n"
    "class Suite(TestCase):\n"
    "    def test_outer(self):\n"
    "        class Local(TestCase):\n"
    "            def test_inner(self, check=lambda: self.assertEqual(1, 1)):\n"
    "                check()\n"
    "        Local('test_inner').test_inner()\n"
)

_JAVASCRIPT_DEFAULT_ARGUMENT = (
    'import {test} from "node:test";\n'
    'import assert from "node:assert";\n'
    'test("outer", async () => {\n'
    '  await test("inner", (t, check = () => assert.equal(1, 1)) => check());\n'
    "});\n"
)

_JAVASCRIPT_DEFAULT_MATCHER = (
    'import {test} from "node:test";\n'
    'test("outer", async () => {\n'
    '  await test("inner", (t, check = () => expect(x).toBeTruthy()) => check());\n'
    "});\n"
)


def _test_findings(language: Language, code: str) -> list[tuple[str, str, int, int]]:
    source = Source(_TEST_PATHS[language], code.encode(), language)
    return [
        (finding.rule, finding.message, finding.line, finding.column)
        for finding in check(source, Policy())
        if finding.rule.startswith("test.")
    ]


def test_python_nested_declaration_reports_inner_assertion_once() -> None:
    findings = _test_findings(Language.PYTHON, _PYTHON_NESTED)
    assert [(rule, line, column) for rule, _, line, column in findings] == [
        ("test.tautology", 5, 13)
    ]
    assert "Assertion in test_inner " in findings[0][1]
    assert "test_outer" not in findings[0][1]


def test_java_nested_declaration_reports_inner_assertion_once() -> None:
    findings = _test_findings(Language.JAVA, _JAVA_NESTED)
    assert [(rule, line, column) for rule, _, line, column in findings] == [
        ("test.tautology", 3, 40)
    ]
    assert "Assertion in inner " in findings[0][1]
    assert "outer" not in findings[0][1]


@pytest.mark.parametrize(
    "language",
    [Language.JAVASCRIPT, Language.TYPESCRIPT, Language.TSX],
    ids=["javascript", "typescript", "tsx"],
)
def test_javascript_nested_declaration_reports_inner_assertion_once(
    language: Language,
) -> None:
    findings = _test_findings(language, _JAVASCRIPT_NESTED)
    assert [(rule, line, column) for rule, _, line, column in findings] == [
        ("test.tautology", 4, 5)
    ]
    assert "Assertion in inner " in findings[0][1]
    assert "outer" not in findings[0][1]


def test_nested_declarations_attribute_own_assertions_to_nearest_declaration() -> None:
    code = (
        "def test_outer():\n"
        "    assert 1 == 1\n"
        "    class Local(TestCase):\n"
        "        def test_inner(self):\n"
        "            self.assertEqual(1, 1)\n"
    )
    findings = _test_findings(Language.PYTHON, code)
    assert [(rule, line, column) for rule, _, line, column in findings] == [
        ("test.tautology", 2, 5),
        ("test.tautology", 5, 13),
    ]
    assert "Assertion in test_outer " in findings[0][1]
    assert "Assertion in test_inner " in findings[1][1]


def test_three_level_nested_declarations_report_innermost_name() -> None:
    code = (
        'test("a", () => {\n'
        '  test("b", () => {\n'
        '    test("c", () => {\n'
        "      assert.equal(1, 1);\n"
        "    });\n"
        "  });\n"
        "});\n"
    )
    findings = _test_findings(Language.JAVASCRIPT, code)
    assert [(rule, line, column) for rule, _, line, column in findings] == [
        ("test.tautology", 4, 7)
    ]
    assert "Assertion in c " in findings[0][1]


def test_nested_non_declaration_closure_reports_outer_name() -> None:
    code = (
        'test("outer", () => {\n'
        "  const inner = () => {\n"
        "    assert.equal(1, 1);\n"
        "  };\n"
        "  inner();\n"
        "});\n"
    )
    findings = _test_findings(Language.JAVASCRIPT, code)
    assert [(rule, line, column) for rule, _, line, column in findings] == [
        ("test.tautology", 3, 5)
    ]
    assert "Assertion in outer " in findings[0][1]


def test_nested_assertion_still_counts_for_outer_declaration() -> None:
    root = (
        PythonLanguage()
        .parser.tree(Source(_TEST_PATHS[Language.PYTHON], _PYTHON_NESTED.encode(), Language.PYTHON))
        .root_node
    )
    syntax = PythonTestSyntax()
    declarations = syntax.declarations(root)
    assert [declaration.name for declaration in declarations] == ["test_outer", "test_inner"]
    assert len(syntax.assertions(declarations[0].node)) == 1


def test_python_nested_default_argument_assertion_belongs_to_outer() -> None:
    findings = _test_findings(Language.PYTHON, _PYTHON_DEFAULT_ARGUMENT)
    assert [(rule, line, column) for rule, _, line, column in findings] == [
        ("test.tautology", 5, 48)
    ]
    assert "Assertion in test_outer " in findings[0][1]


@pytest.mark.parametrize(
    "language",
    [Language.JAVASCRIPT, Language.TYPESCRIPT, Language.TSX],
    ids=["javascript", "typescript", "tsx"],
)
def test_javascript_nested_default_argument_assertion_belongs_to_outer(
    language: Language,
) -> None:
    findings = _test_findings(language, _JAVASCRIPT_DEFAULT_ARGUMENT)
    assert [(rule, line, column) for rule, _, line, column in findings] == [
        ("test.tautology", 4, 41)
    ]
    assert "Assertion in outer " in findings[0][1]


@pytest.mark.parametrize(
    "language",
    [Language.JAVASCRIPT, Language.TYPESCRIPT, Language.TSX],
    ids=["javascript", "typescript", "tsx"],
)
def test_javascript_nested_default_argument_matcher_belongs_to_outer(
    language: Language,
) -> None:
    findings = _test_findings(language, _JAVASCRIPT_DEFAULT_MATCHER)
    assert [(rule, line, column) for rule, _, line, column in findings] == [("test.vacuous", 3, 41)]
    assert "Assertion in outer " in findings[0][1]
