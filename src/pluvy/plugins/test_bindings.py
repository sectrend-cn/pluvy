"""Compose builtin language parsers with their test syntax capabilities."""

from dataclasses import dataclass

from pluvy.diagnostics import AnalysisError
from pluvy.languages.go.test_syntax import GoTestSyntax
from pluvy.languages.java.external_test_syntax import JavaExternalTestSyntax
from pluvy.languages.java.test_syntax import JavaTestSyntax
from pluvy.languages.javascript.external_test_syntax import JavaScriptExternalTestSyntax
from pluvy.languages.javascript.test_syntax import JavaScriptTestSyntax
from pluvy.languages.python.external_test_syntax import PythonExternalTestSyntax
from pluvy.languages.python.test_syntax import PythonTestSyntax
from pluvy.languages.rust.external_test_syntax import RustExternalTestSyntax
from pluvy.languages.rust.test_syntax import RustTestSyntax
from pluvy.plugins.languages import LanguagePlugin
from pluvy.semantics.testing.contracts import ExternalTestSyntax, TestBinding, TestSyntax
from pluvy.source import Language


@dataclass(frozen=True)
class _TestSyntaxPair:
    """Pair core test syntax with optional external declarations."""

    core: TestSyntax
    external: ExternalTestSyntax | None = None


def builtin_test_bindings(
    languages: tuple[LanguagePlugin, ...],
) -> dict[Language, TestBinding]:
    """Bind each builtin grammar to the test syntax that owns its dialect."""
    javascript = JavaScriptTestSyntax()
    javascript_external = JavaScriptExternalTestSyntax()
    syntaxes: dict[Language, _TestSyntaxPair] = {
        Language.PYTHON: _TestSyntaxPair(PythonTestSyntax(), PythonExternalTestSyntax()),
        Language.GO: _TestSyntaxPair(GoTestSyntax()),
        Language.JAVASCRIPT: _TestSyntaxPair(javascript, javascript_external),
        Language.TYPESCRIPT: _TestSyntaxPair(javascript, javascript_external),
        Language.TSX: _TestSyntaxPair(javascript, javascript_external),
        Language.JAVA: _TestSyntaxPair(JavaTestSyntax(), JavaExternalTestSyntax()),
        Language.RUST: _TestSyntaxPair(RustTestSyntax(), RustExternalTestSyntax()),
    }
    bindings: dict[Language, TestBinding] = {}
    for plugin in languages:
        language = plugin.definition.language
        syntax = syntaxes.get(language)
        if syntax is None:
            raise AnalysisError(f"No test syntax registered for {language}")
        bindings[language] = TestBinding(plugin.parser, syntax.core, syntax.external)
    return bindings
