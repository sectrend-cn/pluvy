"""Own exact snapshot trees and the single mutable semantic resolution phase."""

from dataclasses import dataclass

from pluvy.analysis.configured_module_usage import ConfiguredModuleUsage
from pluvy.analysis.context import TreeContext
from pluvy.analysis.contracts import ContextParser
from pluvy.diagnostics import AnalysisError, SyntaxFailure
from pluvy.external_semantics.selection import ExternalSemantics, ExternalSemanticUsage
from pluvy.policy.models import Policy
from pluvy.semantics.boundaries import BoundaryEvidence
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import SemanticSyntax
from pluvy.semantics.project import ProjectUsage
from pluvy.source import Language, Source


@dataclass(frozen=True)
class SemanticBinding:
    """Bind a concrete parser and syntax capability at composition."""

    parser: ContextParser
    syntax: SemanticSyntax


class AnalysisSession:
    """Scope parse caches and mutable evidence to one immutable policy execution."""

    def __init__(self, policy: Policy) -> None:
        self.policy = policy
        self.external_semantics = ExternalSemantics.from_policy(policy)
        self.external_semantic_usage = ExternalSemanticUsage()
        self._configured_module_usage = ConfiguredModuleUsage(policy)
        self._contexts: dict[tuple[Source, int], TreeContext] = {}
        self._project: ProjectUsage | None = None
        self._rejected: dict[tuple[Source, int], SyntaxFailure] = {}
        self._syntaxes: dict[int, tuple[SemanticSyntax, SemanticSyntax]] = {}

    @property
    def configured_module_usage(self) -> ConfiguredModuleUsage:
        """Expose configured module liveness evidence collected for this session."""
        return self._configured_module_usage

    def context(self, source: Source, parser: ContextParser) -> TreeContext:
        """Include parser identity and exact bytes so grammar or content cannot alias."""
        key = source, id(parser)
        if key in self._rejected:
            raise self._rejected[key]
        if key not in self._contexts:
            self._contexts[key] = self._parse(source, parser)
        return self._contexts[key]

    def _parse(self, source: Source, parser: ContextParser) -> TreeContext:
        try:
            context = parser.parse(source, self.policy)
            context.external_semantics = self.external_semantics
            context.external_semantic_usage = self.external_semantic_usage
            return context
        except SyntaxFailure as error:
            self._rejected[source, id(parser)] = error
            for warning in error.warnings:
                warning.emit()
            raise
        except AnalysisError:
            raise
        except Exception as error:
            raise AnalysisError(f"Parser failed for {source.path}: {error}") from error

    def prepare(
        self,
        sources: tuple[Source, ...],
        bindings: dict[Language, SemanticBinding],
        prepare_usage: bool = True,
    ) -> None:
        """Resolve the complete snapshot set before exposing evidence to any rule."""
        try:
            self._prepare(sources, bindings, prepare_usage)
        except AnalysisError:
            raise
        except Exception as error:
            raise AnalysisError(f"Semantic preparation failed: {error}") from error

    def _prepare(
        self,
        sources: tuple[Source, ...],
        bindings: dict[Language, SemanticBinding],
        prepare_usage: bool,
    ) -> None:
        indexes = self._indexes(sources, bindings)
        self._configured_module_usage.collect(indexes)
        if not indexes:
            return
        self._project = ProjectUsage(self._complete_indexes(indexes))
        if prepare_usage:
            self._project.prepare()
        else:
            self._project.link()
        for index in indexes:
            index.context.boundary_evidence = BoundaryEvidence(index)
        if prepare_usage:
            usage = self._project.evidence()
            for index in indexes:
                index.context.usage_evidence = usage

    def _indexes(
        self, sources: tuple[Source, ...], bindings: dict[Language, SemanticBinding]
    ) -> list[SemanticIndex]:
        indexes: list[SemanticIndex] = []
        for source in dict.fromkeys(sources):
            binding = bindings.get(source.language)
            if binding is None:
                continue
            try:
                context = self.context(source, binding.parser)
            except SyntaxFailure:
                continue
            if context.semantic_index is None:
                context.semantic_index = SemanticIndex(context, self._syntax(binding.syntax))
            indexes.append(context.semantic_index)
        return indexes

    def _complete_indexes(self, indexes: list[SemanticIndex]) -> tuple[SemanticIndex, ...]:
        return tuple(index for index in indexes if not index.context.root.has_error)

    def _syntax(self, syntax: SemanticSyntax) -> SemanticSyntax:
        """Own one session-scoped instance of each composed semantic syntax.

        The cache keys on the composed instance's identity and holds that instance, so a
        third-party adapter with dataclass equality still derives exactly one session
        without being hashable and without its identifier being reused by another object.
        """
        key = id(syntax)
        cached = self._syntaxes.get(key)
        if cached is not None:
            return cached[1]
        session = syntax.for_session()
        self._syntaxes[key] = (syntax, session)
        return session
