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
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.source import Language, Source


def _index(language: Language, path: str, content: str, binding: SemanticBinding) -> SemanticIndex:
    source = Source(path, content.encode(), language)
    session = AnalysisSession(Policy())
    session.prepare((source,), {language: binding})
    return session.context(source, binding.parser).require_index()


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
