"""Compose core and external test syntax into one evidence contract."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from tree_sitter import Node

if TYPE_CHECKING:
    from pluvy.analysis.context import TreeContext
    from pluvy.semantics.testing.contracts import (
        ExternalTestSyntax,
        TestAssertion,
        TestDeclaration,
        TestSyntax,
    )


@dataclass(frozen=True)
class TestEvidence:
    """Merge core test syntax with optional external declarations and assertions."""

    core: TestSyntax
    external: ExternalTestSyntax | None = None

    def declarations(
        self, context: TreeContext, core_declarations: tuple[TestDeclaration, ...]
    ) -> tuple[TestDeclaration, ...]:
        """Deduplicate declarations by node identity and order them by document position."""
        authored = (
            core_declarations
            if self.external is None
            else self.external.declarations(context, core_declarations)
        )
        unique: dict[int, TestDeclaration] = {}
        for declaration in authored:
            unique.setdefault(declaration.node.id, declaration)
        return tuple(sorted(unique.values(), key=lambda declaration: declaration.node.start_byte))

    def assertions(
        self, context: TreeContext, declaration: TestDeclaration
    ) -> tuple[TestAssertion, ...]:
        """Merge assertion evidence by document position, overriding shared core nodes."""
        core = self.core.assertions(declaration.node)
        if self.external is None:
            return tuple(sorted(core, key=lambda assertion: assertion.node.start_byte))
        external = self.external.assertions(context, declaration)
        overrides = {assertion.node.id: assertion for assertion in external}
        core_nodes = {assertion.node.id for assertion in core}
        merged = [overrides.get(assertion.node.id, assertion) for assertion in core]
        merged.extend(assertion for assertion in external if assertion.node.id not in core_nodes)
        return tuple(sorted(merged, key=lambda assertion: assertion.node.start_byte))

    def unrecognized_calls(self, declaration: TestDeclaration) -> tuple[Node, ...]:
        """Delegate unrecognized call evidence to the core test syntax."""
        return self.core.unrecognized_calls(declaration.node)

    def control_statements(self, declaration: TestDeclaration) -> tuple[Node, ...]:
        """Delegate control statement evidence to the core test syntax."""
        return self.core.control_statements(declaration.node)
