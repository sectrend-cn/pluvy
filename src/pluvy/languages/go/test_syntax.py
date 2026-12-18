"""Go test declarations, fatal assertion calls and print families."""

from tree_sitter import Node

from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.testing.contracts import TestAssertion, TestDeclaration

_ASSERTION_NAMES = frozenset({"Error", "Errorf", "Fail", "FailNow", "Fatal", "Fatalf"})
_ASSERTION_PREFIX = "Fail"
_TESTING_PARAMETER_TYPES = frozenset({"*testing.T", "*testing.B", "*testing.F", "testing.TB"})
_PRINT_RECEIVERS = frozenset({"fmt", "log"})
_PRINT_PREFIX = "Print"
_TEST_PREFIX = "Test"
_CONTROL_STATEMENTS = frozenset(
    {
        "if_statement",
        "for_statement",
        "expression_switch_statement",
        "type_switch_statement",
        "select_statement",
    }
)


def _selector(call: Node) -> tuple[Node | None, Node | None]:
    selector = field(call, "function")
    if selector is None or selector.type != "selector_expression":
        return None, None
    return field(selector, "operand"), field(selector, "field")


def _selector_parts(call: Node) -> tuple[str, str]:
    receiver, member = _selector(call)
    return (
        node_text(receiver) if receiver is not None else "",
        node_text(member) if member is not None else "",
    )


def _is_assertion_member(member: str) -> bool:
    return member in _ASSERTION_NAMES or member.startswith(_ASSERTION_PREFIX)


def _is_assertion(call: Node, receivers: frozenset[str]) -> bool:
    receiver, member = _selector_parts(call)
    return receiver in receivers and _is_assertion_member(member)


def _is_foreign_assertion(call: Node, receivers: frozenset[str]) -> bool:
    receiver, member = _selector(call)
    if receiver is None or member is None or receiver.type != "identifier":
        return False
    return _is_assertion_member(node_text(member)) and node_text(receiver) not in receivers


def _testing_parameter_names(node: Node) -> set[str]:
    parameters = field(node, "parameters")
    if parameters is None:
        return set()
    names: set[str] = set()
    for parameter in parameters.named_children:
        parameter_type = field(parameter, "type")
        if parameter_type is None or node_text(parameter_type) not in _TESTING_PARAMETER_TYPES:
            continue
        names.update(
            node_text(name) for name in parameter.named_children if name.type == "identifier"
        )
    return names


def _testing_receivers(declaration: Node) -> frozenset[str]:
    receivers = _testing_parameter_names(declaration)
    body = field(declaration, "body")
    if body is None:
        return frozenset(receivers)
    for node in walk(body):
        if node.type == "func_literal":
            receivers.update(_testing_parameter_names(node))
    return frozenset(receivers)


def _is_print(call: Node) -> bool:
    receiver, member = _selector_parts(call)
    return receiver in _PRINT_RECEIVERS and member.startswith(_PRINT_PREFIX)


def _is_unrecognized_call(call: Node, receivers: frozenset[str]) -> bool:
    return not (
        _is_print(call) or _is_assertion(call, receivers) or _is_foreign_assertion(call, receivers)
    )


class GoTestSyntax:
    """Interpret Go Test functions and testing.T failure helpers."""

    def declarations(self, root: Node) -> tuple[TestDeclaration, ...]:
        return tuple(
            TestDeclaration(node, node_text(name))
            for node in walk(root)
            if node.type == "function_declaration"
            for name in (field(node, "name"),)
            if name is not None and node_text(name).startswith(_TEST_PREFIX)
        )

    def assertions(self, declaration: Node) -> tuple[TestAssertion, ...]:
        body = field(declaration, "body")
        if body is None:
            return ()
        receivers = _testing_receivers(declaration)
        return tuple(
            TestAssertion(node, "fatal")
            for node in walk(body)
            if node.type == "call_expression" and _is_assertion(node, receivers)
        )

    def unrecognized_calls(self, declaration: Node) -> tuple[Node, ...]:
        body = field(declaration, "body")
        if body is None:
            return ()
        receivers = _testing_receivers(declaration)
        return tuple(
            node
            for node in walk(body)
            if node.type == "call_expression" and _is_unrecognized_call(node, receivers)
        )

    def control_statements(self, declaration: Node) -> tuple[Node, ...]:
        body = field(declaration, "body")
        if body is None:
            return ()
        return tuple(node for node in walk(body) if node.type in _CONTROL_STATEMENTS)
