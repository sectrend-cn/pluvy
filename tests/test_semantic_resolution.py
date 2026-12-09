"""Semantic resolution owns reusable evidence independently of rule execution."""

from collections.abc import Callable
from dataclasses import dataclass

import pytest
import tree_sitter_go
import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_python
from tree_sitter import Language as Grammar
from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.analysis.contracts import RuleBundle
from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.diagnostics import AnalysisError, Finding
from pluvy.languages.go.semantic_syntax import GoSemanticSyntax
from pluvy.languages.java.semantic_syntax import JavaSemanticSyntax
from pluvy.languages.javascript.semantic_syntax import JavaScriptSemanticSyntax
from pluvy.languages.python.encoding import PythonEncodingSyntax
from pluvy.languages.python.rules import PythonTypeRule
from pluvy.languages.python.semantic_syntax import PythonSemanticSyntax
from pluvy.parsing.treesitter import TreeParser, walk
from pluvy.policy.models import Policy
from pluvy.semantics.boundaries import BoundaryEvidence, BoundaryRule
from pluvy.semantics.encoding import EncodingRule
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import Scope, SemanticSyntax, Symbol
from pluvy.semantics.project import ProjectUsage
from pluvy.semantics.usage import UsageRule
from pluvy.source import Language, Source


def _index(code: str, path: str = "sample.py") -> SemanticIndex:
    source = Source(path, code.encode(), Language.PYTHON)
    parser = TreeParser(Grammar(tree_sitter_python.language()))
    context = TreeContext(source, parser.tree(source), Policy(third_party_modules=("vendor",)))
    return SemanticIndex(context, PythonSemanticSyntax())


def test_refresh_preserves_single_assignment_boundary_evidence() -> None:
    index = _index(
        "import vendor\n"
        "def send(value: int) -> None:\n"
        "    payload = {'value': value}\n"
        "    vendor.send(payload)\n"
    )
    payload = next(symbol for symbol in index.symbols() if symbol.name == "payload")
    before = (tuple(payload.reads), tuple(payload.writes))
    index.refresh()
    index.refresh()
    assert (tuple(payload.reads), tuple(payload.writes)) == before
    assert len(payload.writes) == 1
    assert payload.value is not None
    assert BoundaryEvidence(index).is_library_input(payload.value)


def test_project_preparation_preserves_cross_file_reads_and_unique_bases() -> None:
    base = _index(
        "class Base:\n    def value(self, used: int) -> int:\n        return used\n", "base.py"
    )
    child = _index(
        "from base import Base\n"
        "class Child(Base):\n"
        "    def value(self, used: int) -> int:\n"
        "        return 0\n",
        "child.py",
    )
    project = ProjectUsage((base, child))
    project.prepare()
    child_scope = child.class_scope("Child")
    assert child_scope is not None
    assert len(child_scope.bases) == 1
    declarations = tuple(base.symbols()) + tuple(child.symbols())
    before = tuple((tuple(symbol.reads), tuple(symbol.writes)) for symbol in declarations)
    project.prepare()
    first = project.evidence()
    assert project.evidence() == first
    findings = UsageRule().evaluate(
        child, first.uncertain(child.syntax.interop_group()), first.contract_reads
    )
    assert not any(finding.rule == "unused.parameter" for finding in findings)
    assert tuple((tuple(symbol.reads), tuple(symbol.writes)) for symbol in declarations) == before


def test_project_rejects_evaluation_without_preparation() -> None:
    project = ProjectUsage((_index("value = 1\n"),))
    with pytest.raises(AnalysisError, match="must be prepared"):
        assert project.evidence().unresolved == {}


