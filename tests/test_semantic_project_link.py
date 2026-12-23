"""Project linking skips a deterministic second refresh only for unchanged projects."""

import pytest

from pluvy.languages.java.semantic_syntax import JavaSemanticSyntax
from pluvy.languages.python.semantic_syntax import PythonSemanticSyntax
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import Symbol
from pluvy.semantics.project import ProjectUsage
from pluvy.source import Language, Source


def _index(path: str, code: str) -> SemanticIndex:
    parser = tree_parser(Language.PYTHON)
    return SemanticIndex(
        parser.parse(Source(path, code.encode(), Language.PYTHON), Policy()),
        PythonSemanticSyntax(),
    )


def _symbol_state(name: str, symbol: Symbol) -> tuple[int | str | bool | None, ...]:
    state: list[int | str | bool | None] = [
        name,
        symbol.node.id,
        symbol.kind,
        symbol.type_name,
        None if symbol.class_scope is None else symbol.class_scope.node.id,
        len(symbol.reads),
        *(node.id for node in symbol.reads),
        len(symbol.writes),
        *(node.id for node in symbol.writes),
        None if symbol.value is None else symbol.value.id,
        None if symbol.annotation is None else symbol.annotation.id,
        None if symbol.element_conflict is None else symbol.element_conflict.id,
        None if symbol.target is None else symbol.target.node.id,
        symbol.external,
        symbol.library,
        symbol.exported,
        symbol.binds_value,
    ]
    return tuple(state)


def _state(index: SemanticIndex) -> tuple[int | str | bool | None, ...]:
    state: list[int | str | bool | None] = []
    for scope in index.scopes:
        state.extend(
            (
                scope.node.id,
                scope.abstract,
                scope.externally_used,
                len(scope.symbols),
                len(scope.static_symbols),
            )
        )
        state.extend(base.node.id for base in scope.bases)
        for table in (scope.symbols, scope.static_symbols):
            for name, symbol in table.items():
                state.extend(_symbol_state(name, symbol))
    for function_id, symbol in index.functions.items():
        state.extend((function_id, *_symbol_state(symbol.name, symbol)))
    state.extend(sorted(index.declarations))
    state.extend(sorted(index.unresolved_reads))
    state.extend(index.attached_members)
    return tuple(state)


def test_project_link_second_round_covers_all_indexes_when_one_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    changed = _index(
        "changed.py",
        "from base import Base\n"
        "class Child(Base):\n"
        "    def run(self, value: int) -> int:\n"
        "        return value\n",
    )
    base = _index(
        "base.py",
        "class Base:\n    def run(self, value: int) -> int:\n        return value\n",
    )
    stable = _index("stable.py", "value = 1\n")
    indexes = (changed, base, stable)
    project = ProjectUsage(indexes)
    changes: dict[str, list[bool]] = {index.context.source.path: [] for index in indexes}
    original = SemanticIndex.refresh

    def counted(self: SemanticIndex) -> None:
        before = _state(self)
        original(self)
        changes[self.context.source.path].append(before != _state(self))

    monkeypatch.setattr(SemanticIndex, "refresh", counted)
    project.prepare()
    assert changes == {
        "changed.py": [True, False],
        "base.py": [False, False],
        "stable.py": [False, False],
    }


def test_project_link_refreshes_overloaded_functions_to_fixed_point(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An overload dropped from scope bindings still changes during the first refresh."""
    parser = tree_parser(Language.JAVA)
    policy = Policy()
    base = SemanticIndex(
        parser.parse(
            Source("p/Base.java", b"package p; public class Base {}", Language.JAVA), policy
        ),
        JavaSemanticSyntax(),
    )
    use = SemanticIndex(
        parser.parse(
            Source(
                "q/Use.java",
                b"package q; import p.Base; public class Use { Base f() { return null; } "
                b"int f(int x) {return x;} }",
                Language.JAVA,
            ),
            policy,
        ),
        JavaSemanticSyntax(),
    )
    overloaded = next(iter(use.functions.values()))
    refresh_calls = 0
    original_refresh = SemanticIndex.refresh

    def counted_refresh(self: SemanticIndex) -> None:
        nonlocal refresh_calls
        refresh_calls += 1
        original_refresh(self)

    monkeypatch.setattr(SemanticIndex, "refresh", counted_refresh)
    ProjectUsage((base, use)).prepare()
    assert refresh_calls == 4
    assert overloaded.type_name == "Base"
    assert overloaded.class_scope is not None
