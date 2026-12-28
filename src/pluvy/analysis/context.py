"""Tree-backed analysis context, its canonical preorder traversal and session-owned evidence."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING

from tree_sitter import Node, Tree

from pluvy.diagnostics import AnalysisError
from pluvy.policy.models import Policy
from pluvy.source import Source

if TYPE_CHECKING:
    from pluvy.external_semantics.selection import (
        DeclarationKey,
        ExternalSemantics,
        ExternalSemanticUsage,
    )
    from pluvy.semantics.boundaries import BoundaryEvidence
    from pluvy.semantics.index import SemanticIndex
    from pluvy.semantics.model import UsageEvidence
    from pluvy.suppressions import SuppressionEvidence


def walk(root: Node) -> Iterator[Node]:
    """Visit every named syntax node without grammar-specific classification."""
    pending = [root]
    while pending:
        node = pending.pop()
        yield node
        children = node.named_children
        pending.extend(reversed(children))


@dataclass
class TreeContext:
    """Retain an exact source tree and evidence prepared before rule execution."""

    source: Source
    tree: Tree
    policy: Policy
    semantic_index: SemanticIndex | None = None
    boundary_evidence: BoundaryEvidence | None = None
    usage_evidence: UsageEvidence | None = None
    suppression_evidence: SuppressionEvidence | None = None
    external_semantics: ExternalSemantics | None = None
    external_semantic_usage: ExternalSemanticUsage | None = None

    @property
    def root(self) -> Node:
        return self.tree.root_node

    @cached_property
    def nodes(self) -> tuple[Node, ...]:
        """Return named syntax nodes in document preorder as ``tuple(walk(root))`` does.

        The tuple is materialized on first access and cached on this snapshot context,
        released together with the context and its analysis session.
        """
        return tuple(walk(self.root))

    def require_index(self) -> SemanticIndex:
        """Reject rule composition without the required semantic capability."""
        if self.semantic_index is None:
            raise AnalysisError("Semantic evidence was not prepared for this rule")
        return self.semantic_index

    def require_boundary(self) -> BoundaryEvidence:
        """Expose boundary evidence after its session-owned resolution phase."""
        if self.boundary_evidence is None:
            raise AnalysisError("Boundary evidence was not prepared for this rule")
        return self.boundary_evidence

    def require_usage(self) -> UsageEvidence:
        """Expose prepared project-wide usage evidence to registered usage rules."""
        if self.usage_evidence is None:
            raise AnalysisError("Usage evidence was not prepared for this rule")
        return self.usage_evidence

    def require_external_semantics(self) -> ExternalSemantics:
        """Expose compiled external semantics or fail when session wiring omitted it."""
        if self.external_semantics is None:
            raise AnalysisError("External semantics were not prepared for this rule")
        return self.external_semantics

    def record_external_semantic_match(self, key: DeclarationKey) -> None:
        """Record one matched project external declaration in the owning session."""
        if self.external_semantic_usage is None:
            raise AnalysisError("External semantic usage was not prepared for this rule")
        self.external_semantic_usage.record(key)
