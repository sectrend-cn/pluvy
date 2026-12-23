"""Single-traversal file measurements preserve line and function metric behavior."""

from dataclasses import dataclass

import pytest
from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.languages.javascript.syntax import JavaScriptMetrics
from pluvy.languages.python.syntax import PythonMetrics
from pluvy.metrics.contracts import MetricSyntax
from pluvy.metrics.measure import _code_lines, _measure
from pluvy.metrics.rules import MetricRule
from pluvy.parsing.treesitter import walk
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Checkers, FunctionSizeOptions, Policy
from pluvy.source import Language, Source

_PYTHON_SOURCE = (
    "# leading comment\n"
    "def decorate(func):\n"
    "    return func\n"
    "\n"
    "@decorate\n"
    "def outer(\n"
    "    first: int\n"
    "    ,\n"
    "    second: int,\n"
    ") -> int:\n"
    '    """Outer docstring."""\n'
    "    values = [\n"
    "        1,\n"
    "        2,\n"
    "    ]\n"
    "    if first > 0:\n"
    "        if second > 0:\n"
    "            values.append(1)\n"
    "    def inner(\n"
    "        left: int,\n"
    "        right: int,\n"
    "    ) -> int:\n"
    '        """Inner docstring."""\n'
    "        if left > right and first:\n"
    "            if left:\n"
    "                return left\n"
    "        return right\n"
    "    closure = lambda item: item + first\n"
    "    return inner(first, second) + sum(values) + closure(second)\n"
    "\n"
    "# trailing comment\n"
)

_JAVASCRIPT_SOURCE = (
    "// leading comment\n"
    "function decorate(func) {\n"
    "  return func;\n"
    "}\n"
    "\n"
    "function outer(\n"
    "  first,\n"
    "  second,\n"
    ") {\n"
    "  const values = [\n"
    "    1\n"
    "    ,\n"
    "    2,\n"
    "  ];\n"
    "  if (first > 0) {\n"
    "    if (second > 0) {\n"
    "      values.push(1);\n"
    "    }\n"
    "  }\n"
    "  const inner = (\n"
    "    left,\n"
    "    right,\n"
    "  ) => {\n"
    "    if (left > right && first) {\n"
    "      if (left) {\n"
    "        return left;\n"
    "      }\n"
    "    }\n"
    "    return right;\n"
    "  };\n"
    "  const closure = (item) => item + first;\n"
    "  return inner(first, second) + values.length + closure(second);\n"
    "}\n"
    "\n"
    "// trailing comment\n"
)
_DOCSTRING_EXPRESSION = 'f"{(lambda a,b,c,d,e,f: a+b+c+d+e+f)(1,2,3,4,5,6)}"'
_DOCSTRING_CONCATENATED = '"prefix " ' + _DOCSTRING_EXPRESSION
_DOCSTRING_MULTILINE = 'f"""\n{(lambda a,b,c,d,e,f: a+b+c+d+e+f)(1,2,3,4,5,6)}\n"""'


@dataclass(frozen=True)
class _Fixture:
    path: str
    language: Language
    content: str
    base: MetricSyntax


_PYTHON_FIXTURE = _Fixture("app.py", Language.PYTHON, _PYTHON_SOURCE, PythonMetrics())
_JAVASCRIPT_FIXTURE = _Fixture(
    "app.js", Language.JAVASCRIPT, _JAVASCRIPT_SOURCE, JavaScriptMetrics()
)
_DOCSTRING_MODULE_FIRST_FIXTURE = _Fixture(
    "docstring_module.py", Language.PYTHON, _DOCSTRING_EXPRESSION + "\n", PythonMetrics()
)
_DOCSTRING_FUNCTION_FIRST_FIXTURE = _Fixture(
    "docstring_function.py",
    Language.PYTHON,
    "def outer() -> None:\n    " + _DOCSTRING_EXPRESSION + "\n",
    PythonMetrics(),
)
_DOCSTRING_CLASS_FIRST_FIXTURE = _Fixture(
    "docstring_class.py",
    Language.PYTHON,
    "class C:\n    " + _DOCSTRING_EXPRESSION + "\n",
    PythonMetrics(),
)
_DOCSTRING_MODULE_SECOND_FIXTURE = _Fixture(
    "docstring_second.py",
    Language.PYTHON,
    "x = 1\n" + _DOCSTRING_EXPRESSION + "\n",
    PythonMetrics(),
)
_DOCSTRING_CONCATENATED_FIRST_FIXTURE = _Fixture(
    "docstring_concatenated.py",
    Language.PYTHON,
    _DOCSTRING_CONCATENATED + "\n",
    PythonMetrics(),
)
_DOCSTRING_MULTILINE_FIRST_FIXTURE = _Fixture(
    "docstring_multiline.py",
    Language.PYTHON,
    _DOCSTRING_MULTILINE + "\n",
    PythonMetrics(),
)
_FIXTURES = (
    pytest.param(_PYTHON_FIXTURE, id="python"),
    pytest.param(_JAVASCRIPT_FIXTURE, id="javascript"),
    pytest.param(_DOCSTRING_MODULE_FIRST_FIXTURE, id="docstring-module-first"),
    pytest.param(_DOCSTRING_FUNCTION_FIRST_FIXTURE, id="docstring-function-first"),
    pytest.param(_DOCSTRING_CLASS_FIRST_FIXTURE, id="docstring-class-first"),
    pytest.param(_DOCSTRING_MODULE_SECOND_FIXTURE, id="docstring-module-second"),
    pytest.param(_DOCSTRING_CONCATENATED_FIRST_FIXTURE, id="docstring-concatenated-first"),
    pytest.param(_DOCSTRING_MULTILINE_FIRST_FIXTURE, id="docstring-multiline-first"),
)

