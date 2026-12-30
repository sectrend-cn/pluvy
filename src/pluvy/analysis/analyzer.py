"""Language-independent execution over a parser's concrete context contract."""

import logging
from dataclasses import dataclass, field

from pluvy.analysis.context import TreeContext
from pluvy.analysis.contracts import Analyzer, ContextParser
from pluvy.analysis.requirements import RuleRequirements
from pluvy.analysis.scopes import AffectedScopes, ScopeSyntax
from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.diagnostics import AnalysisError, Finding, SyntaxFailure
from pluvy.external_semantics.capabilities import ExternalSemanticCapabilities
from pluvy.plugins.bundles import BundleRegistry
from pluvy.plugins.profiles import AnalysisProfile
from pluvy.policy.models import Policy
from pluvy.semantics.model import SemanticSyntax
from pluvy.source import LanguageDefinition, Source
from pluvy.suppressions import (
    CommentSuppressions,
    DirectiveSyntax,
    ParsedSuppressions,
    SuppressionEvidence,
)


@dataclass(frozen=True, slots=True)
class TypedAnalyzer(Analyzer):
    """Compose one context parser and its compatible registered rule objects."""

    name: str = field()
    definition: LanguageDefinition = field()
    parser: ContextParser
    bundles: BundleRegistry
    profile: AnalysisProfile = field()
    semantics: SemanticSyntax | None = None
    api_version: int = 2
    scopes: ScopeSyntax | None = None
    directives: DirectiveSyntax | None = None
    external_semantic_capabilities: ExternalSemanticCapabilities | None = None

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        """Validate late bundle additions independently of checker enable flags."""
        self.profile.validate(self.rule_ids)
        if self.bundles.requires_semantics and self.semantics is None:
            raise AnalysisError("Required semantic capability is unavailable")

    def requirements(self, policy: Policy) -> RuleRequirements:
        """Collect semantic and usage needs from enabled rule consumers."""
        return self.bundles.requirements(policy.checkers.disabled_rules())

    def needs_semantics(self, policy: Policy) -> bool:
        """Select evidence work using enabled consumer requirements."""
        return self.requirements(policy).requires_semantics

    @property
    def semantic_binding(self) -> SemanticBinding | None:
        if self.semantics is None:
            return None
        return SemanticBinding(self.parser, self.semantics)

    @property
    def rule_ids(self) -> tuple[str, ...]:
        return self.bundles.rule_ids

    def analyze(
        self, source: Source, policy: Policy, session: AnalysisSession | None = None
    ) -> tuple[Finding, ...]:
        self.validate()
        if session is not None and session.policy != policy:
            raise AnalysisError("Analysis session policy does not match this execution")
        if source.language != self.definition.language:
            raise AnalysisError(f"{self.name} cannot analyze {source.language}")
        if self.profile.optional_unavailable:
            logging.getLogger(__name__).warning(
                "Optional analyses unavailable for %r: %s",
                source.path,
                ", ".join(self.profile.optional_unavailable),
            )
        disabled = policy.checkers.disabled_rules()
        if all(rule in disabled for rule in self.rule_ids):
            return ()
        try:
            context = self._context(source, policy, session)
        except SyntaxFailure:
            return ()
        return self._findings(context, disabled)

    def _findings(self, context: TreeContext, disabled: frozenset[str]) -> tuple[Finding, ...]:
        if self.directives is not None:
            context.suppression_evidence = SuppressionEvidence.prepare(self.directives, context)
        findings = self.bundles.run(context, disabled)
        suppressions = (
            CommentSuppressions(self.directives, self.rule_ids).parse(context)
            if self.directives is not None
            else ParsedSuppressions()
        )
        lines: frozenset[int] | None = None
        if context.source.changed_lines is not None:
            if self.scopes is None:
                raise AnalysisError(f"Affected-scope capability unavailable for {self.name}")
            scopes = AffectedScopes(self.scopes)
            lines = scopes.lines(context, suppressions.target_lines(context.source.changed_lines))
            findings = tuple(finding for finding in findings if scopes.includes(finding, lines))
        findings = suppressions.apply(findings, lines)
        return tuple(
            sorted(
                (finding for finding in findings if finding.rule not in disabled), key=_finding_key
            )
        )

    def _context(
        self, source: Source, policy: Policy, session: AnalysisSession | None
    ) -> TreeContext:
        active = session or AnalysisSession(policy)
        requirements = self.requirements(policy)
        if session is None and self.semantics is not None and requirements.requires_semantics:
            active.prepare(
                (source,),
                {source.language: SemanticBinding(self.parser, self.semantics)},
                prepare_usage=requirements.usage_evidence,
            )
        return active.context(source, self.parser)


def _finding_key(finding: Finding) -> tuple[str, int, int, str, str]:
    return finding.path, finding.line, finding.column, finding.rule, finding.message


__all__ = ["SyntaxFailure", "TypedAnalyzer"]