def test_semantic_and_type_rule_order_reuses_prepared_boundary_evidence() -> None:
    source = Source(
        "sample.py",
        b"import vendor\ndef send(value: int) -> None:\n"
        b"    payload: dict[str, object] = {'value': value}\n"
        b"    vendor.send(payload)\n",
        Language.PYTHON,
    )
    parser = TreeParser(Grammar(tree_sitter_python.language()))
    session = AnalysisSession(Policy(third_party_modules=("vendor",)))
    session.prepare((source,), {Language.PYTHON: SemanticBinding(parser, PythonSemanticSyntax())})
    context = session.context(source, parser)
    index, boundary = context.require_index(), context.require_boundary()
    before = tuple((tuple(symbol.reads), tuple(symbol.writes)) for symbol in index.symbols())
    rules: tuple[RuleBundle, ...] = (
        UsageRule(),
        BoundaryRule(),
        PythonTypeRule(EncodingRule(PythonEncodingSyntax())),
    )
    forward = tuple(finding for rule in rules for finding in rule.check(context))
    backward = tuple(finding for rule in reversed(rules) for finding in rule.check(context))
    assert set(forward) == set(backward)
    assert not any(finding.rule == "type.annotation" for finding in forward)
    assert context.require_boundary() is boundary
    assert context.require_index() is index
    assert (
        tuple((tuple(symbol.reads), tuple(symbol.writes)) for symbol in index.symbols()) == before
    )


_GO_ELEMENT_WRITE = """package main

type Item struct{}

type Other struct{}

func (o Other) write() int { return 1 }

func main() {
	items := []Item{{}}
	items[0] = Other{}
}
"""

_GO_ANNOTATED_ELEMENT_WRITE = """package main

type Item struct{}

type Other struct{}

func (o Other) write() int { return 1 }

func Run() {
	var items []Item
	items[0] = Other{}
}
"""

_PYTHON_ELEMENT_WRITE = """class Item:
    pass


class Other:
    def write(self) -> int:
        return 1


def run() -> None:
    items = [Item()]
    items[0] = Other()
"""

_PYTHON_ANNOTATED_ELEMENT_WRITE = """class Item:
    pass


class Other:
    def write(self) -> int:
        return 1


def run() -> None:
    items: list[Item] = []
    items[0] = Other()
"""


def _go_index(code: str, path: str = "sample.go") -> SemanticIndex:
    source = Source(path, code.encode(), Language.GO)
    parser = TreeParser(Grammar(tree_sitter_go.language()))
    context = TreeContext(source, parser.tree(source), Policy())
    return SemanticIndex(context, GoSemanticSyntax())


def _container(index: SemanticIndex, name: str) -> Symbol:
    return next(symbol for symbol in index.symbols() if symbol.name == name)


def _assert_element_ownership(
    index: SemanticIndex, element_type: str, type_name: str
) -> tuple[Finding, ...]:
    symbol = _container(index, "items")
    assert [node.type for node in symbol.writes] == ["identifier", element_type]
    assert symbol.type_name == type_name
    if type_name:
        assert symbol.class_scope is not None
        assert symbol.class_scope.owner == type_name
    else:
        assert symbol.class_scope is None
    return UsageRule().evaluate(index)


@pytest.mark.parametrize(
    ("builder", "code", "element_type", "type_name"),
    [
        pytest.param(_go_index, _GO_ELEMENT_WRITE, "index_expression", "Item", id="go-value"),
        pytest.param(
            _go_index, _GO_ANNOTATED_ELEMENT_WRITE, "index_expression", "Item", id="go-annotation"
        ),
        pytest.param(_index, _PYTHON_ELEMENT_WRITE, "subscript", "", id="python-value"),
        pytest.param(
            _index, _PYTHON_ANNOTATED_ELEMENT_WRITE, "subscript", "Item", id="python-annotation"
        ),
    ],
)
def test_element_writes_follow_the_container_type_evidence(
    builder: Callable[[str], SemanticIndex], code: str, element_type: str, type_name: str
) -> None:
    index = builder(code)
    first = _assert_element_ownership(index, element_type, type_name)
    assert [finding.rule for finding in first] == ["unused.function"]
    index.refresh()
    index.refresh()
    assert _assert_element_ownership(index, element_type, type_name) == first


