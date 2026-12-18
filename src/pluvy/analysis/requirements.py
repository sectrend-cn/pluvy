"""Concrete capability requirements owned by rule execution."""

from dataclasses import dataclass


@dataclass(frozen=True)
class RuleRequirements:
    """Declare semantic and usage evidence consumers; usage implies a semantic index."""

    semantic_evidence: bool = False
    usage_evidence: bool = False

    @property
    def requires_semantics(self) -> bool:
        """Report whether a consumer needs semantic indexes and project linking."""
        return self.semantic_evidence or self.usage_evidence
