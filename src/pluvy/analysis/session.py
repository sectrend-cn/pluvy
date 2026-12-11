"""Own exact snapshot trees and the single mutable semantic resolution phase."""

from dataclasses import dataclass

from pluvy.analysis.context import TreeContext
from pluvy.analysis.contracts import ContextParser
from pluvy.analysis.timings import PREPARE_STAGE, PROJECT_SCOPE, RunTimings, measure
from pluvy.diagnostics import AnalysisError, SyntaxFailure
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
    """Scope parse caches, mutable evidence and timing to one policy execution."""

    def __init__(self, policy: Policy, timings: RunTimings | None = None) -> None:
        self.policy = policy
        self.timings = timings
        self._contexts: dict[tuple[Source, int], TreeContext] = {}
        self._project: ProjectUsage | None = None
        self._rejected: dict[tuple[Source, int], SyntaxFailure] = {}
        self._syntaxes: dict[int, tuple[SemanticSyntax, SemanticSyntax]] = {}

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
            return parser.parse(source, self.policy)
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
        self, sources: tuple[Source, ...], bindings: dict[Language, SemanticBinding]
    ) -> None:
        """Resolve the complete snapshot set before exposing evidence to any rule."""
        try:
            with measure(self.timings, PREPARE_STAGE, PROJECT_SCOPE):
                self._prepare(sources, bindings)
        except AnalysisError:
            raise
        except Exception as error:
            raise AnalysisError(f"Semantic preparation failed: {error}") from error

    def _prepare(
        self, sources: tuple[Source, ...], bindings: dict[Language, SemanticBinding]
    ) -> None:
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
        complete = tuple(index for index in indexes if not index.context.root.has_error)
        self._project = ProjectUsage(complete)
        self._project.prepare()
        for index in indexes:
            index.context.boundary_evidence = BoundaryEvidence(index)
        usage = self._project.evidence()
        for index in indexes:
            index.context.usage_evidence = usage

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
