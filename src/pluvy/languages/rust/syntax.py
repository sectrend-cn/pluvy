"""Rust metrics, dependency and object-design grammar interpretation."""

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.architecture.models import Import
from pluvy.languages.design_syntax import GrammarDesignSyntax
from pluvy.languages.import_syntax import TreeImports
from pluvy.languages.metric_syntax import GrammarMetrics
from pluvy.languages.rust.imports import UseEntry, _expand_use
from pluvy.parsing.treesitter import field, spelling, walk
from pluvy.source import Source

_DECLARATIONS = frozenset({"let_declaration", "const_item", "static_item"})
_SKIPPED_CHILDREN = frozenset({"line_comment", "block_comment"})
_STATEMENT_ONLY = frozenset(
    {
        "if_expression",
        "match_expression",
        "while_expression",
        "for_expression",
        "loop_expression",
        "block",
        "unsafe_block",
        "async_block",
        "const_block",
    }
)
_VALUE_BLOCK_OWNERS = frozenset(
    {
        "arguments",
        "array_expression",
        "assignment_expression",
        "binary_expression",
        "compound_assignment_expr",
        "else_clause",
        "field_initializer",
        "for_expression",
        "if_expression",
        "index_expression",
        "let_declaration",
        "match_arm",
        "parenthesized_expression",
        "reference_expression",
        "return_expression",
        "struct_expression",
        "tuple_expression",
        "type_cast_expression",
        "unary_expression",
        "unsafe_block",
        "async_block",
        "const_block",
        "while_expression",
    }
)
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


def _semicolon(node: Node) -> bool:
    return any(child.type == ";" for child in node.children)


def _children(node: Node) -> tuple[Node, ...]:
    return tuple(child for child in node.named_children if child.type not in _SKIPPED_CHILDREN)


def _is_tail(node: Node, block: Node) -> bool:
    children = _children(block)
    return bool(children) and children[-1].id == node.id


def _value_block(block: Node) -> bool:
    parent = block.parent
    return parent is not None and parent.type in _VALUE_BLOCK_OWNERS


def _block_value(block: Node) -> bool:
    """Report a block whose statements beyond the tail are at most one."""
    children = _children(block)
    return len(children[:-1]) <= 1 if children else False


def _value_statement(node: Node) -> bool:
    """Report an expression without a semicolon that is a real value, not control flow."""
    children = [child for child in node.named_children if child.type not in _SKIPPED_CHILDREN]
    if len(children) != 1:
        return False
    inner = children[0]
    if inner.type == "block":
        return _block_value(inner)
    return inner.type not in _STATEMENT_ONLY


def _receiver(node: Node) -> bool:
    pattern = field(node, "pattern")
    return node.type == "self_parameter" or (
        node.type == "parameter" and pattern is not None and pattern.type == "self"
    )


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
        if parameters.type == "closure_parameters":
            return len(_children(parameters))
        return sum(
            1
            for child in parameters.named_children
            if child.type in {"parameter", "self_parameter"} and not _receiver(child)
        )

    def control_depth(self, node: Node, depth: int) -> int:
        return depth + int(node.type in _CONTROL)

    def decisions(self, node: Node, source: Source) -> int:
        return super().decisions(node, source) + int(node.type in _DECISIONS)

    def is_statement(self, node: Node) -> bool:
        """Count statements, keeping only a value block's tail expression out of the total."""
        parent = node.parent
        if node.type in _DECLARATIONS:
            return True
        if parent is None or parent.type != "block" or node.type in _ITEMS:
            return False
        if node.type == "expression_statement":
            return _semicolon(node) or not _value_statement(node)
        return not (_value_block(parent) and _is_tail(node, parent))


class RustImports(TreeImports):
    """Expand use declarations and extern crate declarations into dependency paths."""

    def extract(self, context: TreeContext) -> tuple[Import, ...]:
        return tuple(
            dependency
            for node in walk(context.root)
            for dependency in self._declaration(node, context)
        )

    def _declaration(self, node: Node, context: TreeContext) -> tuple[Import, ...]:
        if node.type == "use_declaration":
            return self._use(node)
        if node.type == "extern_crate_declaration":
            return self._extern(node, context)
        return ()

    def _use(self, node: Node) -> tuple[Import, ...]:
        argument = field(node, "argument")
        if argument is None:
            return ()
        return tuple(self._import(self._target(entry), node) for entry in _expand_use(argument))

    def _extern(self, node: Node, context: TreeContext) -> tuple[Import, ...]:
        name = field(node, "name")
        if name is None:
            return ()
        return (self._import(spelling(name, context.source), node),)

    def _target(self, entry: UseEntry) -> str:
        return f"{entry.module}::*" if entry.wildcard else entry.module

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
