"""Semantic index caches symbols and import entries per snapshot."""

import pytest
from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.engine import registry
from pluvy.languages.python.qualified_names import PythonNameSyntax
from pluvy.languages.python.semantic_syntax import PythonSemanticSyntax
from pluvy.parsing.treesitter import walk
from pluvy.plugins.builtins import builtin_analyzers, tree_parser
from pluvy.policy.models import Policy
from pluvy.semantics.aliases import QualifiedNames
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ImportedName, Symbol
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


_B1_CODE = (
    'class Item { render() { console.log("item"); } }\n'
    'class Other { render() { console.log("other"); } }\n'
    "function run(flag) {\n"
    "    var x = new Item();\n"
    "    if (flag) x = new Other();\n"
    "    var x;\n"
    "    x.render();\n"
    "}\n"
    "run(false);\n"
    "run(true);\n"
)
_B1_CONTROL = _B1_CODE.replace("    var x;\n", "")
_B1_LANGUAGES = (
    pytest.param(Language.JAVASCRIPT, "app.js", id="javascript"),
    pytest.param(Language.TYPESCRIPT, "app.ts", id="typescript"),
    pytest.param(Language.TSX, "app.tsx", id="tsx"),
)
_B1_RULES = frozenset({"unused.function", "unused.return", "unused.field"})


def _language_index(language: Language, code: str, path: str) -> SemanticIndex:
    binding = next(
        analyzer.semantic_binding
        for analyzer in builtin_analyzers()
        if analyzer.definition.language is language
    )
    assert binding is not None
    source = Source(path, code.encode(), language)
    context = tree_parser(language).parse(source, Policy())
    index = SemanticIndex(context, binding.syntax.for_session())
    context.semantic_index = index
    ProjectUsage((index,)).prepare()
    return index


def _usage_findings(language: Language, code: str, path: str) -> list[tuple[str, int]]:
    source = Source(path, code.encode(), language)
    return [
        (finding.rule, finding.line)
        for finding in registry().analyze_sources((source,), Policy())
        if finding.rule in _B1_RULES
    ]


def _symbol(index: SemanticIndex, name: str) -> Symbol:
    matches = [symbol for symbol in index.symbols() if symbol.name == name]
    assert len(matches) == 1
    return matches[0]


@pytest.mark.parametrize(("language", "path"), _B1_LANGUAGES)
def test_valueless_declaration_clears_prior_write_type(language: Language, path: str) -> None:
    assert _usage_findings(language, _B1_CODE, path) == []
    assert _symbol(_language_index(language, _B1_CODE, path), "x").class_scope is None


@pytest.mark.parametrize(("language", "path"), _B1_LANGUAGES)
def test_prior_write_type_without_valueless_declaration(language: Language, path: str) -> None:
    assert _usage_findings(language, _B1_CONTROL, path) == [("unused.function", 1)]
    symbol = _symbol(_language_index(language, _B1_CONTROL, path), "x")
    assert symbol.class_scope is not None
    assert symbol.class_scope.owner == "Other"
