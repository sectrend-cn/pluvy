"""Regression cases for honest cross-language measurement at policy boundaries."""

import re

import pytest

from pluvy.engine import check
from pluvy.models import Language, Policy, Source
from pluvy.policy.models import (
    Checkers,
    FunctionSizeOptions,
)


@pytest.mark.parametrize("statements", [48, 49])
def test_exact_line_limit(statements: int) -> None:
    content = "function run() {\n" + "  work();\n" * statements + "}\n"
    findings = check(Source("app.js", content.encode(), Language.JAVASCRIPT), Policy())
    assert any(item.rule == "size.lines" for item in findings) == (statements == 49)


def test_python_assignments_are_not_double_counted() -> None:
    content = b"def run() -> int:\n    value = 1\n    return value\n"
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(statements=2)))
    assert check(Source("app.py", content, Language.PYTHON), policy) == ()


def test_elif_chain_is_not_nested_control_flow() -> None:
    content = (
        b"def run(value: int) -> int:\n"
        b"    if value == 1:\n        return 1\n"
        b"    elif value == 2:\n        return 2\n"
        b"    elif value == 3:\n        return 3\n"
        b"    return 0\n"
    )
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(nesting=1)))
    assert check(Source("app.py", content, Language.PYTHON), policy) == ()


def test_string_expression_in_control_block_is_not_a_docstring() -> None:
    content = (
        b"def run(value: bool) -> None:\n"
        b"    if value:\n"
        b"        '''first\n        second\n        third'''\n"
    )
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(lines=3)))
    findings = check(Source("app.py", content, Language.PYTHON), policy)
    assert any(item.rule == "size.lines" for item in findings)


@pytest.mark.parametrize(
    ("language", "code"),
    [
        (Language.GO, "package demo\ntype Payload interface{ /* rationale */ }"),
        (Language.TYPESCRIPT, "type Payload = { /* rationale */ };"),
    ],
)
def test_comments_do_not_hide_empty_contracts(language: Language, code: str) -> None:
    findings = check(Source("example", code.encode(), language), Policy())
    assert any(item.rule == "type.broad" for item in findings)


def test_short_circuit_conditions_count_toward_complexity() -> None:
    content = b"function run() { return first && second || third; }"
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(complexity=2)))
    findings = check(Source("app.js", content, Language.JAVASCRIPT), policy)
    assert any(item.rule == "size.complexity" for item in findings)


def _line_count(language: Language, path: str, content: str, position: tuple[int, int]) -> int:
    """Read one function's measured line count from its own size.lines diagnostic."""
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(lines=1)))
    findings = [
        finding
        for finding in check(Source(path, content.encode(), language), policy)
        if finding.rule == "size.lines" and (finding.line, finding.column) == position
    ]
    assert len(findings) == 1
    match = re.search(r"is (\d+);", findings[0].message)
    assert match is not None
    return int(match.group(1))


def _python_complexity(code: str) -> int:
    """Read one Python function's measured complexity from its size.complexity diagnostic."""
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(complexity=1)))
    findings = [
        finding
        for finding in check(Source("app.py", code.encode(), Language.PYTHON), policy)
        if finding.rule == "size.complexity"
    ]
    assert len(findings) <= 1
    if not findings:
        return 1
    match = re.search(r"is (\d+);", findings[0].message)
    assert match is not None
    return int(match.group(1))


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (
            "def choose(code: int) -> int:\n"
            "    match code:\n"
            "        case 1:\n"
            "            return 1\n"
            "        case 2:\n"
            "            return 2\n"
            "        case _:\n"
            "            return 0\n",
            3,
        ),
        (
            "def choose(code: int) -> int:\n"
            "    match code:\n"
            "        case 1:\n"
            "            return 1\n"
            "        case 2:\n"
            "            return 2\n",
            3,
        ),
        (
            "def choose(code: int) -> int:\n"
            "    match code:\n"
            "        case _:\n"
            "            return 0\n",
            1,
        ),
        (
            "def choose(code: int) -> int:\n"
            "    match code:\n"
            "        case _ as value:\n"
            "            return value\n",
            1,
        ),
        (
            "def choose(code: int) -> int:\n"
            "    match code:\n"
            "        case _ if code:\n"
            "            return 1\n",
            3,
        ),
        (
            "def choose(code: int) -> int:\n"
            "    match code:\n"
            "        case [_, _]:\n"
            "            return 1\n",
            2,
        ),
        (
            "def choose(code: int) -> int:\n"
            "    match code:\n"
            "        case (_, 1):\n"
            "            return 1\n",
            2,
        ),
        (
            "def choose(code: int) -> int:\n"
            "    match code:\n"
            "        case _, 1:\n"
            "            return 1\n",
            2,
        ),
        (
            "def choose(code: int) -> int:\n"
            "    match code:\n"
            "        case _, _:\n"
            "            return 1\n",
            2,
        ),
        (
            "def choose(code: int) -> int:\n"
            "    match code:\n"
            "        case _,:\n"
            "            return 1\n",
            2,
        ),
        (
            "def choose(code: int) -> int:\n"
            "    match code:\n"
            "        case _ as v, 1:\n"
            "            return v\n",
            2,
        ),
        (
            "def choose(code: int) -> int:\n"
            "    match code:\n"
            "        case 1 | 2:\n"
            "            return 1\n",
            2,
        ),
    ],
)
def test_python_default_wildcard_case_does_not_add_complexity(code: str, expected: int) -> None:
    assert _python_complexity(code) == expected


