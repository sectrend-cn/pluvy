"""TreeContext.nodes equals canonical preorder traversal and preserves analysis behavior."""

import subprocess
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from tree_sitter import Node

from pluvy.analysis import context as analysis_context
from pluvy.analysis.context import TreeContext
from pluvy.cli import main
from pluvy.diagnostics import ParseWarning, Report
from pluvy.languages.go.syntax import GoMetrics
from pluvy.languages.java.syntax import JavaMetrics
from pluvy.languages.javascript.syntax import JavaScriptMetrics
from pluvy.languages.python.semantic_syntax import PythonSemanticSyntax
from pluvy.languages.python.syntax import PythonMetrics
from pluvy.languages.rust.syntax import RustMetrics
from pluvy.metrics.contracts import MetricSyntax
from pluvy.metrics.measure import FileMeasurements
from pluvy.parsing import treesitter
from pluvy.parsing.treesitter import field, walk
from pluvy.plugins.builtins import builtin_registry, tree_parser
from pluvy.policy.models import Policy
from pluvy.semantics.boundaries import BoundaryEvidence
from pluvy.semantics.index import SemanticIndex
from pluvy.source import Language, Source


@dataclass(frozen=True)
class _Fixture:
    path: str
    language: Language
    content: str
    metrics: MetricSyntax


@dataclass
class _WalkCalls:
    count: int = 0


