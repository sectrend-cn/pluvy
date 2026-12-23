"""Override evidence indexes owners in order and handles cyclic inheritance."""

from pluvy.languages.python.semantic_syntax import PythonSemanticSyntax
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import Scope, Symbol
from pluvy.semantics.overrides import OverrideUsage
from pluvy.semantics.project import ProjectUsage
from pluvy.source import Language, Source


def _index(path: str, code: str) -> SemanticIndex:
    parser = tree_parser(Language.PYTHON)
    source = Source(path, code.encode(), Language.PYTHON)
    return SemanticIndex(parser.parse(source, Policy()), PythonSemanticSyntax())


def _inherits(scope: Scope, target: Scope) -> bool:
    pending = [scope]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if current.node.id in seen:
            continue
        seen.add(current.node.id)
        if current is target:
            return True
        pending.extend(current.bases)
    return False


def _method_parameters(index: SemanticIndex, member: Symbol) -> tuple[Symbol, ...]:
    if member.value is None:
        return ()
    method = next(scope for scope in index.scopes if scope.node.id == member.value.id)
    parameter = method.symbols.get("value")
    return () if parameter is None else (parameter,)


def _expected_used(
    indexes: tuple[SemanticIndex, ...], overrides: OverrideUsage, base_scope: Scope
) -> frozenset[int]:
    expected = {
        symbol.node.id
        for index in indexes
        for symbol in index.symbols()
        if symbol.kind == "parameter" and symbol.reads
    }
    for index, scope in overrides.owners:
        if not _inherits(scope, base_scope):
            continue
        member = index.member(scope, "convert")
        if member is not None and member.kind == "function":
            expected.add(member.node.id)
            parameters = _method_parameters(index, member)
            expected.update(parameter.node.id for parameter in parameters)
    return frozenset(expected)


def test_node_owners_prefers_the_first_index_for_shared_nodes() -> None:
    source = Source(
        "sample.py",
        b"class Base:\n    def run(self, value: int) -> int:\n        return value\n",
        Language.PYTHON,
    )
    context = tree_parser(Language.PYTHON).parse(source, Policy())
    first = SemanticIndex(context, PythonSemanticSyntax())
    second = SemanticIndex(context, PythonSemanticSyntax())
    other = _index("other.py", "value = 1\n")
    overrides = OverrideUsage((first, second, other))
    assert first.locations
    assert all(overrides.node_owners[node_id] is first for node_id in first.locations)
    unique = next(node_id for node_id in other.locations if node_id not in first.locations)
    assert overrides.node_owners[unique] is other


def test_base_owners_keep_original_owner_order() -> None:
    base = _index(
        "base.py",
        "class Base:\n    def run(self, value: int) -> int:\n        return value\n",
    )
    implementation = _index(
        "impl.py",
        "from base import Base\n"
        "class First(Base):\n"
        "    def run(self, value: int) -> int:\n"
        "        return value\n"
        "class Second(Base):\n"
        "    def run(self, value: int) -> int:\n"
        "        return 0\n"
        "class GrandChild(First):\n"
        "    def run(self, value: int) -> int:\n"
        "        return 1\n",
    )
    ProjectUsage((base, implementation)).prepare()
    overrides = OverrideUsage((base, implementation))
    base_scope = base.scopes[base.classes["Base"]]
    names = ("Base", "First", "Second", "GrandChild")
    expected = tuple(owner for owner in overrides.owners if owner[1].owner in names)
    owners = overrides.base_owners[id(base_scope)]
    assert owners == expected
    assert tuple(scope.owner for _, scope in owners) == names


def test_cyclic_inheritance_terminates_and_links_override_family() -> None:
    index = _index(
        "cycle.py",
        "class A(B):\n"
        "    def run(self, value: int) -> int:\n"
        "        return value\n"
        "class B(A):\n"
        "    def run(self, value: int) -> int:\n"
        "        return 0\n",
    )
    ProjectUsage((index,)).prepare()
    overrides = OverrideUsage((index,))
    a_scope = index.scopes[index.classes["A"]]
    b_scope = index.scopes[index.classes["B"]]
    assert a_scope.bases == [b_scope]
    assert b_scope.bases == [a_scope]
    assert tuple(scope.owner for _, scope in overrides.base_owners[id(a_scope)]) == ("A", "B")
    assert tuple(scope.owner for _, scope in overrides.base_owners[id(b_scope)]) == ("A", "B")
    parameters = tuple(
        symbol
        for symbol in index.symbols()
        if symbol.kind == "parameter" and symbol.name == "value"
    )
    assert len(parameters) == 2
    used = overrides.used_declarations()
    assert {symbol.node.id for symbol in parameters} <= used


def test_used_declarations_matches_linear_owner_scan_for_implementations() -> None:
    base = _index(
        "base.py",
        "class Base:\n    def convert(self, value: int) -> int:\n        return 0\n",
    )
    implementation = _index(
        "impl.py",
        "from base import Base\n"
        "class First(Base):\n"
        "    def convert(self, value: int) -> int:\n"
        "        return value\n"
        "class Second(Base):\n"
        "    def convert(self, value: int) -> int:\n"
        "        return 0\n"
        "def run(base: Base) -> int:\n"
        "    return base.convert(1)\n",
    )
    indexes = (base, implementation)
    ProjectUsage(indexes).prepare()
    overrides = OverrideUsage(indexes)
    base_scope = base.scopes[base.classes["Base"]]
    assert overrides.used_declarations() == _expected_used(indexes, overrides, base_scope)
