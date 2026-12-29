"""Exercise validation failure normalization at analyzer registration and execution."""

from dataclasses import dataclass

import pytest

from pluvy import cli
from pluvy.analysis.contracts import Analyzer
from pluvy.analysis.requirements import RuleRequirements
from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.diagnostics import AnalysisError, Finding
from pluvy.languages.python import PythonLanguage
from pluvy.plugins.profiles import AnalysisProfile
from pluvy.plugins.registry import AnalyzerRegistry
from pluvy.policy.models import Policy
from pluvy.source import Language, LanguageDefinition, Source


@dataclass
class _ValidatingAnalyzer(Analyzer):
    """A synthetic analyzer whose validation failure is controlled per call."""

    name: str = "test.validation"
    definition: LanguageDefinition = PythonLanguage().definition
    profile: AnalysisProfile = AnalysisProfile(("imports.wildcard",))
    semantic_binding: SemanticBinding | None = None
    api_version: int = 2
    rule_ids: tuple[str, ...] = ("imports.wildcard",)
    failure: RuntimeError | AnalysisError | None = None
    fail_from_call: int = 1
    validation_calls: int = 0

    def requirements(self, policy: Policy) -> RuleRequirements:
        """Declare usage evidence only while its rule remains enabled."""
        return RuleRequirements(
            usage_evidence="imports.wildcard" not in policy.checkers.disabled_rules()
        )

    def validate(self) -> None:
        """Fail according to the configured call threshold and failure instance."""
        self.validation_calls += 1
        if self.failure is not None and self.validation_calls >= self.fail_from_call:
            raise self.failure

    def analyze(
        self, source: Source, policy: Policy, session: AnalysisSession | None = None
    ) -> tuple[Finding, ...]:
        """Return one finding for the analyzed source."""
        return (
            Finding(
                path=source.path,
                line=1,
                column=1,
                rule="imports.wildcard",
                message=f"validation fixture for {source.path} ({policy.version}, {session!r})",
            ),
        )


def test_registration_normalizes_validation_failure_atomically() -> None:
    registry = AnalyzerRegistry()
    registry.register(_ValidatingAnalyzer())
    names = set(registry._names)
    analyzers = dict(registry._analyzers)
    definitions = dict(registry._languages._definitions)
    suffixes = dict(registry._languages._suffixes)
    semantics = dict(registry._semantics)
    test_bindings = dict(registry._test_bindings)
    failure = RuntimeError("registration boom")
    analyzer = _ValidatingAnalyzer(
        name="test.rejected",
        definition=LanguageDefinition(Language("rejected"), (".rejected",)),
        failure=failure,
    )

    with pytest.raises(
        AnalysisError,
        match=r"Analyzer test\.rejected validation failed: registration boom",
    ) as captured:
        registry.register(analyzer)

    assert captured.value.__cause__ is failure
    assert registry._names == names
    assert registry._analyzers == analyzers
    assert registry._languages._definitions == definitions
    assert registry._languages._suffixes == suffixes
    assert registry._semantics == semantics
    assert registry._test_bindings == test_bindings
    assert registry.language_for("example.rejected") is None
    assert registry.language_for("app.py") == Language.PYTHON


def test_analyze_normalizes_validation_failure() -> None:
    registry = AnalyzerRegistry()
    failure = RuntimeError("analyze boom")
    analyzer = _ValidatingAnalyzer(failure=failure, fail_from_call=2)
    registry.register(analyzer)
    source = Source("app.py", b"", Language.PYTHON)

    captured = pytest.raises(AnalysisError, registry.analyze, source, Policy())

    assert str(captured.value) == "Analyzer test.validation validation failed: analyze boom"
    assert captured.value.__cause__ is failure


def test_analyze_sources_normalizes_validation_failure() -> None:
    registry = AnalyzerRegistry()
    failure = RuntimeError("sources boom")
    analyzer = _ValidatingAnalyzer(failure=failure, fail_from_call=2)
    registry.register(analyzer)
    source = Source("app.py", b"", Language.PYTHON)

    captured = pytest.raises(AnalysisError, registry.analyze_sources, (source,), Policy())

    assert str(captured.value) == "Analyzer test.validation validation failed: sources boom"
    assert captured.value.__cause__ is failure


@pytest.mark.parametrize("boundary", ["register", "analyze", "analyze_sources"])
def test_validation_analysis_error_propagates_unchanged(boundary: str) -> None:
    registry = AnalyzerRegistry()
    original = AnalysisError("原始消息")
    analyzer = _ValidatingAnalyzer(
        failure=original,
        fail_from_call=1 if boundary == "register" else 2,
    )
    if boundary != "register":
        registry.register(analyzer)
    source = Source("app.py", b"", Language.PYTHON)

    if boundary == "register":
        captured = pytest.raises(AnalysisError, registry.register, analyzer)
    elif boundary == "analyze":
        captured = pytest.raises(AnalysisError, registry.analyze, source, Policy())
    else:
        captured = pytest.raises(AnalysisError, registry.analyze_sources, (source,), Policy())

    assert str(captured.value) == "原始消息"
    assert captured.value is original
    assert captured.value.__cause__ is None


def test_cli_reports_validation_failure_as_gate_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def invalid_registry() -> AnalyzerRegistry:
        analyzers = AnalyzerRegistry()
        analyzers.register(_ValidatingAnalyzer(failure=RuntimeError("cli validation boom")))
        return analyzers

    monkeypatch.setattr(cli, "registry", invalid_registry)
    exit_code = cli.main(["--all"])
    captured = capsys.readouterr()

    assert exit_code == 2
    assert captured.out == ""
    assert "Architecture gate error:" in captured.err
    assert "Analyzer test.validation validation failed: cli validation boom" in captured.err