_PYTHON_FIXTURE = _Fixture(
    "sample.py",
    Language.PYTHON,
    "# module note\n"
    "class Holder:\n"
    "    def outer(self, value: int) -> int:\n"
    "        def inner(item: int) -> int:\n"
    "            return item + 1\n"
    "        return inner(value) * 2\n",
    PythonMetrics(),
)
_GO_FIXTURE = _Fixture(
    "sample.go",
    Language.GO,
    "// module note\n"
    "package demo\n"
    "\n"
    "type Holder struct{}\n"
    "\n"
    "func (h Holder) outer(value int) int {\n"
    "\tinner := func(item int) int {\n"
    "\t\treturn item + 1\n"
    "\t}\n"
    "\treturn inner(value) * 2\n"
    "}\n",
    GoMetrics(),
)
_JAVASCRIPT_FIXTURE = _Fixture(
    "sample.js",
    Language.JAVASCRIPT,
    "// module note\n"
    "function outer(value) {\n"
    "  function inner(item) {\n"
    "    return item + 1;\n"
    "  }\n"
    "  return inner(value) * 2;\n"
    "}\n",
    JavaScriptMetrics(),
)
_TYPESCRIPT_FIXTURE = _Fixture(
    "sample.ts",
    Language.TYPESCRIPT,
    "// module note\n"
    "interface Holder { value?: number; }\n"
    "function outer(value: number): number {\n"
    "  function inner(item: number): number {\n"
    "    return item + 1;\n"
    "  }\n"
    "  return inner(value) * 2;\n"
    "}\n",
    JavaScriptMetrics(),
)
_JAVA_FIXTURE = _Fixture(
    "Sample.java",
    Language.JAVA,
    "// module note\n"
    "class Holder {\n"
    "    int outer(int value) {\n"
    "        return value + 1;\n"
    "    }\n"
    "    class Nested {\n"
    "        int inner(int item) {\n"
    "            return item * 2;\n"
    "        }\n"
    "    }\n"
    "}\n",
    JavaMetrics(),
)
_RUST_FIXTURE = _Fixture(
    "sample.rs",
    Language.RUST,
    "// module note\n"
    "struct Holder;\n"
    "impl Holder {\n"
    "    fn outer(&self, value: i32) -> i32 {\n"
    "        fn inner(item: i32) -> i32 {\n"
    "            item + 1\n"
    "        }\n"
    "        inner(value) * 2\n"
    "    }\n"
    "}\n",
    RustMetrics(),
)
_VALID_FIXTURES = (
    pytest.param(_PYTHON_FIXTURE, id="python"),
    pytest.param(_GO_FIXTURE, id="go"),
    pytest.param(_JAVASCRIPT_FIXTURE, id="javascript"),
    pytest.param(_TYPESCRIPT_FIXTURE, id="typescript"),
    pytest.param(_JAVA_FIXTURE, id="java"),
    pytest.param(_RUST_FIXTURE, id="rust"),
)
_BROKEN_SOURCES = (
    pytest.param(
        "broken.py",
        Language.PYTHON,
        "def broken(:\n    pass\nclass Incomplete(:\n    pass\n",
        id="python",
    ),
    pytest.param("broken.go", Language.GO, "package demo\nfunc broken( {\n", id="go"),
    pytest.param(
        "broken.js",
        Language.JAVASCRIPT,
        "function broken( {\n",
        id="javascript",
    ),
    pytest.param("broken.ts", Language.TYPESCRIPT, "type Broken = ;\n", id="typescript"),
    pytest.param(
        "Broken.java",
        Language.JAVA,
        "class Broken { void broken( {\n}\n",
        id="java",
    ),
    pytest.param("broken.rs", Language.RUST, "fn broken( {\n", id="rust"),
)
_FULL_ANALYSIS_SOURCES = (
    pytest.param(
        Source("module.py", b"def run() -> int:\n    return 1\n", Language.PYTHON),
        id="python",
    ),
    pytest.param(
        Source(
            "tests/test_sample.py",
            b"def test_run() -> None:\n    assert make_value() == 1\n",
            Language.PYTHON,
        ),
        id="python-test",
    ),
    pytest.param(
        Source(
            "sample.ts",
            b"export function run(value: number): number {\n  return value + 1;\n}\n",
            Language.TYPESCRIPT,
        ),
        id="typescript",
    ),
    pytest.param(
        Source(
            "sample.rs",
            b"mod external;\n"
            b"use crate::external::Item;\n"
            b"pub fn run(value: Item) -> i32 {\n"
            b"    let local = value;\n"
            b"    0\n"
            b"}\n",
            Language.RUST,
        ),
        id="rust",
    ),
)
_REGISTERED_ROOT_CALLERS = frozenset(
    {
        "GrammarComments.comments",
        "JavaSuppressions.comments",
        "RustSuppressions.comments",
        "PythonFailureSyntax.swallowed_handlers",
        "JavaFailureSyntax.swallowed_handlers",
        "JavaScriptFailureSyntax.swallowed_handlers",
        "JavaScriptFailureSyntax.fallback_chains",
        "GoTestSyntax.declarations",
        "JavaTestSyntax.declarations",
        "JavaScriptTestSyntax.declarations",
        "PythonTestSyntax.declarations",
        "RustTestSyntax.declarations",
        "_module_uses",
        "_external_module",
        "_declared_type_names",
        "RustCaptureEvidence._collect_scopes",
    }
)
_MEASURE_SOURCE = (
    "# leading comment\n"
    "def run(first: int, second: int) -> int:\n"
    "    values = [\n"
    "        first\n"
    "        + second\n"
    "    ]\n"
    "    return values[0] * 2 - 1\n"
)


def _parse(language: Language, path: str, content: str) -> TreeContext:
    source = Source(path, content.encode(), language)
    return tree_parser(language).parse(source, Policy())


def _signature(node: Node) -> tuple[int, str, int, int]:
    return (node.id, node.type, node.start_byte, node.end_byte)


def _signatures(nodes: Iterable[Node]) -> tuple[tuple[int, str, int, int], ...]:
    return tuple(_signature(node) for node in nodes)


def _shapes(nodes: Iterable[Node]) -> tuple[tuple[str, int, int], ...]:
    return tuple((node.type, node.start_byte, node.end_byte) for node in nodes)


def _named_preorder(root: Node) -> tuple[Node, ...]:
    pending = [root]
    ordered: list[Node] = []
    while pending:
        node = pending.pop()
        ordered.append(node)
        pending.extend(reversed(node.named_children))
    return tuple(ordered)


def _assert_preorder(nodes: tuple[Node, ...]) -> None:
    positions = {node.id: index for index, node in enumerate(nodes)}
    for node in nodes:
        child_positions = [positions[child.id] for child in node.named_children]
        assert child_positions == sorted(child_positions)
        assert all(position > positions[node.id] for position in child_positions)


