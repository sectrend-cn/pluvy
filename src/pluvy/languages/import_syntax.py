"""Tree-sitter interpretation of dependency evidence for built-in grammars."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.architecture.models import Import
from pluvy.parsing.treesitter import field, spelling
from pluvy.source import Source


@dataclass(frozen=True)
class TreeImports:
    """Interpret literal Go and JS-family imports without evaluating escapes."""

    def extract(self, context: TreeContext) -> tuple[Import, ...]:
        result: list[Import] = []
        for node in context.nodes:
            target = self._module_node(node, context.source)
            if target is not None:
                module = self._literal(target, context.source)
                if module is not None:
                    result.append(
                        Import(module, node.start_point.row + 1, node.start_point.column + 1)
                    )
        return tuple(result)

    def _literal(self, node: Node, source: Source) -> str | None:
        if node.type not in {"string", "interpreted_string_literal", "raw_string_literal"}:
            return None
        raw = spelling(node, source)
        return None if "\\" in raw else raw[1:-1]

    @staticmethod
    def require_argument(arguments: Node) -> Node | None:
        """Select the single string literal of a require call through transparent parentheses."""
        parameters = TreeImports._arguments(arguments)
        if len(parameters) != 1:
            return None
        literal = TreeImports._unparenthesized(parameters[0])
        return literal if literal is not None and literal.type == "string" else None

    @staticmethod
    def import_argument(arguments: Node) -> Node | None:
        """Select the literal specifier of an import call with an optional options expression."""
        parameters = TreeImports._arguments(arguments)
        if len(parameters) not in {1, 2}:
            return None
        literal = TreeImports._unparenthesized(parameters[0])
        if literal is None or literal.type != "string":
            return None
        if len(parameters) == 1:
            return literal
        options = TreeImports._unparenthesized(parameters[1])
        if options is None or options.type in {
            "string",
            "template_string",
            "number",
            "true",
            "false",
            "null",
            "undefined",
            "unary_expression",
            "sequence_expression",
            "ERROR",
            "spread_element",
        }:
            return None
        return literal

    @staticmethod
    def _unparenthesized(node: Node) -> Node | None:
        """Peel parentheses around a single non-comment expression, otherwise reject."""
        current: Node | None = node
        while current is not None and current.type == "parenthesized_expression":
            children = tuple(child for child in current.named_children if child.type != "comment")
            current = children[0] if len(children) == 1 else None
        return current

    @staticmethod
    def _arguments(arguments: Node) -> tuple[Node, ...]:
        return tuple(child for child in arguments.named_children if child.type != "comment")

    def _module_node(self, node: Node, source: Source) -> Node | None:
        if node.type in {"import_statement", "export_statement", "import_require_clause"}:
            return field(node, "source")
        if node.type == "import_spec":
            return field(node, "path")
        if node.type == "call_expression":
            callee, arguments = field(node, "function"), field(node, "arguments")
            if callee is not None and arguments is not None:
                name = spelling(callee, source)
                if name == "require":
                    return self.require_argument(arguments)
                if name == "import":
                    return self.import_argument(arguments)
        return None
