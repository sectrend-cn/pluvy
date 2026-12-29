"""Rust value results, returns, transparent value flow and conversion evidence."""

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.languages.rust.binding_syntax import _FUNCTIONS, _ITEMS, _WRAPPERS
from pluvy.languages.rust.imports import (
    COMMENTS as _COMMENTS,
)
from pluvy.languages.rust.paths import _transparent_call
from pluvy.languages.rust.reference_syntax import _call_name
from pluvy.languages.rust.type_evidence import _unit_annotation
from pluvy.languages.semantic_nodes import SemanticNodes
from pluvy.parsing.treesitter import field
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import Symbol
from pluvy.semantics.results import ResultKind, ResultResolver

_VALUE_EXPRESSIONS = frozenset(
    {
        "integer_literal",
        "float_literal",
        "string_literal",
        "raw_string_literal",
        "char_literal",
        "boolean_literal",
        "array_expression",
        "tuple_expression",
        "struct_expression",
        "closure_expression",
        "binary_expression",
        "unary_expression",
        "type_cast_expression",
        "reference_expression",
    }
)
_CONTAINERS = frozenset({"parenthesized_expression"})
_CONVERTERS = frozenset(
    {
        "to_string",
        "to_owned",
        "into",
        "try_into",
        "parse",
        "String::from",
        "String::from_utf8",
        "str::from_utf8",
        "i8::from",
        "i16::from",
        "i32::from",
        "i64::from",
        "i128::from",
        "isize::from",
        "u8::from",
        "u16::from",
        "u32::from",
        "u64::from",
        "u128::from",
        "usize::from",
        "f32::from",
        "f64::from",
    }
)
_CLIMB = frozenset({"generic_function", "parenthesized_expression", "reference_expression"})
_PROVEN_VALUES = frozenset(
    {
        "integer_literal",
        "float_literal",
        "string_literal",
        "raw_string_literal",
        "char_literal",
        "boolean_literal",
        "array_expression",
        "tuple_expression",
        "struct_expression",
    }
)


class RustFlowSyntax(SemanticNodes):
    """Prove Rust value results, returned bodies, conversions and discarded results."""

    def call_result(self, call: Node, symbol: Symbol, results: ResultResolver) -> ResultKind:
        """Prove a result from the annotation, or from values resolved in this snapshot."""
        if symbol.annotation is not None:
            return ResultKind.NONE if _unit_annotation(symbol.annotation) else ResultKind.VALUE
        if symbol.value is None or field(symbol.value, "body") is None:
            return ResultKind.UNRESOLVED
        index = results.index_for(symbol.node)
        return ResultKind.VALUE if _proven_values(symbol.value, index) else ResultKind.NONE

    def has_result(self, symbol: Symbol) -> bool:
        """Treat a unit return spelled with comments as the unit value it means."""
        if _unit_annotation(symbol.annotation):
            return False
        return super().has_result(symbol)

    def returned_values(self, node: Node) -> tuple[Node, ...]:
        body = field(node, "body")
        if body is None:
            return ()
        if body.type not in self.blocks:
            return (body,) if _proven_value(body) else ()
        returns = tuple(
            value
            for statement in self._body_nodes(body)
            if statement.type == "return_expression"
            for value in statement.named_children
            if _proven_value(value)
        )
        tail = self._tail(body)
        return (*returns, tail) if tail is not None else returns

    def _tail(self, body: Node) -> Node | None:
        """Return a proven literal, constructor or annotated-call tail of one block."""
        for child in reversed(body.named_children):
            if child.type in self.nonvalue_children or child.type in _ITEMS:
                continue
            return child if _proven_value(child) else None
        return None

    def discarded(self, node: Node, context: TreeContext) -> bool:
        parent = node.parent
        if parent is None:
            return False
        if parent.type == "expression_statement":
            return True
        pattern = field(parent, "pattern") if parent.type == "let_declaration" else None
        return pattern is not None and pattern.type == "_"

    def expression_result(self, node: Node, results: ResultResolver) -> ResultKind:
        if node.type == "parenthesized_expression" and node.named_child_count == 1:
            return results.expression(node.named_children[0])
        return ResultKind.VALUE if node.type in _VALUE_EXPRESSIONS else ResultKind.UNRESOLVED

    def result_consumed(self, node: Node) -> bool:
        """Treat a let binding as ingress rather than a use of a third-party result."""
        parent = node.parent
        if parent is not None and parent.type in self.wrappers:
            return self.result_consumed(parent)
        if parent is not None and parent.type == "let_declaration":
            return False
        return super().result_consumed(node)

    def typed_construction(self, node: Node) -> bool:
        return node.type == "struct_expression"

    def input_container(self, node: Node, parent: Node) -> bool:
        """Follow volatile and proven unwrap/expect wrappers as value containers."""
        if parent.type in _CONTAINERS | _WRAPPERS:
            return True
        if parent.type == "field_expression":
            return field(parent, "value") == node and _transparent_receiver(parent)
        return parent.type == "call_expression" and _transparent_call(parent)

    def conversion(self, node: Node) -> Node | None:
        """Locate the converter consuming a value through arguments, receivers or macros."""
        consumer = self._consumer(node)
        if consumer is None:
            return None
        if consumer.type == "macro_invocation":
            return field(consumer, "macro")
        return self._converter(self.call(consumer))

    def _consumer(self, node: Node) -> Node | None:
        """Return the innermost call or macro invocation that first consumes the value."""
        current = node
        while current.parent is not None:
            parent = current.parent
            if parent.type in {"arguments", "token_tree"}:
                return parent.parent
            if parent.type == "call_expression":
                return parent
            if not _wrapped(current):
                return None
            current = parent
        return None

    def _converter(self, callee: Node | None) -> Node | None:
        """Spell the converter name through turbofish and member call syntax."""
        while callee is not None and callee.type == "generic_function":
            callee = field(callee, "function")
        if callee is not None and callee.type == "field_expression":
            return field(callee, "field")
        return callee

    def builtin_converter(self, name: str) -> bool:
        return name in self.builtin_converters


