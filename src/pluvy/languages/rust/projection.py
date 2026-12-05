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
    objects = frozenset({"struct_expression", "field_initializer_list"})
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

    def empty(self, node: Node | None) -> bool:
        """Accept an explicit None alternative as the omitted branch of a Nullable copy."""
        if node is None:
            return True
        action = self._action(node)
        if action.type == "identifier" and node_text(action) == "None":
            return True
        return super().empty(node)

    def write(self, node: Node, construction: bool, index: SemanticIndex) -> Write | None:
        if not construction:
            return super().write(node, False, index)
        value = self._action(node)
        initializer = self._initializer(value)
        key = field(initializer, "field") if initializer is not None else None
        if key is None:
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
        """Find the struct entry whose value contains the guarded branch's value."""
        current: Node | None = node
        while current is not None:
            parent = current.parent
            if parent is None:
                return None
            value = field(parent, "value") if parent.type == "field_initializer" else None
            if (
                value is not None
                and value.start_byte <= node.start_byte
                and node.end_byte <= value.end_byte
            ):
                return parent
            current = parent
        return None
