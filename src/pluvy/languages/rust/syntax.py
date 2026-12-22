"""Rust metrics, dependency and object-design grammar interpretation."""

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.architecture.models import Import
from pluvy.architecture.options import DispatchSelector
from pluvy.languages.design_syntax import GrammarDesignSyntax
from pluvy.languages.import_syntax import TreeImports
from pluvy.languages.metric_syntax import GrammarMetrics
from pluvy.languages.rust.imports import COMMENTS, UseEntry, _expand_use
from pluvy.parsing.treesitter import field, spelling, walk
from pluvy.source import Source

_DECLARATIONS = frozenset({"let_declaration", "const_item", "static_item"})
_SKIPPED_CHILDREN = COMMENTS
_VALUE_SLOTS = frozenset(
    {
        "arguments",
        "array_expression",
        "assignment_expression",
        "await_expression",
        "binary_expression",
        "compound_assignment_expr",
        "field_initializer",
        "index_expression",
        "let_declaration",
        "match_expression",
        "parenthesized_expression",
        "reference_expression",
        "return_expression",
        "struct_expression",
        "try_expression",
        "tuple_expression",
        "type_cast_expression",
        "unary_expression",
    }
)
_VALUE_WRAPPERS = frozenset({"unsafe_block", "async_block", "const_block"})
_LOOPS = frozenset({"while_expression", "for_expression", "loop_expression"})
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


def _semicolon(node: Node) -> bool:
    return any(child.type == ";" for child in node.children)


def _children(node: Node) -> tuple[Node, ...]:
    return tuple(child for child in node.named_children if child.type not in _SKIPPED_CHILDREN)


def _is_tail(node: Node, block: Node) -> bool:
    children = _children(block)
    return bool(children) and children[-1].id == node.id


def _value_block(block: Node) -> bool:
    """Report a block whose tail expression inherits a value position."""
    parent = block.parent
    if parent is None:
        return False
    if parent.type in _VALUE_SLOTS or _valued_body(block):
        return True
    if _unit_body(block):
        return False
    if parent.type == "block":
        return _value_block(parent)
    if parent.type == "expression_statement":
        return _value_position(parent)
    if parent.type in _VALUE_WRAPPERS:
        return _value_position(parent)
    owner = _branch_owner(parent)
    return owner is not None and _value_position(owner)


def _valued_body(block: Node) -> bool:
    """Report a block whose tail expression may carry the owner's value.

    A closure body is always a value block. A function body is one only when it declares a
    non-unit result: a function that returns ``()`` has no value to inherit, so its tail
    expression counts like a statement.
    """
    if _closure_body(block):
        return True
    item = _function_item(block)
    if item is None:
        return False
    declared = field(item, "return_type")
    return declared is not None and not _unit_result(declared)


def _function_item(block: Node) -> Node | None:
    """Return the function item whose body this block is written as."""
    parent = block.parent
    if parent is None or parent.type != "function_item":
        return None
    body = field(parent, "body")
    return parent if body is not None and body.id == block.id else None


def _closure_body(block: Node) -> bool:
    """Report a block written as the body of a closure."""
    parent = block.parent
    if parent is None or parent.type != "closure_expression":
        return False
    body = field(parent, "body")
    return body is not None and body.id == block.id


def _unit_body(block: Node) -> bool:
    """Report a function body whose owner declares the unit result."""
    item = _function_item(block)
    if item is None:
        return False
    declared = field(item, "return_type")
    return declared is None or _unit_result(declared)


def _unit_result(declared: Node) -> bool:
    """Report a declared result that only spells the unit type."""
    current = declared
    while current.type in {"tuple_type", "parenthesized_type"}:
        if any(child.type == "," for child in current.children):
            return False
        children = _children(current)
        if len(children) != 1:
            return False
        current = children[0]
    return current.type == "unit_type"


def _two_armed(node: Node) -> bool:
    """Report an if expression whose else arm can make it produce a value."""
    return node.type == "if_expression" and field(node, "alternative") is not None


def _control_statement(node: Node) -> bool:
    """Report a statement whose own expression is a control construct."""
    if node.type in _CONTROL:
        return True
    return node.type == "expression_statement" and any(
        child.type in _CONTROL for child in node.named_children
    )


def _branch_owner(node: Node) -> Node | None:
    """Return the construct whose position a branch body inherits."""
    if node.type == "if_expression":
        return node if _two_armed(node) else None
    if node.type == "else_clause":
        owner = node.parent
        return owner if owner is not None and _two_armed(owner) else None
    if node.type in _LOOPS:
        return None
    current = node.parent if node.type == "match_arm" else None
    while current is not None and current.type == "match_block":
        current = current.parent
    return current


def _value_position(node: Node) -> bool:
    """Report whether the node's own value is consumed by an enclosing expression."""
    parent = node.parent
    if parent is None:
        return False
    if parent.type in _VALUE_SLOTS or _declaration_value(parent, node):
        return True
    if parent.type == "block":
        return _block_value_position(node, parent)
    if parent.type == "expression_statement":
        return _statement_value_position(parent)
    if parent.type == "else_clause":
        outer = parent.parent
        return outer is not None and _value_position(outer)
    if parent.type in {"closure_expression", "match_arm"}:
        return _branch_value_position(parent)
    return False


def _block_value_position(node: Node, block: Node) -> bool:
    """Report a node whose own value is the tail of a value or unit-result block."""
    return (_value_block(block) or _unit_body(block)) and _is_tail(node, block)


def _declaration_value(parent: Node, node: Node) -> bool:
    """Report a const or static initializer, whose own expression holds a value."""
    return parent.type in _DECLARATIONS and field(parent, "value") == node


def _branch_value_position(node: Node) -> bool:
    """Report whether a closure body or match arm value inherits a value position."""
    owner = _branch_owner(node) if node.type == "match_arm" else node
    return owner is not None and _value_position(owner)


def _statement_value_position(statement: Node) -> bool:
    """Report a statement whose expression is the value tail of its own block."""
    outer = statement.parent
    if outer is None or outer.type != "block":
        return False
    return (_value_block(outer) or _unit_body(outer)) and _is_tail(statement, outer)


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
        return node.type in COMMENTS

    def parameters(self, node: Node, source: Source) -> int:
        parameters = field(node, "parameters")
        if parameters is None:
            return 0
        if parameters.type == "closure_parameters":
            return sum(
                1
                for child in parameters.children
                if child.type not in {"|", ",", *_SKIPPED_CHILDREN}
            )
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
        if node.type == "expression_statement" and _semicolon(node):
            return True
        if _closure_body(parent) and _control_statement(node):
            return True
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

    def _dispatch_syntax(
        self, node: Node, source: Source, selectors: tuple[DispatchSelector, ...]
    ) -> bool:
        if node.type == "match_expression":
            subject = field(node, "value")
            return subject is not None and self._selector(subject, source, selectors)
        return super()._dispatch_syntax(node, source, selectors)

    def _subject_dispatch(self, node: Node) -> bool:
        return node.type == "match_expression" or super()._subject_dispatch(node)

    def _selector(
        self, node: Node, source: Source, selectors: tuple[DispatchSelector, ...]
    ) -> bool:
        node = self._unwrapped_operand(node)
        text = spelling(node, source)
        return text.rsplit("::", 1)[-1].rsplit(".", 1)[-1] in selectors

    def _identity(self, node: Node, source: Source) -> bool:
        node = self._unwrapped_operand(node)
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
