"""Rust None and literal guarded field assignments and struct initializers."""

from tree_sitter import Node

from pluvy.languages.projection_syntax import GrammarProjection
from pluvy.parsing.treesitter import field, node_text
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.projection.contracts import Branches, FieldKey, Primitive, Write


class RustProjection(GrammarProjection):
    """Match direct field writes and struct entries guarded by comparison branches."""

    members = frozenset({"field_expression"})
    blocks = frozenset({"block"})
    regions = frozenset({"block"})
    objects = frozenset({"struct_expression"})
    assignments = frozenset({"assignment_expression"})
    strings = frozenset({"string_literal", "raw_string_literal"})
    numbers = frozenset({"integer_literal", "float_literal"})
    booleans = frozenset({"boolean_literal"})

    def branches(self, node: Node) -> Branches | None:
        expression = self._guarded(node)
        if expression is None or expression.type != "if_expression":
            return None
        condition, action = field(expression, "condition"), field(expression, "consequence")
        alternative = field(expression, "alternative")
        if condition is None or action is None:
            return None
        return Branches(condition, action, alternative)

    def primitive(self, node: Node, index: SemanticIndex) -> Primitive | None:
        node = self.unwrap(node)
        scope = index.locations.get(node.id, 0)
        if (
            node.type == "identifier"
            and node_text(node) == "None"
            and index.lookup("None", scope) is None
        ):
            return Primitive("absent", "None")
        return super().primitive(node, index)

    def write(self, node: Node, construction: bool, index: SemanticIndex) -> Write | None:
        if not construction:
            return super().write(node, False, index)
        initializer = self._initializer(node)
        if initializer is None:
            return None
        key, value = field(initializer, "field"), field(initializer, "value")
        if key is None or value is None:
            return None
        return Write(None, FieldKey(index.text(key)), value)

    def immutable_alias(self, node: Node) -> bool:
        parent = node.parent
        return (
            parent is not None
            and parent.type == "let_declaration"
            and not any(child.type == "mutable_specifier" for child in parent.children)
        )

    def _guarded(self, node: Node) -> Node | None:
        if node.type == "expression_statement":
            children = self._children(node)
            return children[0] if len(children) == 1 else None
        return field(node, "value") if node.type == "field_initializer" else node

    def _initializer(self, node: Node) -> Node | None:
        current: Node | None = node
        while current is not None and current.type in self.blocks | {"else_clause"}:
            current = current.parent
        parent = current.parent if current is not None else None
        if (
            parent is None
            or parent.type != "field_initializer"
            or field(parent, "value") != current
        ):
            return None
        return parent
