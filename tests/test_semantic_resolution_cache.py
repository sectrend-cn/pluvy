"""Resolution memoization follows query, frozen and refresh scopes."""

from pathlib import Path

import pytest
from tree_sitter import Node

from pluvy.cli import main
from pluvy.diagnostics import Report
from pluvy.languages.python.semantic_syntax import PythonSemanticSyntax
from pluvy.parsing.treesitter import walk
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.project import ProjectUsage
from pluvy.semantics.resolution import ResolutionCache
from pluvy.source import Language, Source


def _index(code: str, path: str = "sample.py") -> SemanticIndex:
    parser = tree_parser(Language.PYTHON)
    return SemanticIndex(
        parser.parse(Source(path, code.encode(), Language.PYTHON), Policy()),
        PythonSemanticSyntax(),
    )


def _attribute(index: SemanticIndex, text: str) -> Node:
    return next(
        node
        for node in walk(index.context.root)
        if node.type == "attribute" and index.text(node) == text
    )


def _linked_indexes() -> tuple[SemanticIndex, SemanticIndex]:
    base = _index(
        "class Base:\n    def run(self, value: int) -> int:\n        return value\n",
        "base.py",
    )
    consumer = _index(
        "from base import Base\ndef start(item: Base) -> int:\n    return item.run(1)\n",
        "consumer.py",
    )
    ProjectUsage((base, consumer)).prepare()
    return base, consumer


def test_resolution_cache_scope_and_freeze_lifecycle() -> None:
    index = _index("value = 0\n")
    symbol = next(symbol for symbol in index.symbols() if symbol.name == "value")
    cache = ResolutionCache()
    assert not cache.contains(7)
    assert cache.begin() is True
    assert cache.begin() is False
    cache.put(7, symbol)
    assert cache.contains(7)
    assert cache.get(7) is symbol
    cache.end(False)
    assert cache.contains(7)
    cache.end(True)
    assert not cache.contains(7)
    cache.freeze()
    assert cache.begin() is False
    cache.put(8, symbol)
    cache.clear()
    assert not cache.contains(8)
    assert cache.begin() is False
    cache.reset()
    assert cache.begin() is True
    cache.end(True)
    assert cache.begin() is True
    cache.end(True)


def test_member_chain_resolves_each_prefix_once_per_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    index = _index("class Holder:\n    pass\nholder = Holder()\nresult = holder.alpha.beta.gamma\n")
    chain = _attribute(index, "holder.alpha.beta.gamma")
    calls = 0
    original = PythonSemanticSyntax.member_parts

    def counted(self: PythonSemanticSyntax, node: Node) -> tuple[Node | None, Node | None]:
        nonlocal calls
        calls += 1
        return original(self, node)

    monkeypatch.setattr(PythonSemanticSyntax, "member_parts", counted)
    assert index.resolve(chain) is None
    assert calls == 3
    assert index.resolve(chain) is None
    assert calls == 6


def test_linked_project_freezes_resolution_across_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, consumer = _linked_indexes()
    node = _attribute(consumer, "item.run")
    calls = 0
    original = PythonSemanticSyntax.member_parts

    def counted(self: PythonSemanticSyntax, node: Node) -> tuple[Node | None, Node | None]:
        nonlocal calls
        calls += 1
        return original(self, node)

    monkeypatch.setattr(PythonSemanticSyntax, "member_parts", counted)
    first = consumer.resolve(node)
    assert first is not None
    first_calls = calls
    assert first_calls >= 1
    second = consumer.resolve(node)
    assert second is first
    assert calls == first_calls


def test_refresh_restores_query_scope_and_clears_frozen_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, consumer = _linked_indexes()
    node = _attribute(consumer, "item.run")
    assert consumer.resolve(node) is not None
    calls = 0
    original = PythonSemanticSyntax.member_parts

    def counted(self: PythonSemanticSyntax, node: Node) -> tuple[Node | None, Node | None]:
        nonlocal calls
        calls += 1
        return original(self, node)

    monkeypatch.setattr(PythonSemanticSyntax, "member_parts", counted)
    consumer.refresh()
    baseline = calls
    assert consumer.resolve(node) is not None
    first_delta = calls - baseline
    assert first_delta >= 1
    assert consumer.resolve(node) is not None
    second_delta = calls - baseline - first_delta
    assert second_delta == first_delta


@pytest.mark.parametrize("depth", [142, 160])
def test_deep_call_chain_resolves_without_recursion_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    depth: int,
) -> None:
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text("{}")
    (tmp_path / "c.js").write_text("export function f(x){return x" + ".next()" * depth + ".value;}")
    exit_code = main(["--root", str(tmp_path), "--all", "--format", "json"])
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "AnalysisError" not in captured.err
    assert "Architecture gate error" not in captured.err
    assert Report.model_validate_json(captured.out).findings == ()
