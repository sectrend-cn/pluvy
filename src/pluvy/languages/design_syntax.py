"""Interpret built-in grammar constructs needed by object-design policy."""

from tree_sitter import Node

from pluvy.architecture.options import DispatchSelector
from pluvy.parsing.treesitter import field, spelling
from pluvy.source import Source

_COMPARISON_OPERATORS = frozenset(
    {"==", "!=", "===", "!==", "<", "<=", ">", ">=", "in", "not in", "is", "is not", "instanceof"}
)
_TRANSPARENT_BINARY_OPERATORS = _COMPARISON_OPERATORS | {"&&", "||", "??"}
_TRANSPARENT_WRAPPER_TYPES = frozenset(
    {
        "parenthesized_expression",
        "boolean_operator",
        "not_operator",
        "comparison_operator",
        "argument_list",
        "arguments",
    }
)
_ASSERTION_CALL_PREFIXES = ("assert", "_assert")
_ASSERTION_CALL_ROOTS = frozenset({"assert", "_assert"})
_SELECTOR_ASSERTION_ROOTS = frozenset({"assert", "require"})
_EXPECT_CALL = "expect"
_FUNCTION_VALUE_TYPES = frozenset({"arrow_function", "function_expression", "generator_function"})


class GrammarDesignSyntax:
    """Classify identity comparisons and module-level function declarations."""

    def dispatch(self, node: Node, source: Source, selectors: tuple[DispatchSelector, ...]) -> bool:
        if not self._dispatch_syntax(node, source, selectors):
            return False
        if self._subject_dispatch(node):
            return True
        return not self._in_assertion(node, source)

    def _dispatch_syntax(
        self, node: Node, source: Source, selectors: tuple[DispatchSelector, ...]
    ) -> bool:
        if node.type in {"match_statement", "switch_statement", "expression_switch_statement"}:
            subject = field(node, "subject") or field(node, "value") or field(node, "condition")
            return subject is not None and self._selector(subject, source, selectors)
        return self._comparison_dispatch(self._comparison_operands(node, source), source, selectors)

    def _subject_dispatch(self, node: Node) -> bool:
        return node.type in {"match_statement", "switch_statement", "expression_switch_statement"}

    def _in_assertion(self, node: Node, source: Source) -> bool:
        ancestor = node.parent
        while ancestor is not None:
            if self._assertion_ancestor(ancestor, source):
                return True
            if not self._transparent_wrapper(ancestor, source):
                return False
            ancestor = ancestor.parent
        return False

    def _transparent_wrapper(self, node: Node, source: Source) -> bool:
        if node.type in _TRANSPARENT_WRAPPER_TYPES:
            return True
        if node.type == "binary_expression":
            operator = field(node, "operator")
            return (
                operator is not None and spelling(operator, source) in _TRANSPARENT_BINARY_OPERATORS
            )
        if node.type == "unary_expression":
            return any(child.type == "!" for child in node.children)
        return False

    def _assertion_ancestor(self, node: Node, source: Source) -> bool:
        if node.type == "assert_statement":
            return True
        if self._expect_call(node, source):
            matcher = self._expect_matcher_call(node)
            return matcher is not None and self._standalone_statement(matcher)
        return self._assertion_call(node, source) and self._standalone_statement(node)

    def _standalone_statement(self, node: Node) -> bool:
        return node.parent is not None and node.parent.type == "expression_statement"

    def _expect_call(self, node: Node, source: Source) -> bool:
        if node.type != "call_expression":
            return False
        function = field(node, "function")
        return (
            function is not None
            and function.type == "identifier"
            and spelling(function, source) == _EXPECT_CALL
        )

    def _expect_matcher_call(self, expect_call: Node) -> Node | None:
        current = expect_call
        while True:
            member = current.parent
            if (
                member is None
                or member.type != "member_expression"
                or field(member, "object") != current
            ):
                return None
            call = member.parent
            if (
                call is not None
                and call.type == "call_expression"
                and field(call, "function") == member
            ):
                return call
            current = member

    def _assertion_call(self, node: Node, source: Source) -> bool:
        if node.type == "call":
            return self._python_assertion_call(node, source)
        if node.type == "method_invocation":
            name = field(node, "name")
            return name is not None and spelling(name, source).startswith(_ASSERTION_CALL_PREFIXES)
        if node.type != "call_expression":
            return False
        return self._call_expression_assertion(node, source)

    def _python_assertion_call(self, node: Node, source: Source) -> bool:
        function = field(node, "function")
        if function is None:
            return False
        if function.type == "identifier":
            return spelling(function, source).startswith(_ASSERTION_CALL_PREFIXES)
        if function.type != "attribute":
            return False
        name = field(function, "attribute")
        target = name if name is not None else function
        return spelling(target, source).rsplit(".", 1)[-1].startswith(_ASSERTION_CALL_PREFIXES)

    def _call_expression_assertion(self, node: Node, source: Source) -> bool:
        function = field(node, "function")
        if function is None:
            return False
        if function.type == "identifier":
            name = spelling(function, source)
            return name.startswith(_ASSERTION_CALL_PREFIXES)
        if function.type == "member_expression":
            return self._expect_matcher(function, source) or (
                self._root_identifier(function, source) in _ASSERTION_CALL_ROOTS
            )
        if function.type == "selector_expression":
            return self._root_identifier(function, source) in _SELECTOR_ASSERTION_ROOTS
        return False

    def _expect_matcher(self, function: Node, source: Source) -> bool:
        current = function
        while current.type == "member_expression":
            owner = field(current, "object")
            if owner is None:
                return False
            current = owner
        callee = field(current, "function") if current.type == "call_expression" else None
        return (
            callee is not None
            and callee.type == "identifier"
            and spelling(callee, source) == _EXPECT_CALL
        )

    def _root_identifier(self, node: Node, source: Source) -> str | None:
        current = node
        while current.type in {"member_expression", "selector_expression"}:
            owner_field = "object" if current.type == "member_expression" else "operand"
            owner = field(current, owner_field)
            if owner is None:
                return None
            current = owner
        return spelling(current, source) if current.type == "identifier" else None

    def _comparison_operands(self, node: Node, source: Source) -> tuple[Node, ...]:
        if node.type == "comparison_operator":
            return tuple(child for child in node.named_children if not child.is_extra)
        if node.type != "binary_expression":
            return ()
        operator = field(node, "operator")
        if operator is None or spelling(operator, source) not in _COMPARISON_OPERATORS:
            return ()
        operands = (field(node, "left"), field(node, "right"))
        return tuple(operand for operand in operands if operand is not None)

    def _comparison_dispatch(
        self, operands: tuple[Node, ...], source: Source, selectors: tuple[DispatchSelector, ...]
    ) -> bool:
        """Report a selector compared with an identity by one adjacent chain operator."""
        return any(
            (self._selector(left, source, selectors) and self._identity(right, source))
            or (self._selector(right, source, selectors) and self._identity(left, source))
            for left, right in zip(operands, operands[1:], strict=False)
        )

    def _unwrapped_operand(self, node: Node) -> Node:
        while node.type == "parenthesized_expression":
            children = tuple(child for child in node.named_children if not child.is_extra)
            if len(children) != 1:
                break
            node = children[0]
        return node

    def _selector(
        self, node: Node, source: Source, selectors: tuple[DispatchSelector, ...]
    ) -> bool:
        node = self._unwrapped_operand(node)
        text = spelling(node, source)
        return text.rsplit(".", 1)[-1] in selectors

    def _identity(self, node: Node, source: Source) -> bool:
        node = self._unwrapped_operand(node)
        if node.type in {"string", "interpreted_string_literal", "raw_string_literal"}:
            return True
        if node.type in {"attribute", "member_expression", "selector_expression"}:
            return spelling(node, source).rsplit(".", 1)[-1].isupper()
        if node.type in {"set", "tuple", "list"}:
            return any(self._identity(child, source) for child in node.named_children)
        return False

    def module_functions(self, root: Node) -> tuple[Node, ...]:
        functions: list[Node] = []
        for child in root.named_children:
            node = child
            if child.type in {"decorated_definition", "export_statement"}:
                node = field(child, "definition") or field(child, "declaration") or child
            functions.extend(self._module_functions(node))
        return tuple(functions)

    def function_name(self, node: Node) -> Node | None:
        return field(node, "name")

    def _module_functions(self, node: Node) -> tuple[Node, ...]:
        if node.type in {
            "function_definition",
            "function_declaration",
            "generator_function_declaration",
        }:
            return (node,)
        if node.type in {"lexical_declaration", "variable_declaration"}:
            return tuple(
                child
                for child in node.named_children
                if (name := field(child, "name")) is not None
                and name.type == "identifier"
                and (value := field(child, "value")) is not None
                and self._unwrapped_function_value(value).type in _FUNCTION_VALUE_TYPES
            )
        return ()

    def _unwrapped_function_value(self, node: Node) -> Node:
        while node.type in {"parenthesized_expression", "satisfies_expression"}:
            children = tuple(child for child in node.named_children if not child.is_extra)
            if not children or (node.type == "parenthesized_expression" and len(children) != 1):
                break
            node = children[0]
        return node
