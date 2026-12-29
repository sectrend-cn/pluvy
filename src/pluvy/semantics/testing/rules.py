"""Shared test-integrity policy for every registered test syntax adapter."""

from dataclasses import dataclass
from typing import Literal

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.analysis.requirements import RuleRequirements
from pluvy.diagnostics import Finding
from pluvy.policy.paths import matches
from pluvy.semantics.testing.contracts import (
    ExternalTestSyntax,
    TestAssertion,
    TestDeclaration,
    TestSyntax,
)
from pluvy.semantics.testing.evidence import TestEvidence
from pluvy.semantics.testing.options import TAUTOLOGY, TEST_INTEGRITY, VACUOUS


@dataclass(frozen=True)
class TestIntegrityRule:
    """Report tautological and vacuous test assertions from current syntax."""

    syntax: TestSyntax
    external: ExternalTestSyntax | None = None
    name: str = "builtin.testing"
    api_version: int = 2
    requirements: RuleRequirements = RuleRequirements()
    rule_ids: tuple[str, ...] = TEST_INTEGRITY.rule_ids

    def check(self, context: TreeContext) -> tuple[Finding, ...]:
        if not matches(context.source.path, context.policy.checkers.test_integrity.paths):
            return ()
        evidence = TestEvidence(self.syntax, self.external)
        core = self.syntax.declarations(context.root)
        declarations = evidence.declarations(context, core)
        collected = tuple(
            (declaration, evidence.assertions(context, declaration)) for declaration in declarations
        )
        owners = self._owners(collected)
        findings: list[Finding] = []
        for declaration, assertions in collected:
            findings.extend(
                self._assertion_finding(context, declaration.name, assertion)
                for assertion in assertions
                if owners.get(assertion.node.id) == declaration.node.id
            )
            body = self._body_finding(context, evidence, declaration, assertions)
            if body is not None:
                findings.append(body)
        return tuple(findings)

    def _owners(
        self,
        collected: tuple[tuple[TestDeclaration, tuple[TestAssertion, ...]], ...],
    ) -> dict[int, int]:
        """Map each defective assertion site to the innermost declaration collecting it."""
        owners: dict[int, tuple[int, int]] = {}
        for declaration, assertions in collected:
            node = declaration.node
            span = node.end_byte - node.start_byte
            for assertion in assertions:
                if not (assertion.mirrored or assertion.always_true):
                    continue
                site = assertion.node.id
                current = owners.get(site)
                if current is None or span < current[0]:
                    owners[site] = (span, node.id)
        return {site: owner for site, (_, owner) in owners.items()}

    def _assertion_finding(
        self, context: TreeContext, test: str, assertion: TestAssertion
    ) -> Finding:
        if assertion.mirrored:
            return self._finding(
                context,
                assertion.node,
                TAUTOLOGY,
                "error",
                f"Assertion in {test} cannot fail because it restates the same expression "
                "or a literal true. Assert an independently produced value or outcome "
                "instead.",
            )
        return self._finding(
            context,
            assertion.node,
            VACUOUS,
            "error",
            f"Assertion in {test} uses a matcher that passes without checking behavior. "
            "Assert the produced value, raised error or observable outcome instead.",
        )

    def _body_finding(
        self,
        context: TreeContext,
        evidence: TestEvidence,
        declaration: TestDeclaration,
        assertions: tuple[TestAssertion, ...],
    ) -> Finding | None:
        test = declaration.name
        if not assertions:
            if evidence.unrecognized_calls(declaration) or evidence.control_statements(declaration):
                return None
            return self._finding(
                context,
                declaration.node,
                VACUOUS,
                "error",
                f"Test {test} declares no assertion and cannot fail. Add an assertion on "
                "observable behavior, or remove the test.",
            )
        snapshots = tuple(assertion for assertion in assertions if assertion.snapshot)
        if len(snapshots) != len(assertions):
            return None
        return self._finding(
            context,
            snapshots[0].node,
            VACUOUS,
            "warning",
            f"Test {test} only asserts a snapshot, which can be accepted mechanically "
            "without verifying behavior. Add a behavioral assertion alongside the snapshot.",
        )

    def _finding(
        self,
        context: TreeContext,
        node: Node,
        rule: str,
        severity: Literal["error", "warning"],
        message: str,
    ) -> Finding:
        return Finding(
            path=context.source.path,
            line=node.start_point.row + 1,
            column=node.start_point.column + 1,
            rule=rule,
            message=message,
            severity=severity,
        )