_GO_PARENTHESIZED_ELEMENT_WRITE = """package main

type Item struct{}

type Other struct{}

func (o Other) write() int { return 1 }

func main() {
	items := []Item{{}}
	(items[0]) = Other{}
}
"""

_PYTHON_PARENTHESIZED_ELEMENT_WRITE = """class Item:
    pass


class Other:
    def write(self) -> int:
        return 1


def run() -> None:
    items = [Item()]
    (items[0]) = Other()
"""


@dataclass(frozen=True)
class _Ownership:
    """Expected element target shape, container evidence and unused anchor."""

    element_type: str
    type_name: str
    finding_line: int


def _assert_parenthesized_element_ownership(
    index: SemanticIndex, target_type: str, expected: _Ownership
) -> None:
    symbol = _container(index, "items")
    assert [node.type for node in symbol.writes] == ["identifier", target_type]
    assert index.syntax.single_value(symbol.writes[1]).type == expected.element_type
    assert index.syntax.element_target(symbol.writes[1])
    assert symbol.type_name == expected.type_name
    if expected.type_name:
        assert symbol.class_scope is not None
        assert symbol.class_scope.owner == expected.type_name
    else:
        assert symbol.class_scope is None
    assert [(finding.rule, finding.line) for finding in UsageRule().evaluate(index)] == [
        ("unused.function", expected.finding_line)
    ]


@pytest.mark.parametrize(
    ("builder", "code", "target_type", "expected"),
    [
        pytest.param(
            _go_index,
            _GO_PARENTHESIZED_ELEMENT_WRITE,
            "parenthesized_expression",
            _Ownership("index_expression", "Item", 7),
            id="go-parenthesized",
        ),
        pytest.param(
            _index,
            _PYTHON_PARENTHESIZED_ELEMENT_WRITE,
            "subscript",
            _Ownership("subscript", "", 6),
            id="python-tuple-pattern",
        ),
    ],
)
def test_parenthesized_element_writes_follow_the_container_type_evidence(
    builder: Callable[[str], SemanticIndex],
    code: str,
    target_type: str,
    expected: _Ownership,
) -> None:
    index = builder(code)
    _assert_parenthesized_element_ownership(index, target_type, expected)
    first = tuple((node.id, node.type) for node in _container(index, "items").writes)
    index.refresh()
    index.refresh()
    _assert_parenthesized_element_ownership(index, target_type, expected)
    assert tuple((node.id, node.type) for node in _container(index, "items").writes) == first


_PYTHON_SHADOWED_ELEMENT = """class Item:
    def render(self) -> int:
        return 1

class Other:
    def render(self) -> int:
        return 2

def run(Item: type[Other]) -> None:
    xs = [Item()]
    xs[0].render()
"""

_JAVASCRIPT_SHADOWED_ELEMENT = """class Item {
    render() { return 1; }
}

class Other {
    render() { return 2; }
}

export function run(Item) {
    const xs = [new Item()];
    xs[0].render();
}
"""

_JAVASCRIPT_VARIABLE_SHADOWED_ELEMENT = """class Item {
    render() { return 1; }
}

class Other {
    render() { return 2; }
}

export function run() {
    const Item = Other;
    const xs = [new Item()];
    xs[0].render();
}
"""


def _javascript_index(code: str, path: str = "sample.js") -> SemanticIndex:
    source = Source(path, code.encode(), Language.JAVASCRIPT)
    parser = TreeParser(Grammar(tree_sitter_javascript.language()))
    context = TreeContext(source, parser.tree(source), Policy(third_party_modules=("vendor",)))
    return SemanticIndex(context, JavaScriptSemanticSyntax())


def _assert_shadowed_element_stays_unresolved(index: SemanticIndex) -> None:
    symbol = _container(index, "xs")
    assert symbol.type_name == ""
    assert symbol.class_scope is None
    assert [(node.type, index.syntax.element_target(node)) for node in symbol.writes] == [
        ("identifier", False)
    ]
    assert UsageRule().evaluate(index) == ()


