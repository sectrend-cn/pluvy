"""Verify fail-closed external semantic capability registration and validation."""

import subprocess
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from pluvy.analysis.analyzer import TypedAnalyzer
from pluvy.analysis.context import TreeContext
from pluvy.analysis.requirements import RuleRequirements
from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.cli import main
from pluvy.diagnostics import AnalysisError, Finding
from pluvy.external_semantics.capabilities import (
    ConsumerCapability,
    DeclarationCapability,
    DeclarationVariant,
    ExternalSemanticCapabilities,
)
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    DecoderApi,
    EncoderApi,
    ExternalDeclaration,
    ExternalProfile,
    ExternalSemanticsOptions,
    SiblingMethodReference,
)
from pluvy.external_semantics.declarations import TestAnnotation as _TestAnnotation
from pluvy.parsing.treesitter import TreeParser
from pluvy.plugins.builtins import builtin_analyzers, builtin_languages, builtin_registry
from pluvy.plugins.capabilities import builtin_external_semantic_capabilities
from pluvy.plugins.profiles import AnalysisProfile
from pluvy.plugins.registry import AnalyzerRegistry
from pluvy.plugins.test_bindings import builtin_test_bindings
from pluvy.policy.models import Checkers, Policy
from pluvy.source import Language, LanguageDefinition, Source

_ORIGIN = "external_semantics/custom.json"
_DISK_ORIGIN = ".pluvy/external_semantics/custom.json"
_LEGACY = Language("legacy")
_MODE_FLAGS: dict[str, tuple[str, ...]] = {
    "all": ("--all",),
    "base": ("--base", "HEAD"),
    "staged": ("--staged",),
}


def _variants(*variants: DeclarationVariant) -> frozenset[DeclarationVariant]:
    return frozenset(variants)


def _consumers(*consumers: ConsumerCapability) -> frozenset[ConsumerCapability]:
    return frozenset(consumers)


def _configured(
    identifier: str,
    language: str,
    declarations: tuple[ExternalDeclaration, ...],
) -> ConfiguredExternalProfile:
    return ConfiguredExternalProfile(
        profile=ExternalProfile(
            schema_version=1,
            id=identifier,
            languages=(language,),
            declarations=declarations,
        ),
        origin=_ORIGIN,
    )


def _policy(*profiles: ConfiguredExternalProfile, disable: tuple[str, ...] = ()) -> Policy:
    return Policy(
        external_semantics=ExternalSemanticsOptions(
            disable_builtin_profiles=disable,
            profiles=profiles,
        )
    )


def _builtin_analyzer(language: Language) -> TypedAnalyzer:
    analyzers = {analyzer.definition.language: analyzer for analyzer in builtin_analyzers()}
    return analyzers[language]


def _python_with_capabilities(
    capabilities: ExternalSemanticCapabilities,
) -> TypedAnalyzer:
    return replace(
        _builtin_analyzer(Language.PYTHON),
        external_semantic_capabilities=capabilities,
    )


@dataclass(frozen=True)
class _LegacyAnalyzer:
    name: str = "custom.legacy"
    definition: LanguageDefinition = LanguageDefinition(_LEGACY, (".legacy",))
    profile: AnalysisProfile = AnalysisProfile(("type.suppression",))
    rule_ids: tuple[str, ...] = ("type.suppression",)
    api_version: int = 2
    semantic_binding: SemanticBinding | None = None

    def requirements(self, policy: Policy) -> RuleRequirements:
        _ = policy
        return RuleRequirements()

    def needs_semantics(self, policy: Policy) -> bool:
        _ = policy
        return False

    def validate(self) -> None:
        return None

    def analyze(
        self, source: Source, policy: Policy, session: AnalysisSession | None = None
    ) -> tuple[Finding, ...]:
        _ = source, policy, session
        return ()


@dataclass(frozen=True)
class _ExpectedFailure:
    origin: str | None
    profile: str
    index: int
    language: str
    kind: str
    variant: str
    reason: str

    def message(self) -> str:
        return (
            f"External semantic capability failure (origin={self.origin!r}, "
            f"profile={self.profile!r}, index={self.index}, language={self.language!r}, "
            f"kind={self.kind!r}, variant={self.variant!r}): {self.reason}"
        )