def _patch_context_walk(monkeypatch: pytest.MonkeyPatch, calls: _WalkCalls) -> None:
    original = walk

    def counted(root: Node) -> tuple[Node, ...]:
        calls.count += 1
        return tuple(original(root))

    monkeypatch.setattr(analysis_context, "walk", counted)


def _capture_warnings(monkeypatch: pytest.MonkeyPatch) -> list[ParseWarning]:
    emitted: list[ParseWarning] = []

    def capture(self: ParseWarning) -> None:
        emitted.append(self)

    monkeypatch.setattr(ParseWarning, "emit", capture)
    return emitted


def _warning_signature(
    warnings: Iterable[ParseWarning],
) -> tuple[tuple[str, int, int, str], ...]:
    return tuple((item.path, item.line, item.column, item.message) for item in warnings)


def _reference_rejections(source: Source, root: Node) -> tuple[tuple[str, int, int, str], ...]:
    rejected = tuple(
        (
            source.path,
            node.start_point.row + 1,
            node.start_point.column + 1,
            f"Parser rejected {node.type}; continuing checks on the recovered tree",
        )
        for node in walk(root)
        if node.is_error or node.is_missing
    )
    if rejected:
        return rejected
    return (
        (
            source.path,
            1,
            1,
            "Parser recovered from invalid syntax; continuing checks",
        ),
    )


def _reference_measurements(
    root: Node, source: Source, semantics: MetricSyntax
) -> tuple[tuple[int, ...], tuple[tuple[int, str, int, int], ...]]:
    rows: set[int] = set()
    functions: list[Node] = []
    physical = source.content.splitlines()
    pending: list[tuple[Node, bool]] = [(root, False)]
    while pending:
        node, ignored = pending.pop()
        if node.is_named and semantics.is_function(node):
            functions.append(node)
        ignored = ignored or semantics.ignored_line(node)
        if node.children:
            pending.extend((child, ignored) for child in reversed(node.children))
        elif not ignored:
            end = node.end_point.row + int(node.end_point.column > 0)
            rows.update(row for row in range(node.start_point.row, end) if physical[row].strip())
    return tuple(sorted(rows)), _signatures(functions)


@pytest.mark.parametrize("fixture", _VALID_FIXTURES)
def test_nodes_match_canonical_preorder(fixture: _Fixture) -> None:
    """The cached tuple matches walk(root) node for node in preorder."""
    context = _parse(fixture.language, fixture.path, fixture.content)
    nodes = context.nodes
    assert isinstance(nodes, tuple)
    assert _signatures(nodes) == _signatures(walk(context.root))
    assert nodes
    assert nodes[0].id == context.root.id
    assert all(node.is_named for node in nodes)
    _assert_preorder(nodes)


@pytest.mark.parametrize(("path", "language", "content"), _BROKEN_SOURCES)
def test_nodes_match_canonical_preorder_on_recovered_trees(
    path: str, language: Language, content: str
) -> None:
    """Recovered trees with ERROR or missing nodes keep the same preorder."""
    context = _parse(language, path, content)
    nodes = context.nodes
    assert isinstance(nodes, tuple)
    assert _signatures(nodes) == _signatures(walk(context.root))
    assert all(node.is_named for node in nodes)
    assert any(node.is_error or node.is_missing for node in nodes)
    _assert_preorder(nodes)


def test_nodes_is_lazy_and_materialized_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """First access materializes one tuple and later accesses reuse it."""
    calls = _WalkCalls()
    _patch_context_walk(monkeypatch, calls)
    context = _parse(Language.PYTHON, _PYTHON_FIXTURE.path, _PYTHON_FIXTURE.content)
    assert calls.count == 0
    first = context.nodes
    assert calls.count == 1
    second = context.nodes
    assert calls.count == 1
    assert first is second
    assert isinstance(first, tuple)