@pytest.mark.parametrize(
    ("builder", "code"),
    [
        pytest.param(_index, _PYTHON_SHADOWED_ELEMENT, id="python-parameter"),
        pytest.param(_javascript_index, _JAVASCRIPT_SHADOWED_ELEMENT, id="javascript-parameter"),
        pytest.param(
            _javascript_index,
            _JAVASCRIPT_VARIABLE_SHADOWED_ELEMENT,
            id="javascript-variable",
        ),
    ],
)
def test_shadowed_element_names_leave_no_container_ownership(
    builder: Callable[[str], SemanticIndex], code: str
) -> None:
    """A vetoed spelled name leaves the element type unresolved (DESIGN §13.1)."""
    index = builder(code)
    _assert_shadowed_element_stays_unresolved(index)
    index.refresh()
    index.refresh()
    _assert_shadowed_element_stays_unresolved(index)


_JAVASCRIPT_COMMENTED_ELEMENT_WRITE = """class Item {
    m() { return 1; }
}

class Other {
    m() { return 2; }
}

const items = [new Item()];
(/* keep */ items[0]) = new Other();
items[1].m();
"""


def _assert_commented_element_ownership(index: SemanticIndex) -> None:
    symbol = _container(index, "items")
    assert [node.type for node in symbol.writes] == ["identifier", "parenthesized_expression"]
    assert index.syntax.element_target(symbol.writes[1])
    assert index.syntax.single_value(symbol.writes[1]).type == "subscript_expression"
    assert symbol.type_name == ""
    assert symbol.class_scope is None
    assert UsageRule().evaluate(index) == ()


def test_commented_element_write_withdraws_the_container_ownership() -> None:
    """A comment before the element target stays out of the unpacked value (DESIGN §13.2)."""
    index = _javascript_index(_JAVASCRIPT_COMMENTED_ELEMENT_WRITE)
    _assert_commented_element_ownership(index)
    writes = tuple((node.id, node.type) for node in _container(index, "items").writes)
    index.refresh()
    index.refresh()
    _assert_commented_element_ownership(index)
    assert tuple((node.id, node.type) for node in _container(index, "items").writes) == writes


_JAVASCRIPT_COMMENTED_ELEMENT_INGRESS = """import {fetch} from "vendor";
const items = [0];
(items[0] /* keep */) = fetch();
console.log(items);
"""


def test_commented_element_ingress_write_keeps_the_element_target() -> None:
    """A comment after the element target still records the element write (DESIGN §13.2)."""
    index = _javascript_index(_JAVASCRIPT_COMMENTED_ELEMENT_INGRESS)
    symbol = _container(index, "items")
    assert [node.type for node in symbol.writes] == ["identifier", "parenthesized_expression"]
    assert index.syntax.element_target(symbol.writes[1])
    assert index.syntax.single_value(symbol.writes[1]).type == "subscript_expression"
    assert symbol.class_scope is None


_GO_MAP_TYPE_CLASSES = """package sample

type key struct{}

type item struct{}

func (k key) render() int { return 1 }

func (i item) render() int { return 2 }
"""

_GO_COMMENTED_POINTER_MAP_ANNOTATION = (
    _GO_MAP_TYPE_CLASSES
    + """
var xs []* /* keep */ map[key]item

func Run() {
\txs[0]["k"].render()
}
"""
)

_GO_PARENTHESIZED_POINTER_MAP_ANNOTATION = (
    _GO_MAP_TYPE_CLASSES
    + """
var xs []*(map[key]item)

func Run() {
\txs[0]["k"].render()
}
"""
)


