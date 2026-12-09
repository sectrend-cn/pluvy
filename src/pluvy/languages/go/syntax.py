"""Go grouped-parameter, import and public-entry grammar interpretation."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.languages.import_syntax import TreeImports
from pluvy.languages.metric_syntax import GrammarMetrics
from pluvy.parsing.treesitter import spelling
from pluvy.source import Source


class GoMetrics(GrammarMetrics):
    """Count all names in grouped Go parameter declarations."""

    def parameter_count(self, node: Node, source: Source) -> int:
        return max(1, len(node.children_by_field_name("name")))


@dataclass(frozen=True)
class GoDesignVisibility:
    """Report only exported package-level functions as public Go entry points."""

    def public_function(self, name: Node, source: Source) -> bool:
        return spelling(name, source)[:1].isupper()


class GoImports(TreeImports):
    """Only Go import specifications declare package dependencies."""

    def _module_node(self, node: Node, source: Source) -> Node | None:
        return node.child_by_field_name("path") if node.type == "import_spec" else None
