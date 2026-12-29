"""Verify analyzer registry test-binding identity and builtin binding composition."""

from dataclasses import replace

import pytest

from pluvy.diagnostics import AnalysisError
from pluvy.languages.go.test_syntax import GoTestSyntax
from pluvy.languages.javascript.external_test_syntax import JavaScriptExternalTestSyntax
from pluvy.languages.javascript.test_syntax import JavaScriptTestSyntax
from pluvy.languages.python.test_syntax import PythonTestSyntax
from pluvy.plugins.builtins import builtin_analyzers, builtin_languages
from pluvy.plugins.registry import AnalyzerRegistry
from pluvy.plugins.test_bindings import builtin_test_bindings
from pluvy.policy.models import Policy
from pluvy.semantics.testing.contracts import TestBinding as _TestBinding
from pluvy.source import Language, Source


def test_register_rejects_test_binding_parser_mismatch_without_publishing() -> None:
    plugins = {plugin.definition.language: plugin for plugin in builtin_languages()}
    analyzers = {analyzer.definition.language: analyzer for analyzer in builtin_analyzers()}
    analyzer = analyzers[Language.PYTHON]
    wrong_parser = plugins[Language.GO].parser
    assert wrong_parser is not analyzer.parser
    registry = AnalyzerRegistry()
    with pytest.raises(
        AnalysisError,
        match="Test binding parser does not match analyzer parser for builtin.python",
    ):
        registry.register(
            analyzer,
            _TestBinding(wrong_parser, PythonTestSyntax()),
        )
    assert registry.binding_for(Language.PYTHON) is None
    assert registry.language_for("app.py") is None
    try:
        findings = registry.analyze(Source("app.py", b"", Language.PYTHON), Policy())
    except AnalysisError as error:
        assert "No required analyzer registered" in str(error)
    else:
        raise AssertionError(f"expected AnalysisError, got {findings!r}")
    registry.register(
        analyzer,
        _TestBinding(analyzer.parser, PythonTestSyntax()),
    )
    assert registry.binding_for(Language.PYTHON) is not None


def test_register_reports_duplicate_identity_before_parser_mismatch() -> None:
    plugins = {plugin.definition.language: plugin for plugin in builtin_languages()}
    analyzers = {analyzer.definition.language: analyzer for analyzer in builtin_analyzers()}
    python_analyzer = analyzers[Language.PYTHON]
    duplicate = replace(analyzers[Language.GO], name=python_analyzer.name)
    registry = AnalyzerRegistry()
    registry.register(python_analyzer)
    with pytest.raises(AnalysisError, match="Duplicate or empty analyzer identity"):
        registry.register(
            duplicate,
            _TestBinding(plugins[Language.JAVA].parser, GoTestSyntax()),
        )
    assert registry.binding_for(Language.GO) is None
    assert registry.language_for("main.go") is None


def test_two_argument_test_binding_remains_compatible() -> None:
    plugins = {plugin.definition.language: plugin for plugin in builtin_languages()}
    analyzers = {analyzer.definition.language: analyzer for analyzer in builtin_analyzers()}
    plugin = plugins[Language.PYTHON]
    analyzer = analyzers[Language.PYTHON]
    binding = _TestBinding(plugin.parser, PythonTestSyntax())
    assert binding.external is None
    evidence = binding.evidence()
    assert evidence.core is binding.syntax
    assert evidence.external is None
    registry = AnalyzerRegistry()
    registry.register(analyzer, binding)
    assert registry.binding_for(Language.PYTHON) is binding
    findings = registry.analyze(
        Source("app.py", b"value: object = 1\n", Language.PYTHON),
        Policy(),
    )
    assert any(finding.rule == "type.annotation" for finding in findings)


def test_builtin_test_bindings_share_javascript_instances_and_leave_go_core_only() -> None:
    plugins = builtin_languages()
    bindings = builtin_test_bindings(plugins)
    by_language = {plugin.definition.language: plugin for plugin in plugins}
    assert set(bindings) == set(by_language)
    for language, binding in bindings.items():
        assert binding.parser is by_language[language].parser
    javascript = bindings[Language.JAVASCRIPT]
    typescript = bindings[Language.TYPESCRIPT]
    tsx = bindings[Language.TSX]
    assert javascript.syntax is typescript.syntax is tsx.syntax
    assert javascript.external is typescript.external is tsx.external
    assert isinstance(javascript.syntax, JavaScriptTestSyntax)
    assert isinstance(javascript.external, JavaScriptExternalTestSyntax)
    go_binding = bindings[Language.GO]
    assert isinstance(go_binding.syntax, GoTestSyntax)
    assert go_binding.external is None