_SIZE_POLICY = Policy(
    checkers=Checkers(
        function_size=FunctionSizeOptions(
            lines=1, statements=1, complexity=1, nesting=1, parameters=1
        )
    )
)


@dataclass
class _CountingMetrics:
    inner: MetricSyntax
    ignored: int = 0
    functions: int = 0

    def is_function(self, node: Node) -> bool:
        self.functions += 1
        return self.inner.is_function(node)

    def body(self, node: Node) -> Node | None:
        return self.inner.body(node)

    def ignored_line(self, node: Node) -> bool:
        self.ignored += 1
        return self.inner.ignored_line(node)

    def parameters(self, node: Node, source: Source) -> int:
        return self.inner.parameters(node, source)

    def control_depth(self, node: Node, depth: int) -> int:
        return self.inner.control_depth(node, depth)

    def decisions(self, node: Node, source: Source) -> int:
        return self.inner.decisions(node, source)

    def is_statement(self, node: Node) -> bool:
        return self.inner.is_statement(node)


def _context(fixture: _Fixture, policy: Policy) -> TreeContext:
    source = Source(fixture.path, fixture.content.encode(), fixture.language)
    return tree_parser(fixture.language).parse(source, policy)


def _named_count(node: Node) -> int:
    return int(node.is_named) + sum(_named_count(child) for child in node.children)


def _node_counts(node: Node, semantics: MetricSyntax) -> tuple[int, int]:
    if semantics.ignored_line(node):
        return 1, _named_count(node)
    visited, named = 1, int(node.is_named)
    for child in node.children:
        child_visited, child_named = _node_counts(child, semantics)
        visited += child_visited
        named += child_named
    return visited, named


def _collect_rows(
    node: Node, physical: list[bytes], semantics: MetricSyntax, rows: set[int]
) -> None:
    if semantics.ignored_line(node):
        return
    if node.children:
        for child in node.children:
            _collect_rows(child, physical, semantics, rows)
        return
    end = node.end_point.row + (node.end_point.column > 0)
    rows.update(row for row in range(node.start_point.row, end) if physical[row].strip())


def _reference_rows(root: Node, source: Source, semantics: MetricSyntax) -> tuple[int, ...]:
    physical = source.content.splitlines()
    rows: set[int] = set()
    _collect_rows(root, physical, semantics, rows)
    return tuple(sorted(rows))


def _reference_findings(
    context: TreeContext, semantics: MetricSyntax
) -> tuple[tuple[str, int, int, str], ...]:
    options = context.policy.checkers.function_size
    rows = _reference_rows(context.root, context.source, semantics)
    findings: list[tuple[str, int, int, str]] = []
    for node in walk(context.root):
        if not semantics.is_function(node) or semantics.body(node) is None:
            continue
        metrics = _measure(node, context.source, rows, semantics)
        dimensions = (
            ("lines", metrics.lines, options.lines),
            ("statements", metrics.statements, options.statements),
            ("complexity", metrics.complexity, options.complexity),
            ("nesting", metrics.nesting, options.nesting),
            ("parameters", metrics.parameters, options.parameters),
        )
        for name, actual, maximum in dimensions:
            if actual > maximum:
                findings.append(
                    (
                        f"size.{name}",
                        node.start_point.row + 1,
                        node.start_point.column + 1,
                        f"Function {name} is {actual}; maximum is {maximum}",
                    )
                )
    return tuple(findings)


