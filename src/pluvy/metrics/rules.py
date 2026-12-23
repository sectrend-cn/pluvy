"""Shared threshold policy for grammar-provided function syntax."""

from dataclasses import dataclass

from pluvy.analysis.context import TreeContext
from pluvy.analysis.requirements import RuleRequirements
from pluvy.diagnostics import Finding
from pluvy.metrics.contracts import MetricSyntax
from pluvy.metrics.measure import FileMeasurements, _measure
from pluvy.metrics.options import FUNCTION_SIZE


@dataclass(frozen=True)
class MetricRule:
    """Own threshold enforcement with injected language measurement semantics."""

    semantics: MetricSyntax
    name: str = "builtin.metrics"
    api_version: int = 2
    requirements: RuleRequirements = RuleRequirements()
    rule_ids: tuple[str, ...] = FUNCTION_SIZE.rule_ids

    def check(self, context: TreeContext) -> tuple[Finding, ...]:
        root, source = context.root, context.source
        options = context.policy.checkers.function_size
        findings: list[Finding] = []
        measurements = FileMeasurements.collect(root, source, self.semantics)
        for node in measurements.functions:
            if self.semantics.body(node) is None:
                continue
            metrics = _measure(node, source, measurements.rows, self.semantics)
            dimensions = (
                ("lines", metrics.lines, options.lines),
                ("statements", metrics.statements, options.statements),
                ("complexity", metrics.complexity, options.complexity),
                ("nesting", metrics.nesting, options.nesting),
                ("parameters", metrics.parameters, options.parameters),
            )
            for name, actual, maximum in dimensions:
                if actual > maximum:
                    findings.append(
                        Finding(
                            path=source.path,
                            line=node.start_point.row + 1,
                            column=node.start_point.column + 1,
                            rule=f"size.{name}",
                            message=f"Function {name} is {actual}; maximum is {maximum}",
                        )
                    )
        return tuple(findings)
