"""Tree-sitter grammar selection, shared node syntax access and the traversal export."""

from dataclasses import dataclass

from tree_sitter import Language as Grammar
from tree_sitter import Node, Parser, Tree

from pluvy.analysis.context import TreeContext
from pluvy.analysis.context import walk as walk
from pluvy.analysis.contracts import ContextParser
from pluvy.diagnostics import ParseWarning
from pluvy.policy.models import Policy
from pluvy.source import Source


@dataclass(frozen=True)
class TreeParser(ContextParser):
    """Own a grammar and allocate a dedicated parser for each source snapshot."""

    grammar: Grammar

    def content(self, source: Source) -> bytes:
        return source.content

    def tree(self, source: Source) -> Tree:
        return Parser(self.grammar).parse(self.content(source))

    def parse(self, source: Source, policy: Policy) -> TreeContext:
        context = TreeContext(source, self.tree(source), policy)
        if context.root.has_error:
            for warning in self._rejections(context):
                warning.emit()
        return context

    def _rejections(self, context: TreeContext) -> tuple[ParseWarning, ...]:
        source = context.source
        warnings = tuple(
            ParseWarning(
                path=source.path,
                line=node.start_point.row + 1,
                column=node.start_point.column + 1,
                message=f"Parser rejected {node.type}; continuing checks on the recovered tree",
            )
            for node in context.nodes
            if node.is_error or node.is_missing
        )
        return warnings or (
            ParseWarning(
                path=source.path,
                line=1,
                column=1,
                message="Parser recovered from invalid syntax; continuing checks",
            ),
        )


def node_text(node: Node) -> str:
    """Read exactly the UTF-8 bytes carried by a syntax node."""
    return (node.text or b"").decode("utf-8")


def spelling(node: Node, source: Source) -> str:
    """Read exactly the UTF-8 bytes represented by a syntax node."""
    return source.content[node.start_byte : node.end_byte].decode("utf-8")


def field(node: Node, name: str) -> Node | None:
    """Expose the grammar's named-field lookup with its concrete optional result."""
    return node.child_by_field_name(name)