def _findings_by_position(
    findings: tuple[tuple[str, int, int, str], ...],
) -> dict[tuple[int, int], set[str]]:
    grouped: dict[tuple[int, int], set[str]] = {}
    for rule, line, column, _ in findings:
        grouped.setdefault((line, column), set()).add(rule)
    return grouped


@pytest.mark.parametrize("fixture", _FIXTURES)
def test_file_measurements_visit_each_node_once(fixture: _Fixture) -> None:
    from pluvy.metrics.measure import FileMeasurements

    context = _context(fixture, Policy())
    counting = _CountingMetrics(fixture.base)
    measurements = FileMeasurements.collect(context.root, context.source, counting)
    visited, named_all = _node_counts(context.root, fixture.base)
    assert counting.ignored == visited
    assert counting.functions == named_all
    expected_functions = tuple(
        node.id for node in walk(context.root) if fixture.base.is_function(node)
    )
    assert tuple(node.id for node in measurements.functions) == expected_functions
    assert measurements.rows == _reference_rows(context.root, context.source, fixture.base)


@pytest.mark.parametrize("fixture", _FIXTURES)
def test_metric_rule_matches_head_reference_measurements(fixture: _Fixture) -> None:
    context = _context(fixture, _SIZE_POLICY)
    actual = tuple(
        (finding.rule, finding.line, finding.column, finding.message)
        for finding in MetricRule(fixture.base).check(context)
    )
    assert actual == _reference_findings(context, fixture.base)
    if fixture in (_PYTHON_FIXTURE, _JAVASCRIPT_FIXTURE):
        grouped = _findings_by_position(actual)
        parameter_positions = [
            position for position, rules in grouped.items() if "size.parameters" in rules
        ]
        all_rules = {
            "size.lines",
            "size.statements",
            "size.complexity",
            "size.nesting",
            "size.parameters",
        }
        assert len(parameter_positions) == 2
        assert all(grouped[position] == all_rules for position in parameter_positions)


@pytest.mark.parametrize("fixture", _FIXTURES)
def test_code_lines_compatibility_entry_matches_collected_rows(fixture: _Fixture) -> None:
    from pluvy.metrics.measure import FileMeasurements

    context = _context(fixture, Policy())
    collected = FileMeasurements.collect(context.root, context.source, fixture.base)
    assert _code_lines(context.root, context.source, fixture.base) == collected.rows
    assert collected.rows == _reference_rows(context.root, context.source, fixture.base)


@pytest.mark.parametrize(
    ("fixture", "expected", "fstring_row", "fstring_present"),
    (
        pytest.param(
            _DOCSTRING_MODULE_FIRST_FIXTURE,
            ("size.parameters", 1, 5, "Function parameters is 6; maximum is 5"),
            0,
            False,
            id="module-first",
        ),
        pytest.param(
            _DOCSTRING_FUNCTION_FIRST_FIXTURE,
            ("size.parameters", 2, 9, "Function parameters is 6; maximum is 5"),
            1,
            False,
            id="function-first",
        ),
        pytest.param(
            _DOCSTRING_CLASS_FIRST_FIXTURE,
            ("size.parameters", 2, 9, "Function parameters is 6; maximum is 5"),
            1,
            False,
            id="class-first",
        ),
        pytest.param(
            _DOCSTRING_MODULE_SECOND_FIXTURE,
            ("size.parameters", 2, 5, "Function parameters is 6; maximum is 5"),
            1,
            True,
            id="module-second",
        ),
        pytest.param(
            _DOCSTRING_CONCATENATED_FIRST_FIXTURE,
            ("size.parameters", 1, 15, "Function parameters is 6; maximum is 5"),
            0,
            False,
            id="concatenated-first",
        ),
        pytest.param(
            _DOCSTRING_MULTILINE_FIRST_FIXTURE,
            ("size.parameters", 2, 3, "Function parameters is 6; maximum is 5"),
            1,
            False,
            id="multiline-first",
        ),
    ),
)
def test_functions_inside_ignored_docstring_expressions_are_still_measured(
    fixture: _Fixture,
    expected: tuple[str, int, int, str],
    fstring_row: int,
    fstring_present: bool,
) -> None:
    from pluvy.metrics.measure import FileMeasurements

    context = _context(fixture, Policy())
    actual = tuple(
        (finding.rule, finding.line, finding.column, finding.message)
        for finding in MetricRule(PythonMetrics()).check(context)
    )
    assert actual == (expected,)
    rows = FileMeasurements.collect(context.root, context.source, PythonMetrics()).rows
    assert (fstring_row in rows) is fstring_present
