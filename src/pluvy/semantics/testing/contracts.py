"""Narrow current-tree facts for test declarations and their assertions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from tree_sitter import Node

from pluvy.analysis.contracts import ContextParser
from pluvy.source import Language

if TYPE_CHECKING:
    from pluvy.analysis.context import TreeContext
    from pluvy.policy.models import Policy
    from pluvy.semantics.testing.evidence import TestEvidence


@dataclass(frozen=True)
class TestDeclaration:
    """One test declaration and the original syntax node that anchors it."""

    node: Node
    name: str


@dataclass(frozen=True)
class TestAssertion:
    """One assertion site classified from syntax without runtime evaluation."""

    node: Node
    kind: Literal["assertion", "matcher", "raises", "fatal"]
    always_true: bool = False
    mirrored: bool = False
    snapshot: bool = False


class TestSyntax(Protocol):
    """Language-owned interpretation of test declarations and assertions."""

    def declarations(self, root: Node) -> tuple[TestDeclaration, ...]: ...

    def assertions(self, declaration: Node) -> tuple[TestAssertion, ...]: ...

    def unrecognized_calls(self, declaration: Node) -> tuple[Node, ...]: ...

    def control_statements(self, declaration: Node) -> tuple[Node, ...]: ...


class ExternalTestSyntax(Protocol):
    """External declarations and assertion refinements layered over core syntax."""

    def declarations(
        self, context: TreeContext, core: tuple[TestDeclaration, ...]
    ) -> tuple[TestDeclaration, ...]: ...

    def assertions(
        self, context: TreeContext, declaration: TestDeclaration
    ) -> tuple[TestAssertion, ...]: ...


@dataclass(frozen=True)
class TestBinding:
    """Bind one parser and test syntax capability at composition."""

    parser: ContextParser
    syntax: TestSyntax
    external: ExternalTestSyntax | None = None

    def evidence(self) -> TestEvidence:
        """Combine core and optional external test syntax for one analysis pass."""
        from pluvy.semantics.testing.evidence import TestEvidence

        return TestEvidence(self.syntax, self.external)


class BaselineParsing(Protocol):
    """Resolve the test capability that parses baseline and current snapshots."""

    def binding_for(self, language: Language) -> TestBinding | None: ...

    def validate_external_semantics(self, policy: Policy) -> None: ...
