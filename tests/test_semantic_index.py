"""Semantic index caches symbols and import entries per snapshot."""

import pytest
from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.languages.python.qualified_names import PythonNameSyntax
from pluvy.languages.python.semantic_syntax import PythonSemanticSyntax
from pluvy.parsing.treesitter import walk
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Policy
from pluvy.semantics.aliases import QualifiedNames
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ImportedName
from pluvy.semantics.project import ProjectUsage
from pluvy.source import Language, Source


def _index(code: str, path: str = "sample.py") -> SemanticIndex:
    parser = tree_parser(Language.PYTHON)
    return SemanticIndex(
        parser.parse(Source(path, code.encode(), Language.PYTHON), Policy()),
        PythonSemanticSyntax(),
    )


def _identifier(index: SemanticIndex, name: str) -> Node:
    return next(
        node
        for node in walk(index.context.root)
        if node.type == "identifier" and index.text(node) == name
    )


def test_symbols_cache_is_invalidated_by_bind_and_refresh() -> None:
    index = _index("value = 0\nprint(missing)\n")
    first = index.symbols()
    assert index.symbols() is first
    index.refresh()
    after_refresh = index.symbols()
    assert after_refresh is not first
    bound = index.bind(_identifier(index, "missing"), "variable", 0)
    after_bind = index.symbols()
    assert after_bind is not after_refresh
    assert any(symbol is bound for symbol in after_bind)
    index.refresh()
    after_second_refresh = index.symbols()
    assert after_second_refresh is not after_bind
    assert any(symbol is bound for symbol in after_second_refresh)


def test_import_entries_are_cached_and_shared_by_aliases_and_connect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    original_imports = PythonSemanticSyntax.imports

    def counted_imports(
        self: PythonSemanticSyntax, context: TreeContext
    ) -> tuple[ImportedName, ...]:
        nonlocal calls
        calls += 1
        return original_imports(self, context)

    monkeypatch.setattr(PythonSemanticSyntax, "imports", counted_imports)
    index = _index("from base import Base\nclass Child(Base):\n    pass\n")
    entries = index.import_entries()
    assert calls == 1
    assert index.import_entries() is entries
    assert len(entries) == 1
    names = QualifiedNames(index, PythonNameSyntax())
    assert tuple(names.imports) == tuple(entry.node.id for entry in entries)
    assert all(names.imports[entry.node.id] is entry for entry in entries)
    ProjectUsage((index,)).prepare()
    assert calls == 1