def test_registration_rejects_consumer_outside_rules_without_partial_state() -> None:
    capabilities = ExternalSemanticCapabilities(
        (
            DeclarationCapability(
                "erased_type",
                _variants("qualified_name"),
                _consumers("type.annotation"),
            ),
        )
    )
    analyzer = replace(
        _builtin_analyzer(Language.JAVASCRIPT),
        external_semantic_capabilities=capabilities,
    )
    registry = AnalyzerRegistry()
    with pytest.raises(AnalysisError, match="type.annotation"):
        registry.register(analyzer)
    assert registry.language_for("app.js") is None
    assert dict(registry.external_semantic_capabilities()) == {}
    with pytest.raises(AnalysisError, match="No required analyzer"):
        _result = registry.analyze(Source("app.js", b"", Language.JAVASCRIPT), Policy())


def test_registration_strips_test_deletion_without_test_binding() -> None:
    declared = builtin_external_semantic_capabilities()[Language.PYTHON]
    analyzer = _python_with_capabilities(declared)
    registry = AnalyzerRegistry()
    registry.register(analyzer)
    stored = registry.external_semantic_capabilities()[Language.PYTHON]
    assert stored == declared.without_consumers(_consumers("test.deletion"))
    assert all("test.deletion" not in capability.consumers for capability in stored.declarations)


def test_registration_keeps_test_deletion_with_test_binding() -> None:
    declared = builtin_external_semantic_capabilities()[Language.PYTHON]
    analyzer = _python_with_capabilities(declared)
    binding = builtin_test_bindings(builtin_languages())[Language.PYTHON]
    registry = AnalyzerRegistry()
    registry.register(analyzer, binding)
    assert registry.external_semantic_capabilities()[Language.PYTHON] == declared


def test_legacy_analyzer_registers_without_capability_entry() -> None:
    registry = AnalyzerRegistry()
    registry.register(_LegacyAnalyzer())
    assert registry.language_for("example.legacy") == _LEGACY
    assert dict(registry.external_semantic_capabilities()) == {}


def test_validation_reports_missing_analyzer_with_exact_message() -> None:
    profile = _configured(
        "custom",
        "go",
        (SiblingMethodReference(annotation="pkg.Annotation", argument="value"),),
    )
    with pytest.raises(AnalysisError) as error:
        AnalyzerRegistry().validate_external_semantics(_policy(profile))
    assert (
        str(error.value)
        == _ExpectedFailure(
            origin=_ORIGIN,
            profile="custom",
            index=0,
            language="go",
            kind="sibling_method_reference",
            variant="sibling_method",
            reason="no analyzer is registered",
        ).message()
    )


def test_validation_reports_analyzer_without_capabilities_with_exact_message() -> None:
    registry = AnalyzerRegistry()
    registry.register(_LegacyAnalyzer())
    profile = _configured("custom", "legacy", (EncoderApi(call="pkg.encode"),))
    with pytest.raises(AnalysisError) as error:
        registry.validate_external_semantics(_policy(profile))
    assert (
        str(error.value)
        == _ExpectedFailure(
            origin=_ORIGIN,
            profile="custom",
            index=0,
            language="legacy",
            kind="encoder_api",
            variant="single",
            reason="analyzer 'custom.legacy' declares no external semantic capabilities",
        ).message()
    )


def test_validation_reports_unsupported_declaration_at_index_with_exact_message() -> None:
    profile = _configured(
        "custom",
        "python",
        (
            EncoderApi(call="pkg.encode"),
            _TestAnnotation(annotation="Test", evidence="simple_name"),
        ),
    )
    with pytest.raises(AnalysisError) as error:
        builtin_registry().validate_external_semantics(_policy(profile))
    assert (
        str(error.value)
        == _ExpectedFailure(
            origin=_ORIGIN,
            profile="custom",
            index=1,
            language="python",
            kind="test_annotation",
            variant="simple_name",
            reason="unsupported declaration",
        ).message()
    )


def test_validation_reports_enabled_builtin_profile_without_origin() -> None:
    registry = AnalyzerRegistry()
    registry.register(_python_with_capabilities(ExternalSemanticCapabilities()))
    with pytest.raises(AnalysisError) as error:
        registry.validate_external_semantics(Policy())
    assert (
        str(error.value)
        == _ExpectedFailure(
            origin=None,
            profile="foreign-suppressions",
            index=0,
            language="python",
            kind="comment_suppression",
            variant="comments+exact+token",
            reason="unsupported declaration",
        ).message()
    )


def test_validation_skips_builtin_profiles_for_undeclared_analyzers() -> None:
    analyzer = replace(
        _builtin_analyzer(Language.PYTHON),
        external_semantic_capabilities=None,
    )
    registry = AnalyzerRegistry()
    registry.register(analyzer)
    registry.validate_external_semantics(Policy())


