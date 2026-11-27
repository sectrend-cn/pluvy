"""Rust metrics, dependency and object-design grammar interpretation."""

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.architecture.models import Import
from pluvy.languages.design_syntax import GrammarDesignSyntax
from pluvy.languages.import_syntax import TreeImports
from pluvy.languages.metric_syntax import GrammarMetrics
from pluvy.parsing.treesitter import field, spelling, walk
from pluvy.source import Source

_STATEMENTS = frozenset({"expression_statement", "let_declaration", "const_item", "static_item"})
_ITEMS = frozenset(
    {
        "function_item",
        "function_signature_item",
        "struct_item",
        "enum_item",
        "trait_item",
        "impl_item",
        "mod_item",
        "union_item",
        "foreign_mod_item",
        "type_item",
        "use_declaration",
        "macro_definition",
        "extern_crate_declaration",
        "attribute_item",
        "inner_attribute_item",
        "line_comment",
        "block_comment",
    }
)
_CONTROL = frozenset(
    {"if_expression", "for_expression", "while_expression", "loop_expression", "match_expression"}
)
_DECISIONS = frozenset(
    {
        "if_expression",
        "for_expression",
        "while_expression",
        "loop_expression",
        "match_arm",
        "try_expression",
    }
)
_NESTED = _CONTROL | {"else_clause", "match_arm", "match_block", "let_condition", "unsafe_block"}


def _statement_position(node: Node) -> bool:
    """Report whether a block or control construct occupies statement position."""
    parent = node.parent
    if parent is None:
        return False
    if parent.type in {"function_item", "closure_expression", "expression_statement"}:
        return True
    if parent.type == "block":
        return _statement_position(parent)
    return parent.type in _NESTED and _statement_position(parent)


class RustMetrics(GrammarMetrics):
    """Count statements in statement position and isolate nested closure decisions."""

    def is_function(self, node: Node) -> bool:
        return node.type in {"function_item", "closure_expression"}

    def ignored_line(self, node: Node) -> bool:
        return node.type in {"line_comment", "block_comment"}

    def parameters(self, node: Node, source: Source) -> int:
        parameters = field(node, "parameters")
        if parameters is None:
            return 0
        return sum(child.type != "self_parameter" for child in parameters.named_children)

    def control_depth(self, node: Node, depth: int) -> int:
        return depth + int(node.type in _CONTROL)

    def decisions(self, node: Node, source: Source) -> int:
        return super().decisions(node, source) + int(node.type in _DECISIONS)

    def is_statement(self, node: Node) -> bool:
        parent = node.parent
        if node.type in _STATEMENTS:
            return True
        return (
            parent is not None
            and parent.type == "block"
            and node.type not in _ITEMS
            and _statement_position(parent)
        )


class RustImports(TreeImports):
    """Expand use declarations and extern crate declarations into dependency paths."""

    def extract(self, context: TreeContext) -> tuple[Import, ...]:
        result: list[Import] = []
        for node in walk(context.root):
            if node.type == "use_declaration":
                argument = field(node, "argument")
                if argument is not None:
                    result.extend(self._expand(argument, "", node, context))
            elif node.type == "extern_crate_declaration":
                name = field(node, "name")
                if name is not None:
                    result.append(self._import(spelling(name, context.source), node))
        return tuple(result)

    def _expand(
        self, node: Node, prefix: str, declaration: Node, context: TreeContext
    ) -> tuple[Import, ...]:
        if node.type == "use_wildcard":
            return self._wildcard(node, prefix, declaration, context)
        if node.type == "scoped_use_list":
            return self._use_list(node, prefix, declaration, context)
        if node.type == "use_as_clause":
            aliased = field(node, "path")
            return self._expand(aliased, prefix, declaration, context) if aliased else ()
        if node.type == "self":
            return (self._import(prefix, declaration),)
        joined = self._join(prefix, spelling(node, context.source))
        return (self._import(joined, declaration),)

    def _wildcard(
        self, node: Node, prefix: str, declaration: Node, context: TreeContext
    ) -> tuple[Import, ...]:
        if not node.named_children:
            return ()
        path = field(node, "path") or node.named_children[0]
        target = f"{self._join(prefix, spelling(path, context.source))}::*"
        return (self._import(target, declaration),)

    def _use_list(
        self, node: Node, prefix: str, declaration: Node, context: TreeContext
    ) -> tuple[Import, ...]:
        path, entries = field(node, "path"), field(node, "list")
        if path is None or entries is None:
            return ()
        base = self._join(prefix, spelling(path, context.source))
        return tuple(
            dependency
            for child in entries.named_children
            for dependency in self._expand(child, base, declaration, context)
        )

    def _join(self, prefix: str, path: str) -> str:
        return f"{prefix}::{path}" if prefix else path

    def _import(self, module: str, declaration: Node) -> Import:
        return Import(module, declaration.start_point.row + 1, declaration.start_point.column + 1)


class RustDesignSyntax(GrammarDesignSyntax):
    """Interpret Rust match subjects and identity comparisons with enum variants."""

    def dispatch(self, node: Node, source: Source) -> bool:
        if node.type == "match_expression":
            subject = field(node, "value")
            return subject is not None and self._selector(subject, source)
        return super().dispatch(node, source)

    def _selector(self, node: Node, source: Source) -> bool:
        text = spelling(node, source)
        return text.rsplit("::", 1)[-1].rsplit(".", 1)[-1] in {"language", "rule_id"}

    def _identity(self, node: Node, source: Source) -> bool:
        if node.type in {"string_literal", "raw_string_literal"}:
            return True
        if node.type in {"scoped_identifier", "field_expression"}:
            member = spelling(node, source).rsplit("::", 1)[-1].rsplit(".", 1)[-1]
            return member.isupper()
        return False

    def module_functions(self, root: Node) -> tuple[Node, ...]:
        return tuple(child for child in root.named_children if child.type == "function_item")

    def function_name(self, node: Node) -> Node | None:
        return field(node, "name")