@pytest.mark.parametrize(
    "code",
    [
        pytest.param(_GO_COMMENTED_POINTER_MAP_ANNOTATION, id="comment"),
        pytest.param(_GO_PARENTHESIZED_POINTER_MAP_ANNOTATION, id="type-parentheses"),
    ],
)
def test_commented_pointer_map_annotations_keep_the_value_owner(code: str) -> None:
    """Reduction skips comments and type parentheses without fixing the key type name."""
    index = _go_index(code)
    symbol = _container(index, "xs")
    assert symbol.class_scope is not None
    assert symbol.class_scope.owner == "item"
    assert [(node.type, index.syntax.element_target(node)) for node in symbol.writes] == [
        ("identifier", False)
    ]
    assert [(finding.rule, finding.line) for finding in UsageRule().evaluate(index)] == [
        ("unused.function", 7),
        ("unused.return", 14),
    ]


_GO_COMMENTED_POINTER_MAP_VALUE = (
    _GO_MAP_TYPE_CLASSES
    + """
func Run() {
\txs := []* /* keep */ map[key]item{{}}
\txs[0]["k"].render()
}
"""
)

_GO_ITEM_TYPE = """package sample

type item struct{}

func (i item) render() int { return 2 }
"""

_GO_COMMENTED_MAKE = (
    _GO_ITEM_TYPE
    + """
func Run() {
\txs := make(/* keep */ []item, 1)
\txs[0].render()
}
"""
)

_GO_POINTER_ITEM_TYPE = """package sample

type item struct{}

func (i *item) render() int { return 2 }
"""

_GO_COMMENTED_NEW = (
    _GO_POINTER_ITEM_TYPE
    + """
func Run() {
\tp := new(/* keep */ item)
\tp.render()
}
"""
)

_GO_PARENTHESIZED_MAKE_TYPE = (
    _GO_MAP_TYPE_CLASSES
    + """
func Run() {
\tm := make((map[key]item), 1)
\tm["k"].render()
}
"""
)


@pytest.mark.parametrize(
    ("code", "name"),
    [
        pytest.param(_GO_COMMENTED_POINTER_MAP_VALUE, "xs", id="composite-literal"),
        pytest.param(_GO_COMMENTED_MAKE, "xs", id="make"),
        pytest.param(_GO_COMMENTED_NEW, "p", id="new"),
        pytest.param(_GO_PARENTHESIZED_MAKE_TYPE, "m", id="make-type-parentheses"),
    ],
)
def test_commented_go_value_types_keep_the_value_owner(code: str, name: str) -> None:
    """Comments inside spelled Go types do not change the inferred element owner."""
    index = _go_index(code)
    symbol = _container(index, name)
    assert symbol.type_name == "item"
    assert symbol.class_scope is not None
    assert symbol.class_scope.owner == "item"


_GO_POINTER_DEREFERENCE_WRITE = """package main

type item struct{}

type other struct{}

func (i item) m() {}

func (o other) m() {}

func main() {
\tp := &item{}
\t*p = other{}
\tp.m()
}
"""


def test_pointer_dereference_write_pins_the_registered_overwrite() -> None:
    """Pin the registered pointer-dereference overwrite (PROJECT §10.6, DESIGN §13.3)."""
    index = _go_index(_GO_POINTER_DEREFERENCE_WRITE)
    symbol = _container(index, "p")
    assert [(node.type, index.syntax.element_target(node)) for node in symbol.writes] == [
        ("identifier", False),
        ("unary_expression", False),
    ]
    assert symbol.type_name == "other"
    assert symbol.class_scope is not None
    assert symbol.class_scope.owner == "other"
    assert [(finding.rule, finding.line) for finding in UsageRule().evaluate(index)] == [
        ("unused.function", 7)
    ]


class _CountingJava(JavaSemanticSyntax):
    """Count the member reads Java syntax interprets while resolving one query."""

    def __init__(self) -> None:
        self.reads: list[int] = []

    def member_parts(self, node: Node) -> tuple[Node | None, Node | None]:
        self.reads.append(node.id)
        return super().member_parts(node)


class _CountingGo(GoSemanticSyntax):
    """Count the member reads Go syntax interprets while resolving one query."""

    def __init__(self) -> None:
        self.reads: list[int] = []

    def member_parts(self, node: Node) -> tuple[Node | None, Node | None]:
        self.reads.append(node.id)
        return super().member_parts(node)


