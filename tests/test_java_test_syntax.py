"""Behavioral contracts for Java test annotations and assert statement comments."""

import pytest

from pluvy.engine import check
from pluvy.policy.models import Policy
from pluvy.source import Language, Source


def _findings(code: str) -> list[tuple[str, int, str]]:
    source = Source("SampleTest.java", code.encode(), Language.JAVA)
    return [
        (finding.rule, finding.line, finding.severity)
        for finding in check(source, Policy())
        if finding.rule.startswith("test.")
    ]


def _block(statement: str) -> str:
    return f"class SampleTest {{\n  @Test\n  void checked() {{\n    {statement}\n  }}\n}}\n"


def _lines(*numbers: int) -> list[tuple[str, int, str]]:
    return [("test.tautology", line, "error") for line in numbers]


@pytest.mark.parametrize(
    "annotation",
    ["@Test", "@org.junit.jupiter.api.Test"],
    ids=["simple", "qualified"],
)
def test_test_annotations_report_empty_test_bodies(annotation: str) -> None:
    code = f"class SampleTest {{\n  {annotation} void checked() {{}}\n}}\n"
    assert _findings(code) == [("test.vacuous", 2, "error")]


def test_annotation_argument_named_test_is_not_a_test_declaration() -> None:
    code = "class SampleTest {\n  @Tag(Labels.Test) void helper() {}\n}\n"
    assert _findings(code) == []


def test_nested_test_annotation_in_annotation_argument_is_not_a_test_declaration() -> None:
    code = (
        "class SampleTest {\n"
        "  @interface Test {}\n"
        "  @interface Cases { Test[] value(); }\n"
        "  @Cases({@Test}) void helper() {}\n"
        "}\n"
    )
    assert _findings(code) == []


@pytest.mark.parametrize(
    "annotation",
    [
        pytest.param("@org.junit. Test(timeout=1)", id="qualified-trailing-space"),
        pytest.param("@org.junit./*c*/Test", id="qualified-comment"),
        pytest.param("@Test(timeout=1)", id="simple-arguments"),
    ],
)
def test_annotation_name_with_whitespace_comments_or_arguments_recognizes_test(
    annotation: str,
) -> None:
    code = f"class SampleTest {{\n  {annotation}\n  void checked() {{\n    assert true;\n  }}\n}}\n"
    assert _findings(code) == _lines(4)


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        pytest.param("assert /*c*/ true;", _lines(4), id="block-comment-true"),
        pytest.param("assert // c\n    true;", _lines(4), id="line-comment-true"),
        pytest.param("assert /*c*/ 1 == 1;", _lines(4), id="block-comment-equality"),
        pytest.param("assert /*c*/ value == other;", [], id="distinct-operands"),
    ],
)
def test_assert_leading_comments_do_not_hide_mirrored_expressions(
    statement: str, expected: list[tuple[str, int, str]]
) -> None:
    assert _findings(_block(statement)) == expected


@pytest.mark.parametrize(
    "statement",
    [
        pytest.param('System . out.println("run");', id="space-before-out"),
        pytest.param('System./* output */err.println("run");', id="comment-before-err"),
        pytest.param('(System.out).println("run");', id="parenthesized-receiver"),
        pytest.param(
            '((System . /* out */ out)).print("run");', id="double-parenthesized-with-comment"
        ),
        pytest.param('java.lang.System.out.println("run");', id="qualified-receiver"),
        pytest.param('System . /* err */ err . println("run");', id="spaced-err-with-comment"),
    ],
)
def test_console_print_calls_leave_empty_test_vacuous(statement: str) -> None:
    assert _findings(_block(statement)) == [("test.vacuous", 2, "error")]


@pytest.mark.parametrize(
    "statement",
    [
        pytest.param('custom.out.println("run");', id="unrelated-field-access"),
        pytest.param('foo.System.out.println("run");', id="nested-receiver"),
        pytest.param('helper().println("run");', id="call-receiver"),
        pytest.param('printer.println("run");', id="printer-identifier"),
        pytest.param('logger.println("run");', id="logger-identifier"),
    ],
)
def test_non_console_print_calls_keep_empty_test_meaningful(statement: str) -> None:
    assert _findings(_block(statement)) == []


@pytest.mark.parametrize(
    "statement",
    [
        pytest.param('this.System.out.println("run");', id="shadowed-instance-field"),
        pytest.param('super.System.out.println("run");', id="shadowed-super-field"),
        pytest.param('System[0].out.println("run");', id="shadowed-array-element"),
        pytest.param('(System).out.println("run");', id="parenthesized-shadowed-variable"),
        pytest.param('System.this.out.println("run");', id="this-member-field"),
        pytest.param('System.super.out.println("run");', id="super-member-field"),
        pytest.param('this.java.lang.System.err.println("run");', id="shadowed-qualified-field"),
        pytest.param('java[0].lang.System.err.println("run");', id="array-qualified-field"),
    ],
)
def test_console_receiver_does_not_accept_arbitrary_system_expressions(statement: str) -> None:
    assert _findings(_block(statement)) == []