@pytest.mark.parametrize(
    ("policy", "message"),
    (
        (
            _policy(disable=("unknown",)),
            "Unknown built-in external semantic profile: unknown",
        ),
        (
            _policy(
                _configured("custom", "python", (EncoderApi(call="pkg.encode"),)),
                _configured("custom", "python", (DecoderApi(call="pkg.decode"),)),
            ),
            "Duplicate external semantic profile identifier: custom",
        ),
        (
            _policy(_configured("junit", "java", (_TestAnnotation(annotation="pkg.Test"),))),
            "External semantic profile conflicts with enabled built-in: junit",
        ),
        (
            _policy(
                _configured(
                    "duplicate-declarations",
                    "python",
                    (
                        EncoderApi(call="pkg.encode"),
                        EncoderApi(call="pkg.encode"),
                    ),
                )
            ),
            "Conflicting external semantic declaration for python: pkg.encode",
        ),
    ),
)
def test_validation_preserves_external_semantics_value_errors(policy: Policy, message: str) -> None:
    with pytest.raises(ValueError) as error:
        builtin_registry().validate_external_semantics(policy)
    assert str(error.value) == message


def _counted_parsers(
    monkeypatch: pytest.MonkeyPatch,
    calls: Counter[tuple[str, bytes]],
) -> None:
    original = TreeParser.parse

    def counting_parse(self: TreeParser, source: Source, policy: Policy) -> TreeContext:
        calls[source.path, source.content] += 1
        return original(self, source, policy)

    monkeypatch.setattr(TreeParser, "parse", counting_parse)


def test_registry_entry_points_fail_closed_before_any_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _configured(
        "custom",
        "python",
        (_TestAnnotation(annotation="Test", evidence="simple_name"),),
    )
    policy = _policy(profile)
    source = Source("app.py", b"def run() -> int:\n    return 1\n", Language.PYTHON)
    calls: Counter[tuple[str, bytes]] = Counter()
    _counted_parsers(monkeypatch, calls)
    registry = builtin_registry()
    expected = _ExpectedFailure(
        origin=_ORIGIN,
        profile="custom",
        index=0,
        language="python",
        kind="test_annotation",
        variant="simple_name",
        reason="unsupported declaration",
    ).message()
    with pytest.raises(AnalysisError) as single_error:
        _result = registry.analyze(source, policy)
    assert str(single_error.value) == expected
    with pytest.raises(AnalysisError) as empty_error:
        _result = registry.analyze_sources((), policy)
    assert str(empty_error.value) == expected
    with pytest.raises(AnalysisError) as project_error:
        _result = registry.analyze_sources((source,), policy)
    assert str(project_error.value) == expected
    assert not calls


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(
        ("git", "-C", str(root), *arguments),
        check=True,
        capture_output=True,
        text=True,
    )


def _write_invalid_profile(root: Path) -> None:
    directory = root / ".pluvy/external_semantics"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "custom.json").write_text(
        '{"schema_version":1,"id":"custom","languages":["rust"],"declarations":['
        '{"kind":"erased_type","name":"Value","evidence":"terminal_name"}]}'
    )


def _write_disabled_config(root: Path) -> None:
    names = sorted(state.definition.name for state in Checkers().checker_states())
    entries = ", ".join(f'"{name}": {{"enabled": false}}' for name in names)
    (root / ".pluvy/pluvy.json").write_text(f'{{"checkers": {{{entries}}}}}\n')


def _arguments(root: Path, mode: str) -> list[str]:
    return ["--root", str(root), *_MODE_FLAGS[mode]]


def _prepare_repository(root: Path, scenario: str, mode: str) -> None:
    _write_invalid_profile(root)
    if scenario == "disabled":
        _write_disabled_config(root)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "add invalid profile")
    if mode == "staged":
        (root / "app.py").write_text("def run() -> int:\n    return 2\n")
        _git(root, "add", "app.py")
    elif mode == "base":
        (root / "app.py").write_text("def run() -> int:\n    return 2\n")


@pytest.mark.parametrize("mode", ("all", "base", "staged"))
@pytest.mark.parametrize("scenario", ("disabled", "unselected"))
def test_cli_modes_fail_closed_before_source_parsing(
    repository: Path,
    scenario: str,
    mode: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _prepare_repository(repository, scenario, mode)
    calls: Counter[tuple[str, bytes]] = Counter()
    _counted_parsers(monkeypatch, calls)
    assert main(_arguments(repository, mode)) == 2
    expected = (
        "Architecture gate error: "
        + _ExpectedFailure(
            origin=_DISK_ORIGIN,
            profile="custom",
            index=0,
            language="rust",
            kind="erased_type",
            variant="terminal_name",
            reason="unsupported declaration",
        ).message()
    )
    assert capsys.readouterr().err.strip() == expected
    assert not calls