class _CountingPython(PythonSemanticSyntax):
    """Count the member reads Python syntax interprets while resolving one query."""

    def __init__(self) -> None:
        self.reads: list[int] = []

    def member_parts(self, node: Node) -> tuple[Node | None, Node | None]:
        self.reads.append(node.id)
        return super().member_parts(node)


def _index_with_syntax(
    code: str, path: str, language: Language, grammar: Grammar, syntax: SemanticSyntax
) -> SemanticIndex:
    source = Source(path, code.encode(), language)
    parser = TreeParser(grammar)
    context = TreeContext(source, parser.tree(source), Policy())
    return SemanticIndex(context, syntax)


def _outermost(index: SemanticIndex, node_type: str) -> Node:
    nodes = [node for node in walk(index.context.root) if node.type == node_type]
    return max(nodes, key=lambda node: node.end_byte - node.start_byte)


@dataclass
class _ChainProbe:
    """One chain snapshot with the member reads its syntax has recorded."""

    index: SemanticIndex
    reads: list[int]
    outermost: Node


_CHAIN_LENGTH = 13


def _java_chain(length: int = _CHAIN_LENGTH) -> _ChainProbe:
    methods = " ".join(f"Root m{position}() {{ return this; }}" for position in range(length))
    chain = "".join(f".m{position}()" for position in range(length))
    code = (
        f"class Root {{ {methods} }}\n"
        f"class Chain {{ void run() {{ Object value = new Root(){chain}; }} }}\n"
    )
    syntax = _CountingJava()
    index = _index_with_syntax(
        code, "Chain.java", Language.JAVA, Grammar(tree_sitter_java.language()), syntax
    )
    reads = syntax.reads
    reads.clear()
    return _ChainProbe(index, reads, _outermost(index, "method_invocation"))


def _go_chain(length: int = _CHAIN_LENGTH) -> _ChainProbe:
    fields = "".join(f".Field{position}" for position in range(length))
    code = (
        "package chain\n\n"
        "type Root struct{}\n\n"
        f"func Run() {{\n\troot := Root{{}}\n\t_ = root{fields}\n}}\n"
    )
    syntax = _CountingGo()
    index = _index_with_syntax(
        code, "chain.go", Language.GO, Grammar(tree_sitter_go.language()), syntax
    )
    reads = syntax.reads
    reads.clear()
    return _ChainProbe(index, reads, _outermost(index, "selector_expression"))


def _python_chain(length: int = _CHAIN_LENGTH) -> _ChainProbe:
    fields = "".join(f".field{position}" for position in range(length))
    code = (
        "class Root:\n    pass\n\n\n"
        "def run() -> None:\n    root = Root()\n"
        f"    print(root{fields})\n"
    )
    syntax = _CountingPython()
    index = _index_with_syntax(
        code, "chain.py", Language.PYTHON, Grammar(tree_sitter_python.language()), syntax
    )
    reads = syntax.reads
    reads.clear()
    return _ChainProbe(index, reads, _outermost(index, "attribute"))


def _query_calls(
    probe: _ChainProbe, query: Callable[[Node], Symbol | Scope | None]
) -> tuple[int, ...]:
    probe.reads.clear()
    query(probe.outermost)
    observed = tuple(probe.reads)
    assert probe.index._resolution_query is None
    return observed


@pytest.mark.parametrize(
    ("probe_builder", "node_type"),
    [
        pytest.param(_java_chain, "method_invocation", id="java"),
        pytest.param(_go_chain, "selector_expression", id="go"),
        pytest.param(_python_chain, "attribute", id="python"),
    ],
)
def test_chain_queries_read_each_member_at_most_twice(
    probe_builder: Callable[[], _ChainProbe], node_type: str
) -> None:
    """One outermost Java, Go or Python chain read stays linear in its segments."""
    probe = probe_builder()
    assert probe.outermost.type == node_type
    for query in (probe.index.resolve, probe.index.value_scope):
        observed = _query_calls(probe, query)
        assert observed
        assert len(observed) <= 2 * _CHAIN_LENGTH
        assert len(set(observed)) == len(observed)