def _proven_value(node: Node) -> bool:
    """Report a literal, composite value, closure or operator over proven values."""
    while node.type == "parenthesized_expression":
        children = [child for child in node.named_children if child.type not in _COMMENTS]
        if len(children) != 1:
            return False
        node = children[0]
    if node.type in _PROVEN_VALUES:
        return True
    if node.type in {"unary_expression", "binary_expression"}:
        return all(
            _proven_value(child) for child in node.named_children if child.type not in _COMMENTS
        )
    return False


def _proven_values(node: Node, index: SemanticIndex) -> bool:
    """Prove one function body's result from values and resolved in-snapshot calls."""
    body = field(node, "body")
    if body is None:
        return False
    values = list(_body_values(body))
    tail = _tail_value(body)
    if tail is not None:
        values.append(tail)
    return any(_resolved_value(value, index) for value in values)


def _body_values(body: Node) -> tuple[Node, ...]:
    """Collect one body's return operands, never entering a nested function or closure."""
    pending = [body]
    values: list[Node] = []
    while pending:
        node = pending.pop()
        if node.id != body.id and node.type in _FUNCTIONS:
            continue
        if node.type == "return_expression":
            values.extend(child for child in node.named_children if child.type not in _COMMENTS)
        pending.extend(reversed(node.named_children))
    return tuple(values)


def _tail_value(body: Node) -> Node | None:
    if body.type not in {"block"}:
        return body
    for child in reversed(body.named_children):
        if child.type in _COMMENTS or child.type in _ITEMS:
            continue
        return child if child.type != "expression_statement" else None
    return None


def _resolved_value(node: Node, index: SemanticIndex) -> bool:
    """Prove a value expression or a call whose resolved declaration returns a value."""
    value = _parenthesized_value(node)
    if value is None:
        return False
    if _proven_value(value) or value.type == "closure_expression":
        return True
    if value.type in {"unary_expression", "binary_expression"}:
        return _proven_operands(value, index)
    return _proven_call(value, index)


def _proven_operands(node: Node, index: SemanticIndex) -> bool:
    """Require every operand of an operator expression to be a proven value."""
    return all(
        _resolved_value(child, index)
        for child in node.named_children
        if child.type not in _COMMENTS
    )


def _proven_call(node: Node, index: SemanticIndex) -> bool:
    """Prove a plain function call whose resolved declaration returns a value."""
    if node.type != "call_expression":
        return False
    callee = _plain_callee(index.syntax.call(node))
    if callee is None:
        return False
    symbol = index.resolve(callee)
    if symbol is None or symbol.kind != "function" or symbol.annotation is None:
        return False
    return not _unit_annotation(symbol.annotation)


def _plain_callee(callee: Node | None) -> Node | None:
    """Read a turbofish specialization down to its callee, excluding method receivers."""
    callee = _call_name(callee)
    if callee is None or callee.type == "field_expression":
        return None
    return callee


def _parenthesized_value(node: Node) -> Node | None:
    """Reduce nested parentheses to the single expression they carry."""
    while node.type == "parenthesized_expression":
        children = [child for child in node.named_children if child.type not in _COMMENTS]
        if len(children) != 1:
            return None
        node = children[0]
    return node


def _transparent_receiver(node: Node) -> bool:
    """Report the receiver slot of a proven unwrap or expect call."""
    call = node.parent
    return call is not None and call.type == "call_expression" and _transparent_call(call)


def _wrapped(node: Node) -> bool:
    """Report whether a node is carried by a transparent wrapper, receiver or callee slot."""
    parent = node.parent
    if parent is None:
        return False
    return (
        parent.type in _CLIMB or _slot(parent, "value") == node or _slot(parent, "function") == node
    )


def _slot(parent: Node, name: str) -> Node | None:
    return field(parent, name) if parent.type in {"field_expression", "call_expression"} else None
