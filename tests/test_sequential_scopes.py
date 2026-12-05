"""Sequential bindings open a new region without changing other grammars."""

import pytest

from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.languages.go.plugin import GoLanguage
from pluvy.languages.go.semantic_syntax import GoSemanticSyntax
from pluvy.languages.java.plugin import JavaLanguage
from pluvy.languages.java.semantic_syntax import JavaSemanticSyntax
from pluvy.languages.javascript.plugin import JavaScriptLanguage
from pluvy.languages.javascript.semantic_syntax import JavaScriptSemanticSyntax
from pluvy.languages.python.plugin import PythonLanguage
from pluvy.languages.python.semantic_syntax import PythonSemanticSyntax
from pluvy.languages.rust.plugin import RustLanguage
from pluvy.languages.rust.semantic_syntax import RustSemanticSyntax
from pluvy.parsing.treesitter import walk
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import Symbol
from pluvy.source import Language, Source


def _index(language: Language, path: str, content: str, binding: SemanticBinding) -> SemanticIndex:
    source = Source(path, content.encode(), language)
    session = AnalysisSession(Policy())
    session.prepare((source,), {language: binding})
    return session.context(source, binding.parser).require_index()


def _resolves_within(index: SemanticIndex, scope: int, ancestor: int) -> bool:
    """Report whether a region is the given ancestor or nested inside it."""
    current: int | None = scope
    while current is not None:
        if current == ancestor:
            return True
        current = index.scopes[current].parent
    return False


def _chain_index() -> SemanticIndex:
    return _index(
        Language.RUST,
        "Example.rs",
        "pub fn f(x: i32, d: Option<i32>, e: Option<i32>) -> i32 {\n"
        "    if let Some(x) = d && let Some(y) = e {\n"
        "        let _ = (x, y);\n"
        "    } else {\n"
        "        let _ = x;\n"
        "    }\n"
        "    0\n"
        "}\n",
        SemanticBinding(RustLanguage().parser, RustSemanticSyntax()),
    )


def _chain_bindings(index: SemanticIndex) -> list[Symbol]:
    chained = [symbol for symbol in index.symbols() if symbol.kind == "variable"]
    return sorted(chained, key=lambda symbol: symbol.scope)


def _parameter(index: SemanticIndex, name: str) -> Symbol:
    return next(
        symbol for symbol in index.symbols() if symbol.name == name and symbol.kind == "parameter"
    )


def _read_rows(symbol: Symbol) -> list[int]:
    return [read.start_point.row for read in symbol.reads]


def _own_reads(index: SemanticIndex, binding: Symbol) -> bool:
    """Require every read of a binding to resolve to it inside its own region."""
    for read in binding.reads:
        resolved = index.resolve(read)
        if resolved is None or resolved.node.id != binding.node.id:
            return False
        if not _resolves_within(index, index.locations[read.id], binding.scope):
            return False
    return True


def test_rust_let_chain_regions_nest_in_evaluation_order() -> None:
    """Each `let` of a chain opens the region the next condition reads in."""
    index = _chain_index()
    chained = _chain_bindings(index)
    assert [symbol.name for symbol in chained] == ["x", "y"]
    inner_x, inner_y = chained
    assert index.scopes[inner_y.scope].parent == inner_x.scope
    condition = next(node for node in walk(index.context.root) if node.type == "let_condition")
    assert index.locations[condition.id] == index.scopes[inner_x.scope].parent


def test_rust_let_chain_bindings_own_the_then_block_reads() -> None:
    """`then` reads the chain bindings while `else` still reads the outer parameter."""
    index = _chain_index()
    inner_x, inner_y = _chain_bindings(index)
    parameter = _parameter(index, "x")
    assert [_read_rows(binding) for binding in (inner_x, inner_y)] == [[2], [2]]
    assert all(_own_reads(index, binding) for binding in (inner_x, inner_y))
    assert _resolves_within(index, index.locations[inner_y.reads[0].id], inner_x.scope)
    assert _read_rows(parameter) == [4]
    resolved = index.resolve(parameter.reads[0])
    assert resolved is not None and resolved.node.id == parameter.node.id
    assert not _resolves_within(index, index.locations[parameter.reads[0].id], inner_x.scope)


def test_rust_rebinding_owns_a_second_symbol_and_the_later_read() -> None:
    """`let x = 5` after a parameter `x` binds a distinct symbol for later reads."""
    index = _index(
        Language.RUST,
        "Example.rs",
        "pub fn f(x: i32) {\n    let y = x;\n    let x = 5;\n    let _v = (y, x);\n}\n",
        SemanticBinding(RustLanguage().parser, RustSemanticSyntax()),
    )
    named = [symbol for symbol in index.symbols() if symbol.name == "x"]
    assert sorted(symbol.kind for symbol in named) == ["parameter", "variable"]
    parameter, binding = sorted(named, key=lambda symbol: symbol.scope)
    assert binding.scope != parameter.scope
    assert [read.start_point.row for read in parameter.reads] == [1]
    assert [read.start_point.row for read in binding.reads] == [3]
    assert all(index.locations[read.id] == binding.scope for read in binding.reads)


@pytest.mark.parametrize(
    ("language", "path", "content", "binding", "name"),
    [
        (
            Language.PYTHON,
            "app.py",
            "def run(x: int) -> int:\n    x = 1\n    return x\n",
            SemanticBinding(PythonLanguage().parser, PythonSemanticSyntax()),
            "x",
        ),
        (
            Language.JAVASCRIPT,
            "app.js",
            "function run() {\n  var x = 1;\n  var x = 2;\n  return x;\n}\n",
            SemanticBinding(JavaScriptLanguage().parser, JavaScriptSemanticSyntax()),
            "x",
        ),
        (
            Language.GO,
            "app.go",
            "package demo\n\nfunc run() (int, int) {\n"
            "\tx, y := 1, 2\n\tx, y = y, x\n\treturn x, y\n}\n",
            SemanticBinding(GoLanguage().parser, GoSemanticSyntax()),
            "x",
        ),
        (
            Language.JAVA,
            "app.java",
            "public class Demo {\n    int run() {\n        int value = 1;\n"
            "        value = 2;\n        return value;\n    }\n}\n",
            SemanticBinding(JavaLanguage().parser, JavaSemanticSyntax()),
            "value",
        ),
    ],
)
def test_same_scope_redeclaration_keeps_one_symbol(
    language: Language,
    path: str,
    content: str,
    binding: SemanticBinding,
    name: str,
) -> None:
    """Grammars without sequential scopes keep one symbol for a repeated name."""
    index = _index(language, path, content, binding)
    assert len([symbol for symbol in index.symbols() if symbol.name == name]) == 1