def test_unresolved_chain_answers_are_reused_within_one_query() -> None:
    """Absent resolution answers are reused inside one query and forgotten after it."""
    probe = _python_chain()
    assert probe.index.resolve(probe.outermost) is None
    assert probe.index._resolution_query is None
    observed = tuple(probe.reads)
    assert len(observed) <= 2 * _CHAIN_LENGTH
    assert len(set(observed)) == _CHAIN_LENGTH
    probe.reads.clear()
    assert probe.index.resolve(probe.outermost) is None
    assert tuple(probe.reads) == observed


_BASE_CHAIN_SNAPSHOT = """class Base:
    def method(self) -> int:
        return 1


def base_run() -> None:
    base_root = Base()
    print(base_root.first.second)
"""

_CHILD_CHAIN_SNAPSHOT = """from base_chain import Base


class Child(Base):
    def marker(self) -> int:
        return 1


def child_run() -> None:
    child_root = Child()
    print(child_root.marker)
"""


class _SnapshotChainPython(PythonSemanticSyntax):
    """Count member reads and run one nested callback at the first chain read."""

    def __init__(self) -> None:
        self.reads: list[int] = []
        self.on_first_read: Callable[[], None] | None = None

    def member_parts(self, node: Node) -> tuple[Node | None, Node | None]:
        self.reads.append(node.id)
        callback = self.on_first_read
        self.on_first_read = None
        if callback is not None:
            callback()
        return super().member_parts(node)


@dataclass
class _SnapshotObservation:
    """Capture the shared query and the nested answers seen from the owner."""

    shared: bool = False
    symbols: dict[tuple[int, int], Symbol | None] | None = None
    nested_first: Symbol | None = None
    nested_second: Symbol | None = None


def test_cross_snapshot_owner_queries_share_one_resolution_query() -> None:
    """A nested query into another snapshot reuses the outermost query answers."""
    base_syntax = _SnapshotChainPython()
    child_syntax = _SnapshotChainPython()
    grammar = Grammar(tree_sitter_python.language())
    base = _index_with_syntax(
        _BASE_CHAIN_SNAPSHOT, "base_chain.py", Language.PYTHON, grammar, base_syntax
    )
    child = _index_with_syntax(
        _CHILD_CHAIN_SNAPSHOT, "child_chain.py", Language.PYTHON, grammar, child_syntax
    )
    ProjectUsage((base, child)).prepare()
    base_outer = _outermost(base, "attribute")
    child_outer = _outermost(child, "attribute")
    observation = _SnapshotObservation()

    def nested() -> None:
        query = child._resolution_query
        observation.shared = query is not None and base._resolution_query is query
        if query is not None:
            observation.symbols = query.symbols
        observation.nested_first = child.resolve(child_outer)
        observation.nested_second = child.resolve(child_outer)

    base_syntax.on_first_read = nested
    base_syntax.reads.clear()
    child_syntax.reads.clear()
    assert child.resolve(base_outer) is None
    assert observation.shared
    assert observation.nested_first is not None
    assert observation.nested_first.name == "marker"
    assert observation.nested_first is observation.nested_second
    assert len(child_syntax.reads) == 1
    assert observation.symbols is not None
    assert observation.symbols[(child.context.root.id, child_outer.id)] is observation.nested_first
    assert observation.symbols[(base.context.root.id, base_outer.id)] is None
    roots = {root_id for root_id, _ in observation.symbols}
    assert roots == {base.context.root.id, child.context.root.id}
    base_attributes = {node.id for node in walk(base.context.root) if node.type == "attribute"}
    assert set(base_syntax.reads) == base_attributes
    assert len(base_syntax.reads) == len(base_attributes)
    assert child._resolution_query is None
    assert base._resolution_query is None


