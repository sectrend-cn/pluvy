"""Validated analyzer registration and source-discovery ownership."""

from collections.abc import Callable
from types import FunctionType, MappingProxyType, MethodType
from typing import Protocol, runtime_checkable

from pluvy.analysis.contracts import Analyzer, ContextParser
from pluvy.analysis.requirements import RuleRequirements
from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.diagnostics import AnalysisError, Finding
from pluvy.external_semantics.capabilities import (
    ExternalSemanticCapabilities,
    ExternalSemanticCapabilityMap,
)
from pluvy.external_semantics.catalog import ExternalSemanticCatalog
from pluvy.external_semantics.declarations import ExternalDeclaration, ExternalProfile
from pluvy.external_semantics.selection import ExternalSemantics
from pluvy.plugins.languages import LanguageRegistry
from pluvy.policy.models import Policy
from pluvy.semantics.model import SemanticSyntax
from pluvy.semantics.testing.contracts import TestBinding
from pluvy.source import Language, Source


@runtime_checkable
class _ParserAnalyzer(Protocol):
    """Expose the parser identity that a registered test binding must match."""

    @property
    def parser(self) -> ContextParser: ...


@runtime_checkable
class _ExternalSemanticsAnalyzer(Protocol):
    """Expose optional analyzer-owned external semantic capabilities."""

    @property
    def external_semantic_capabilities(self) -> ExternalSemanticCapabilities | None: ...