_PYTHON_LINES = (
    "# leading comment\n"
    "def outer() -> int:\n"
    '    """Documented contract."""\n'
    "\n"
    '    text = """first\n'
    'second"""\n'
    "\n"
    "    def inner() -> int:\n"
    "        return 1\n"
    "\n"
    "    return inner() + len(text)\n"
    "\n"
    "\n"
    "# trailing comment\n"
)

_GO_LINES = (
    "// leading comment\n"
    "package demo\n"
    "\n"
    "func outer() int {\n"
    "\ttext := `first\n"
    "second`\n"
    "\n"
    "\tinner := func() int {\n"
    "\t\treturn 1\n"
    "\t}\n"
    "\n"
    "\treturn inner() + len(text)\n"
    "}\n"
    "\n"
    "// trailing comment\n"
)

_JAVA_LINES = (
    "public class Demo {\n"
    "    // leading comment\n"
    "    int outer() {\n"
    '        String text = """\n'
    "                first\n"
    '                second""";\n'
    "\n"
    "        java.util.function.IntSupplier inner = () -> 1;\n"
    "\n"
    "        return inner.getAsInt() + text.length();\n"
    "    }\n"
    "    // trailing comment\n"
    "}\n"
)

_JAVASCRIPT_LINES = (
    "// leading comment\n"
    "function outer() {\n"
    "  const text = `first\n"
    "second`;\n"
    "\n"
    "  const inner = () => 1;\n"
    "\n"
    "  return inner() + text.length;\n"
    "}\n"
    "\n"
    "// trailing comment\n"
)

_TYPESCRIPT_LINES = (
    "// leading comment\n"
    "function outer(): number {\n"
    "  const text: string = `first\n"
    "second`;\n"
    "\n"
    "  const inner = (): number => 1;\n"
    "\n"
    "  return inner() + text.length;\n"
    "}\n"
    "\n"
    "// trailing comment\n"
)

_RUST_LINES = (
    "// leading comment\n"
    "fn outer() -> usize {\n"
    '    let text = r#"first\n'
    'second"#;\n'
    "\n"
    "    let inner = || 1;\n"
    "\n"
    "    inner() + text.len()\n"
    "}\n"
    "\n"
    "// trailing comment\n"
)


def test_python_line_span_counts_only_token_lines() -> None:
    assert _line_count(Language.PYTHON, "app.py", _PYTHON_LINES, (2, 1)) == 6
    assert _line_count(Language.PYTHON, "app.py", _PYTHON_LINES, (8, 5)) == 2


def test_go_line_span_counts_only_token_lines() -> None:
    assert _line_count(Language.GO, "app.go", _GO_LINES, (4, 1)) == 8
    assert _line_count(Language.GO, "app.go", _GO_LINES, (8, 11)) == 3


def test_java_line_span_counts_only_token_lines() -> None:
    assert _line_count(Language.JAVA, "app.java", _JAVA_LINES, (3, 5)) == 7


def test_javascript_line_span_counts_only_token_lines() -> None:
    assert _line_count(Language.JAVASCRIPT, "app.js", _JAVASCRIPT_LINES, (2, 1)) == 6


def test_typescript_line_span_counts_only_token_lines() -> None:
    assert _line_count(Language.TYPESCRIPT, "app.ts", _TYPESCRIPT_LINES, (2, 1)) == 6


def test_rust_line_span_counts_only_token_lines() -> None:
    assert _line_count(Language.RUST, "app.rs", _RUST_LINES, (2, 1)) == 6


def test_tsx_line_span_counts_only_token_lines() -> None:
    assert _line_count(Language.TSX, "app.tsx", _TYPESCRIPT_LINES, (2, 1)) == 6


@pytest.mark.parametrize(
    ("signature", "expected"),
    [
        ("def total(self: Self, a: int, b: int, c: int, d: int, e: int) -> int: ...", 0),
        ("def build(cls: type[Self], a: int, b: int, c: int, d: int, e: int) -> int: ...", 0),
        ("def total(self, a, b, c, d, e): ...", 0),
        ("def run(self: Self = None, a=1, b=2, c=3, d=4, e=5): ...", 0),
        ("def run(self: Self, a, b, c, d, e, f): ...", 1),
        ("def run(a, b, c, d, e, **options: Any): ...", 1),
    ],
)
def test_python_annotated_receivers_do_not_consume_parameter_budget(
    signature: str, expected: int
) -> None:
    findings = check(Source("app.py", signature.encode(), Language.PYTHON), Policy())
    parameter_findings = [item for item in findings if item.rule == "size.parameters"]
    assert len(parameter_findings) == expected
