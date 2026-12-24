"""Grammar-independent calculations over typed syntax capabilities."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass

from tree_sitter import Node

from pluvy.metrics.contracts import Metrics, MetricSyntax
from pluvy.source import Source


@dataclass(frozen=True)
class FileMeasurements:
    """Token-bearing physical lines and function nodes collected in one traversal."""

    rows: tuple[int, ...]
    functions: tuple[Node, ...]

    @classmethod
    def collect(cls, root: Node, source: Source, semantics: MetricSyntax) -> FileMeasurements:
        rows: set[int] = set()
        functions: list[Node] = []
        physical = source.content.splitlines()
        pending: list[tuple[Node, bool]] = [(root, False)]
        while pending:
            node, ignored = pending.pop()
            if node.is_named and semantics.is_function(node):
                functions.append(node)
            ignored = ignored or semantics.ignored_line(node)
            if node.children:
                pending.extend((child, ignored) for child in reversed(node.children))
            elif not ignored:
                end = node.end_point.row + (node.end_point.column > 0)
                rows.update(
                    row for row in range(node.start_point.row, end) if physical[row].strip()
                )
        return cls(tuple(sorted(rows)), tuple(functions))


def _code_lines(root: Node, source: Source, semantics: MetricSyntax) -> tuple[int, ...]:
    """Count token-bearing physical lines, excluding comments and Python docstrings."""
    return FileMeasurements.collect(root, source, semantics).rows


def _control_metrics(body: Node, source: Source, semantics: MetricSyntax) -> tuple[int, int, int]:
    complexity, nesting, statements = 1, 0, 0
    pending = [(body, 0)]
    while pending:
        node, depth = pending.pop()
        if semantics.is_function(node):
            continue
        next_depth = semantics.control_depth(node, depth)
        nesting = max(nesting, next_depth)
        complexity += semantics.decisions(node, source)
        statements += int(semantics.is_statement(node))
        pending.extend((child, next_depth) for child in node.named_children)
    return complexity, nesting, statements


def _measure(node: Node, source: Source, rows: tuple[int, ...], semantics: MetricSyntax) -> Metrics:
    """Include nested bodies in line spans but isolate their control-flow metrics."""
    body = semantics.body(node)
    complexity, nesting, statements = (1, 0, 0)
    if body is not None:
        complexity, nesting, statements = _control_metrics(body, source, semantics)
    lines = bisect_right(rows, node.end_point.row) - bisect_left(rows, node.start_point.row)
    return Metrics(lines, statements, complexity, nesting, semantics.parameters(node, source))