class AnalyzerRegistry:
    """Own unique language identities, suffixes, and mandatory rule coverage."""

    def __init__(self) -> None:
        self._names: set[str] = set()
        self._analyzers: dict[Language, Analyzer] = {}
        self._languages = LanguageRegistry()
        self._semantics: dict[Language, SemanticBinding] = {}
        self._test_bindings: dict[Language, TestBinding] = {}
        self._external_capabilities: dict[Language, ExternalSemanticCapabilities] = {}

    def register(self, analyzer: Analyzer, test_binding: TestBinding | None = None) -> None:
        """Validate a whole registration before publishing any of its state."""
        self._validate(analyzer)
        if test_binding is not None and (
            not isinstance(analyzer, _ParserAnalyzer) or test_binding.parser is not analyzer.parser
        ):
            raise AnalysisError(
                f"Test binding parser does not match analyzer parser for {analyzer.name}"
            )
        capabilities = self._validate_external_capabilities(analyzer, test_binding)
        definition = analyzer.definition
        self._languages.register(definition)
        self._names.add(analyzer.name)
        self._analyzers[definition.language] = analyzer
        if analyzer.semantic_binding is not None:
            self._semantics[definition.language] = analyzer.semantic_binding
        if test_binding is not None:
            self._test_bindings[definition.language] = test_binding
        if capabilities is not None:
            self._external_capabilities[definition.language] = capabilities

    def _validate_external_capabilities(
        self, analyzer: Analyzer, test_binding: TestBinding | None
    ) -> ExternalSemanticCapabilities | None:
        declared = self._declared_external_capabilities(analyzer)
        if declared is None:
            return None
        allowed = set(analyzer.rule_ids)
        unsupported = {
            consumer
            for capability in declared.declarations
            for consumer in capability.consumers
            if consumer != "test.deletion" and consumer not in allowed
        }
        if unsupported:
            raise AnalysisError(
                f"Analyzer {analyzer.name} declares unsupported external semantic consumers: "
                f"{', '.join(sorted(unsupported))}"
            )
        if test_binding is None:
            return declared.without_consumers(frozenset({"test.deletion"}))
        return declared

    @staticmethod
    def _declared_external_capabilities(
        analyzer: Analyzer,
    ) -> ExternalSemanticCapabilities | None:
        if not isinstance(analyzer, _ExternalSemanticsAnalyzer):
            return None
        return analyzer.external_semantic_capabilities

    def _validate(self, analyzer: Analyzer) -> None:
        if not analyzer.name or analyzer.name in self._names:
            raise AnalysisError(f"Duplicate or empty analyzer identity: {analyzer.name!r}")
        if analyzer.api_version != 2:
            raise AnalysisError(f"Unsupported analyzer API version: {analyzer.api_version}")
        self._validate_capabilities(analyzer)
        self._languages.validate(analyzer.definition)
        self._validate_rules(analyzer)
        self._validate_analyzer(analyzer)

    def _validate_analyzer(self, analyzer: Analyzer) -> None:
        try:
            analyzer.validate()
        except AnalysisError:
            raise
        except Exception as error:
            raise AnalysisError(f"Analyzer {analyzer.name} validation failed: {error}") from error

    def _validate_capabilities(self, analyzer: Analyzer) -> None:
        """Reject registered extension objects that lack required runtime capabilities."""
        try:
            requirements = analyzer.requirements
        except AttributeError as error:
            raise AnalysisError(
                f"Analyzer {analyzer.name} is missing required capability: requirements(policy)"
            ) from error
        if self._is_requirements_stub(requirements):
            raise AnalysisError(
                f"Analyzer {analyzer.name} is missing required capability: requirements(policy)"
            )
        binding = analyzer.semantic_binding
        if binding is not None:
            try:
                semantic_peers = binding.syntax.semantic_peers
            except AttributeError as error:
                raise AnalysisError(
                    f"Analyzer {analyzer.name} semantic syntax is missing required capability: "
                    "semantic_peers()"
                ) from error
            if self._is_semantic_peers_stub(semantic_peers):
                raise AnalysisError(
                    f"Analyzer {analyzer.name} semantic syntax is missing required capability: "
                    "semantic_peers()"
                )

    @staticmethod
    def _is_requirements_stub(
        member: Callable[[Policy], RuleRequirements],
    ) -> bool:
        return (isinstance(member, FunctionType) and member is Analyzer.requirements) or (
            isinstance(member, MethodType) and member.__func__ is Analyzer.requirements
        )

    @staticmethod
    def _is_semantic_peers_stub(member: Callable[[], frozenset[Language]]) -> bool:
        return (isinstance(member, FunctionType) and member is SemanticSyntax.semantic_peers) or (
            isinstance(member, MethodType) and member.__func__ is SemanticSyntax.semantic_peers
        )

    def _validate_rules(self, analyzer: Analyzer) -> None:
        rules = analyzer.rule_ids
        if not rules or len(set(rules)) != len(rules) or any(not rule for rule in rules):
            raise AnalysisError(f"Invalid rule declarations for analyzer: {analyzer.name}")
        analyzer.profile.validate(rules)

    def language_for(self, path: str) -> Language | None:
        """Discover sources using the same registrations that execute checks."""
        return self._languages.language_for(path)

    def to_utf8(self, language: Language, path: str, content: bytes) -> bytes:
        """Convert stored source bytes to snapshot UTF-8 with the language's own encoding."""
        return self._languages.to_utf8(language, path, content)

    def binding_for(self, language: Language) -> TestBinding | None:
        """Resolve the test binding registered with a language analyzer, if any."""
        return self._test_bindings.get(language)

    def external_semantic_capabilities(self) -> ExternalSemanticCapabilityMap:
        """Return the immutable registered language capability map."""
        return MappingProxyType(self._external_capabilities)

    def validate_external_semantics(self, policy: Policy) -> None:
        """Fail closed when a requested declaration has no supporting capability."""
        _compiled = ExternalSemantics.from_policy(policy)
        for configured in policy.external_semantics.profiles:
            self._validate_profile(configured.profile, configured.origin, require_analyzer=True)
        disabled = frozenset(policy.external_semantics.disable_builtin_profiles)
        for profile in ExternalSemanticCatalog.builtin().profiles:
            if profile.id not in disabled:
                self._validate_profile(profile, None, require_analyzer=False)

    def _validate_profile(
        self,
        profile: ExternalProfile,
        origin: str | None,
        require_analyzer: bool,
    ) -> None:
        for language_id in profile.languages:
            language = Language(language_id)
            if not require_analyzer and self._external_capabilities.get(language) is None:
                continue
            for index, declaration in enumerate(profile.declarations):
                reason = self._unsupported_reason(language, declaration)
                if reason is not None:
                    variant_text = "+".join(
                        sorted(ExternalSemanticCapabilities.variants_of(declaration))
                    )
                    raise AnalysisError(
                        f"External semantic capability failure (origin={origin!r}, "
                        f"profile={profile.id!r}, index={index}, language={str(language)!r}, "
                        f"kind={declaration.kind!r}, variant={variant_text!r}): {reason}"
                    )

    def _unsupported_reason(
        self, language: Language, declaration: ExternalDeclaration
    ) -> str | None:
        analyzer = self._analyzers.get(language)
        if analyzer is None:
            return "no analyzer is registered"
        capabilities = self._external_capabilities.get(language)
        if capabilities is None:
            return f"analyzer {analyzer.name!r} declares no external semantic capabilities"
        if not capabilities.consumers_for(declaration):
            return "unsupported declaration"
        return None

    def analyze(
        self, source: Source, policy: Policy, session: AnalysisSession | None = None
    ) -> tuple[Finding, ...]:
        """Run the required analyzer and fail closed if it is absent or broken."""
        self.validate_external_semantics(policy)
        return self._analyze_source(source, policy, session)

    def _analyze_source(
        self, source: Source, policy: Policy, session: AnalysisSession | None = None
    ) -> tuple[Finding, ...]:
        analyzer = self._analyzers.get(source.language)
        if analyzer is None:
            raise AnalysisError(f"No required analyzer registered for {source.language}")
        self._validate_analyzer(analyzer)
        disabled = policy.checkers.disabled_rules()
        if all(rule in disabled for rule in analyzer.rule_ids):
            return ()
        try:
            findings = analyzer.analyze(source, policy, session)
            if any(finding.rule not in analyzer.rule_ids for finding in findings):
                raise AnalysisError(f"Analyzer {analyzer.name} emitted an undeclared rule")
            return tuple(finding for finding in findings if finding.rule not in disabled)
        except AnalysisError:
            raise
        except Exception as error:
            raise AnalysisError(f"Analyzer {analyzer.name} failed: {error}") from error

    def analyze_sources(
        self,
        sources: tuple[Source, ...],
        policy: Policy,
        references: tuple[Source, ...] = (),
        session: AnalysisSession | None = None,
    ) -> tuple[Finding, ...]:
        """Prepare project evidence before local rules consume shared contexts."""
        self.validate_external_semantics(policy)
        for analyzer in self._analyzers.values():
            self._validate_analyzer(analyzer)
        session = session if session is not None else AnalysisSession(policy)
        requirements = self._requirements(sources, policy)
        prepare_usage = any(item.usage_evidence for item in requirements.values())
        references = self._unselected_references(sources, references)
        bindings = self._semantic_bindings(
            self._binding_requirements(requirements, references, policy)
        )
        snapshots = self._snapshots(sources, references, bindings)
        session.prepare(snapshots, bindings, prepare_usage=prepare_usage)
        return tuple(f for source in sources for f in self._analyze_source(source, policy, session))

    def needs_usage(self, sources: tuple[Source, ...], policy: Policy) -> bool:
        """Report whether any selected source language enables a usage evidence consumer."""
        return any(item.usage_evidence for item in self._requirements(sources, policy).values())

    def _requirements(
        self, sources: tuple[Source, ...], policy: Policy
    ) -> dict[Language, RuleRequirements]:
        requirements: dict[Language, RuleRequirements] = {}
        for source in sources:
            if source.language in requirements or source.language not in self._analyzers:
                continue
            requirements[source.language] = self._analyzers[source.language].requirements(policy)
        return requirements

    def _binding_requirements(
        self,
        requirements: dict[Language, RuleRequirements],
        references: tuple[Source, ...],
        policy: Policy,
    ) -> dict[Language, RuleRequirements]:
        """Add usage-consuming reference languages when sources need usage evidence."""
        if not any(item.usage_evidence for item in requirements.values()):
            return requirements
        reference_requirements = self._requirements(references, policy)
        return {
            **requirements,
            **{
                language: item
                for language, item in reference_requirements.items()
                if language not in requirements and item.usage_evidence
            },
        }

    def _semantic_bindings(
        self, requirements: dict[Language, RuleRequirements]
    ) -> dict[Language, SemanticBinding]:
        pending = [language for language, item in requirements.items() if item.requires_semantics]
        selected: set[Language] = set()
        while pending:
            language = pending.pop()
            if language in selected:
                continue
            selected.add(language)
            binding = self._semantics.get(language)
            if binding is not None:
                pending.extend(binding.syntax.semantic_peers() - selected)
        return {
            language: binding
            for language, binding in self._semantics.items()
            if language in selected
        }

    def _unselected_references(
        self, sources: tuple[Source, ...], references: tuple[Source, ...]
    ) -> tuple[Source, ...]:
        selected = {(source.language, source.path) for source in sources}
        return tuple(
            source for source in references if (source.language, source.path) not in selected
        )

    def _snapshots(
        self,
        sources: tuple[Source, ...],
        references: tuple[Source, ...],
        bindings: dict[Language, SemanticBinding],
    ) -> tuple[Source, ...]:
        unique = tuple(dict.fromkeys((*sources, *references)))
        seen: dict[tuple[Language, str], Source] = {}
        for source in unique:
            key = source.language, source.path
            if key in seen and seen[key] != source and source.language in bindings:
                raise AnalysisError(f"Conflicting semantic snapshots for {source.path}")
            seen[key] = source
        return unique
