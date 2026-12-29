"""Parse baseline and current test snapshots with session-owned semantics."""

from dataclasses import dataclass

from pluvy.analysis.context import TreeContext
from pluvy.analysis.contracts import ContextParser
from pluvy.analysis.session import AnalysisSession
from pluvy.diagnostics import AnalysisError, SyntaxFailure
from pluvy.policy.models import Policy
from pluvy.source import Source


@dataclass(frozen=True)
class TestSnapshotContexts:
    """Parse test snapshots while preserving session caches and external semantics."""

    session: AnalysisSession
    current_session: AnalysisSession | None = None

    def baseline(self, source: Source, parser: ContextParser, policy: Policy) -> TreeContext:
        """Parse a baseline snapshot without emitting parser warnings."""
        try:
            context = parser.parse(source, policy)
        except SyntaxFailure:
            raise
        except AnalysisError:
            raise
        except Exception as error:
            raise AnalysisError(f"Parser failed for {source.path}: {error}") from error
        context.external_semantics = self.session.external_semantics
        context.external_semantic_usage = self.session.external_semantic_usage
        return context

    def current(self, source: Source, parser: ContextParser, policy: Policy) -> TreeContext:
        """Reuse the injected session cache or parse like a baseline snapshot."""
        if self.current_session is not None:
            return self.current_session.context(source, parser)
        return self.baseline(source, parser, policy)