class _FailingJava(JavaSemanticSyntax):
    """Fail member reads on request to exercise the query cleanup path."""

    def __init__(self) -> None:
        self.failing = False

    def member_parts(self, node: Node) -> tuple[Node | None, Node | None]:
        if self.failing:
            raise RuntimeError("member interpretation failed")
        return super().member_parts(node)


def test_failed_query_clears_resolution_state_and_stays_usable() -> None:
    """A member read failure leaves no query state and the next query still resolves."""
    syntax = _FailingJava()
    index = _index_with_syntax(
        (
            "class Root { Root m0() { return this; } }\n"
            "class Chain { void run() { Object value = new Root().m0(); } }\n"
        ),
        "Chain.java",
        Language.JAVA,
        Grammar(tree_sitter_java.language()),
        syntax,
    )
    outermost = _outermost(index, "method_invocation")
    syntax.failing = True
    with pytest.raises(RuntimeError, match="member interpretation failed"):
        index.resolve(outermost)
    assert index._resolution_query is None
    with pytest.raises(RuntimeError, match="member interpretation failed"):
        index.value_scope(outermost)
    assert index._resolution_query is None
    syntax.failing = False
    symbol = index.resolve(outermost)
    assert symbol is not None
    assert symbol.name == "m0"
    scope = index.value_scope(outermost)
    assert scope is not None
    assert scope.owner == "Root"
    assert index._resolution_query is None


class _FailingSnapshotPython(PythonSemanticSyntax):
    """Fail the owner's member reads to exercise cross-snapshot cleanup."""

    def __init__(self) -> None:
        self.failing = False

    def member_parts(self, node: Node) -> tuple[Node | None, Node | None]:
        if self.failing:
            raise RuntimeError("snapshot member interpretation failed")
        return super().member_parts(node)


def test_failed_cross_snapshot_query_restores_each_owner_state() -> None:
    """A failure inside the owning snapshot clears the query on both indexes."""
    base_syntax = _FailingSnapshotPython()
    child_syntax = _SnapshotChainPython()
    grammar = Grammar(tree_sitter_python.language())
    base = _index_with_syntax(
        _BASE_CHAIN_SNAPSHOT, "base_chain.py", Language.PYTHON, grammar, base_syntax
    )
    child = _index_with_syntax(
        _CHILD_CHAIN_SNAPSHOT, "child_chain.py", Language.PYTHON, grammar, child_syntax
    )
    ProjectUsage((base, child)).prepare()
    base_outer = _outermost(base, "attribute")
    base_syntax.failing = True
    with pytest.raises(RuntimeError, match="snapshot member interpretation failed"):
        child.resolve(base_outer)
    assert child._resolution_query is None
    assert base._resolution_query is None
    base_syntax.failing = False
    assert child.resolve(base_outer) is None
    assert child._resolution_query is None
    assert base._resolution_query is None


def test_chain_resolution_keeps_usage_findings_across_refresh() -> None:
    """A reused chain answer leaves rule evidence unchanged across refresh."""
    index = _index(
        "class Root:\n"
        "    def __init__(self) -> None:\n"
        "        self.leaf = 1\n"
        "\n"
        "    def unused(self) -> int:\n"
        "        return 2\n"
        "\n"
        "\n"
        "def run() -> None:\n"
        "    root = Root()\n"
        "    print(root.leaf)\n",
        "chain.py",
    )
    findings = tuple((finding.rule, finding.line) for finding in UsageRule().evaluate(index))
    leaf = _outermost(index, "attribute")
    first = index.resolve(leaf)
    assert first is not None
    assert (first.name, first.kind) == ("leaf", "field")
    assert (
        tuple((finding.rule, finding.line) for finding in UsageRule().evaluate(index)) == findings
    )
    index.refresh()
    second = index.resolve(leaf)
    assert second is not None
    assert (second.name, second.kind) == (first.name, first.kind)
    assert index._resolution_query is None
    assert (
        tuple((finding.rule, finding.line) for finding in UsageRule().evaluate(index)) == findings
    )
