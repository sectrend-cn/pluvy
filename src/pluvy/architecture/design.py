"""Mechanical evidence for class-based extension ownership and polymorphic dispatch."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.analysis.requirements import RuleRequirements
from pluvy.architecture.design_contracts import DesignSyntax, PublicFunctionSyntax
from pluvy.architecture.options import DISPATCH, OBJECT_MODEL, DispatchSelector
from pluvy.diagnostics import Finding
from pluvy.parsing.treesitter import spelling, walk
from pluvy.policy.paths import matches
from pluvy.source import Source


@dataclass(frozen=True)
class UnderscoreVisibility:
    """Treat a module function as public unless its name starts with an underscore."""

    def public_function(self, name: Node, source: Source) -> bool:
        return not spelling(name, source).startswith("_")


@dataclass(frozen=True)
class ObjectDesignRule:
    """Reject identity switches and public procedural entry points in configured modules."""

    syntax: DesignSyntax
    name: str = "builtin.object_design"
    api_version: int = 2
    requirements: RuleRequirements = RuleRequirements()
    rule_ids: tuple[str, ...] = (DISPATCH.name, OBJECT_MODEL.name)
    visibility: PublicFunctionSyntax = UnderscoreVisibility()

    def check(self, context: TreeContext) -> tuple[Finding, ...]:
        findings: list[Finding] = []
        checkers = context.policy.checkers
        dispatch = checkers.architecture_dispatch
        findings.extend(self._dispatch(context, dispatch.selectors))
        object_model = checkers.architecture_object_model
        if matches(context.source.path, object_model.paths) and not matches(
            context.source.path, object_model.exclude
        ):
            findings.extend(self._procedural(context))
        return tuple(findings)

    def _dispatch(
        self, context: TreeContext, selectors: tuple[DispatchSelector, ...]
    ) -> tuple[Finding, ...]:
        findings: list[Finding] = []
        for node in walk(context.root):
            if self.syntax.dispatch(node, context.source, selectors):
                findings.append(
                    self._finding(
                        context.source,
                        node,
                        DISPATCH.name,
                        "Use a registered interface implementation instead of identity dispatch",
                    )
                )
        return tuple(findings)

    def _procedural(self, context: TreeContext) -> tuple[Finding, ...]:
        findings: list[Finding] = []
        for function in self.syntax.module_functions(context.root):
            name = self.syntax.function_name(function)
            if name is not None and self.visibility.public_function(name, context.source):
                findings.append(
                    self._finding(
                        context.source,
                        function,
                        OBJECT_MODEL.name,
                        "Own extension behavior in a class implementing a narrow interface",
                    )
                )
        return tuple(findings)

    def _finding(self, source: Source, node: Node, rule: str, message: str) -> Finding:
        return Finding(
            path=source.path,
            line=node.start_point.row + 1,
            column=node.start_point.column + 1,
            rule=rule,
            message=message,
        )
