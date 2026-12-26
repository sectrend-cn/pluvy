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