def test_nodes_are_isolated_between_contexts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Distinct snapshot contexts own independent cached node tuples."""
    calls = _WalkCalls()
    _patch_context_walk(monkeypatch, calls)
    first = _parse(Language.PYTHON, "first.py", "value = 1\n")
    second = _parse(Language.PYTHON, "second.py", "other = 2\n")
    first_nodes = first.nodes
    second_nodes = second.nodes
    assert calls.count == 2
    assert first_nodes is not second_nodes
    assert _signatures(first_nodes) != _signatures(second_nodes)


def test_nodes_are_isolated_for_identical_source_parses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Separate parses of identical bytes receive independent node tuples."""
    calls = _WalkCalls()
    _patch_context_walk(monkeypatch, calls)
    source = Source("same.py", b"value = 1\n", Language.PYTHON)
    parser = tree_parser(Language.PYTHON)
    first = parser.parse(source, Policy())
    second = parser.parse(source, Policy())
    assert calls.count == 0
    first_nodes = first.nodes
    second_nodes = second.nodes
    assert calls.count == 2
    assert first_nodes is not second_nodes
    assert _shapes(first_nodes) == _shapes(second_nodes)


def test_attached_evidence_does_not_change_another_context_nodes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Attaching index and boundary evidence to one context leaves another intact."""
    calls = _WalkCalls()
    _patch_context_walk(monkeypatch, calls)
    first = _parse(
        Language.PYTHON,
        "first.py",
        "def run() -> int:\n    return 1\n",
    )
    second = _parse(Language.PYTHON, "second.py", "value = 2\n")
    first_nodes = first.nodes
    second_nodes = second.nodes
    expected = _signatures(second_nodes)
    assert calls.count == 2
    index = SemanticIndex(first, PythonSemanticSyntax())
    first.semantic_index = index
    first.boundary_evidence = BoundaryEvidence(index)
    assert second.semantic_index is None
    assert second.boundary_evidence is None
    assert second.nodes is second_nodes
    assert _signatures(second.nodes) == expected
    assert _signatures(first.nodes) == _signatures(first_nodes)
    assert calls.count == 2


@pytest.mark.parametrize("source", _FULL_ANALYSIS_SOURCES)
def test_full_analysis_walks_tree_root_through_registered_callers(
    monkeypatch: pytest.MonkeyPatch, source: Source
) -> None:
    """Full analysis materializes one tuple and keeps root walks registered."""
    records: list[tuple[str, bool]] = []
    original = walk

    def counted(root: Node) -> Iterator[Node]:
        frame = sys._getframe(1)
        records.append((frame.f_code.co_qualname, root.parent is None))
        return original(root)

    for name, module in list(sys.modules.items()):
        if name.startswith("pluvy") and getattr(module, "walk", None) is original:
            monkeypatch.setattr(module, "walk", counted)
    findings = builtin_registry().analyze_sources((source,), Policy())
    assert isinstance(findings, tuple)
    root_callers = tuple(caller for caller, is_root in records if is_root)
    assert root_callers.count("TreeContext.nodes") == 1
    others = tuple(caller for caller in root_callers if caller != "TreeContext.nodes")
    assert set(others) <= _REGISTERED_ROOT_CALLERS
    counts = Counter(others)
    assert all(count == 1 for count in counts.values())


@pytest.mark.parametrize("fixture", _VALID_FIXTURES)
def test_file_measurements_agree_before_and_after_materialization(
    fixture: _Fixture,
) -> None:
    """File measurements stay identical before and after nodes materialization."""
    context = _parse(fixture.language, fixture.path, fixture.content)
    before = FileMeasurements.collect(context.root, context.source, fixture.metrics)
    nodes = context.nodes
    assert isinstance(nodes, tuple)
    after = FileMeasurements.collect(context.root, context.source, fixture.metrics)
    reference_rows, reference_functions = _reference_measurements(
        context.root, context.source, fixture.metrics
    )
    assert before.rows == after.rows == reference_rows
    assert _signatures(before.functions) == _signatures(after.functions)
    assert _signatures(after.functions) == reference_functions


def test_file_measurements_match_reference_on_operator_source() -> None:
    """Token-bearing lines with operators and punctuation match a children walk."""
    context = _parse(Language.PYTHON, "measure.py", _MEASURE_SOURCE)
    measurements = FileMeasurements.collect(context.root, context.source, PythonMetrics())
    reference_rows, reference_functions = _reference_measurements(
        context.root, context.source, PythonMetrics()
    )
    assert measurements.rows == (1, 2, 3, 4, 5, 6)
    assert measurements.rows == reference_rows
    assert _signatures(measurements.functions) == reference_functions
    assert len(measurements.functions) == 1


@pytest.mark.parametrize("field_name", ["body", "parameters"])
def test_walk_preserves_non_root_subtree_semantics(
    monkeypatch: pytest.MonkeyPatch, field_name: str
) -> None:
    """Direct walk calls still traverse named nodes inside a parent-owned subtree."""
    assert treesitter.walk is walk
    context = _parse(Language.PYTHON, _PYTHON_FIXTURE.path, _PYTHON_FIXTURE.content)
    function = next(node for node in context.nodes if node.type == "function_definition")
    subtree = field(function, field_name)
    assert subtree is not None
    assert subtree.parent is not None
    calls = _WalkCalls()

    def counted(root: Node) -> Iterator[Node]:
        calls.count += 1
        assert root.parent is not None
        return walk(root)

    monkeypatch.setattr(treesitter, "walk", counted)
    actual = tuple(treesitter.walk(subtree))
    assert calls.count == 1
    assert _signatures(actual) == _signatures(_named_preorder(subtree))


def test_parser_rejections_match_walk_reference(monkeypatch: pytest.MonkeyPatch) -> None:
    """Recovered syntax warnings match error and missing nodes in walk order."""
    emitted = _capture_warnings(monkeypatch)
    source = Source(
        "broken.py",
        b"def broken(:\n    pass\nclass Incomplete(:\n    pass\n",
        Language.PYTHON,
    )
    context = tree_parser(Language.PYTHON).parse(source, Policy())
    assert context.root.has_error
    assert emitted
    assert _warning_signature(emitted) == _reference_rejections(source, context.root)


def test_parser_rejections_keep_fallback_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    """A recovered tree without error or missing named nodes keeps its fallback."""
    emitted = _capture_warnings(monkeypatch)
    source = Source("broken.py", b"def broken(:\n", Language.PYTHON)
    context = tree_parser(Language.PYTHON).parse(source, Policy())
    assert context.root.has_error
    assert not any(node.is_error or node.is_missing for node in walk(context.root))
    expected = ((source.path, 1, 1, "Parser recovered from invalid syntax; continuing checks"),)
    assert _warning_signature(emitted) == expected
    assert _warning_signature(emitted) == _reference_rejections(source, context.root)


_BASELINE_TEST = (
    b"def test_alpha() -> None:\n"
    b"    assert value(1) == 1\n"
    b"\n"
    b"def test_beta() -> None:\n"
    b"    assert value(2) == 2\n"
)
_CURRENT_TEST = b"def test_alpha() -> None:\n    assert value(1) == 1\n"
_BASELINE_APP = b"def value(item: int) -> int:\n    return item\n"
_CURRENT_APP = b"def value(item: int) -> int:\n    return item + 1\n"


def _git(root: Path, *arguments: str) -> None:
    result = subprocess.run(
        ("git", "-C", str(root), *arguments),
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def _deletion_repository(root: Path, mode: str) -> None:
    _git(root, "init", "-q")
    _git(root, "config", "user.name", "Gate Test")
    _git(root, "config", "user.email", "gate@example.invalid")
    (root / ".pluvy").mkdir()
    (root / ".pluvy/pluvy.json").write_text("{}\n")
    (root / "app.py").write_bytes(_BASELINE_APP)
    (root / "test_sample.py").write_bytes(_BASELINE_TEST)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "baseline")
    (root / "app.py").write_bytes(_CURRENT_APP)
    (root / "test_sample.py").write_bytes(_CURRENT_TEST)
    if mode == "staged":
        _git(root, "add", "-A")


def _record_root_walks(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[str, str, bytes]]:
    records: list[tuple[str, str, bytes]] = []
    original = walk

    def counted(root: Node) -> Iterator[Node]:
        if root.parent is None:
            frame = sys._getframe(1)
            caller = frame.f_code.co_qualname
            upper = frame.f_back.f_code.co_qualname if frame.f_back is not None else ""
            records.append((caller, upper, root.text or b""))
        return original(root)

    for name, module in list(sys.modules.items()):
        if name.startswith("pluvy") and getattr(module, "walk", None) is original:
            monkeypatch.setattr(module, "walk", counted)
    return records


def _caller_counts(records: list[tuple[str, str, bytes]]) -> Counter[str]:
    return Counter(caller for caller, _, _ in records)


def _records_for(
    records: list[tuple[str, str, bytes]], text: bytes
) -> list[tuple[str, str, bytes]]:
    return [record for record in records if record[2] == text]


def _upper_counts(records: list[tuple[str, str, bytes]], caller: str) -> Counter[str]:
    return Counter(upper for direct, upper, _ in records if direct == caller)


def _assert_registered_roots(records: list[tuple[str, str, bytes]]) -> None:
    assert {caller for caller, _, _ in records} <= _REGISTERED_ROOT_CALLERS | {"TreeContext.nodes"}
    assert {text for _, _, text in records} == {_CURRENT_TEST, _BASELINE_TEST, _CURRENT_APP}


def _assert_current_test_calls(records: list[tuple[str, str, bytes]]) -> None:
    current = _records_for(records, _CURRENT_TEST)
    assert _caller_counts(current) == Counter(
        {
            "TreeContext.nodes": 1,
            "GrammarComments.comments": 1,
            "PythonFailureSyntax.swallowed_handlers": 1,
            "PythonTestSyntax.declarations": 2,
        }
    )
    assert _upper_counts(current, "PythonTestSyntax.declarations") == Counter(
        {"TestIntegrityRule.check": 1, "TestDeletionGate._erosion_signal": 1}
    )


def _assert_baseline_test_calls(records: list[tuple[str, str, bytes]]) -> None:
    baseline = _records_for(records, _BASELINE_TEST)
    assert _caller_counts(baseline) == Counter({"PythonTestSyntax.declarations": 1})
    assert _upper_counts(baseline, "PythonTestSyntax.declarations") == Counter(
        {"TestDeletionGate._erosion_signal": 1}
    )


def _assert_current_app_calls(records: list[tuple[str, str, bytes]]) -> None:
    current = _records_for(records, _CURRENT_APP)
    assert _caller_counts(current) == Counter(
        {
            "TreeContext.nodes": 1,
            "GrammarComments.comments": 1,
            "PythonFailureSyntax.swallowed_handlers": 1,
        }
    )


def _assert_root_caller_counts(records: list[tuple[str, str, bytes]]) -> None:
    counts = Counter((text, caller) for caller, _, text in records)
    for key, count in counts.items():
        expected = 2 if key == (_CURRENT_TEST, "PythonTestSyntax.declarations") else 1
        assert count == expected


def _assert_deletion_root_calls(records: list[tuple[str, str, bytes]]) -> None:
    _assert_registered_roots(records)
    _assert_current_test_calls(records)
    _assert_baseline_test_calls(records)
    _assert_current_app_calls(records)
    _assert_root_caller_counts(records)


@pytest.mark.parametrize("mode", ["staged", "base"])
def test_deletion_mode_walks_tree_root_through_registered_callers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mode: str,
) -> None:
    """Deletion modes materialize current trees and count gate declarations."""
    root = tmp_path / "repo"
    root.mkdir()
    _deletion_repository(root, mode)
    records = _record_root_walks(monkeypatch)
    arguments = ["--root", str(root), "--format", "json"]
    arguments.extend(["--staged"] if mode == "staged" else ["--base", "HEAD"])
    assert main(arguments, builtin_registry()) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert any(finding.rule == "test.deletion" for finding in report.findings)
    _assert_deletion_root_calls(records)
