"""Python wide-capture handlers and their failure-propagation evidence."""

from collections.abc import Iterator

from tree_sitter import Node

from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.failure import FallbackChain, SwallowedHandler

_WIDE_TYPES = frozenset({"BaseException", "Exception"})
_AUXILIARY_NODES = frozenset({"comment", "line_continuation"})
_CLAUSE_AUXILIARIES = _AUXILIARY_NODES | {"block"}
_NESTED_SCOPE_TYPES = frozenset({"function_definition", "lambda", "class_definition"})
_LEFT_TARGET_TYPES = frozenset(
    {"assignment", "augmented_assignment", "for_statement", "for_in_clause"}
)
_BINDING_CONTAINER_TYPES = frozenset(
    {
        "pattern_list",
        "tuple_pattern",
        "list_pattern",
        "list_splat_pattern",
        "list_splat",
        "expression_list",
        "tuple",
        "list",
        "parenthesized_expression",
    }
)
_NON_VALUE_ANCESTORS = frozenset(
    {
        "import_statement",
        "import_from_statement",
        "global_statement",
        "nonlocal_statement",
        "type",
    }
)


def _capture_types(clause: Node) -> tuple[Node, ...]:
    """Return direct exception type nodes without auxiliary syntax or handler body."""
    return tuple(child for child in clause.named_children if child.type not in _CLAUSE_AUXILIARIES)


def _has_header_error(clause: Node) -> bool:
    """Return whether a direct clause child outside the handler block has a parse error."""
    if not clause.has_error:
        return False
    return any(child.type != "block" and child.has_error for child in clause.children)


def _unwrapped(node: Node) -> Node:
    """Strip only transparent parentheses that wrap a single expression."""
    current = node
    while current.type == "parenthesized_expression":
        children = tuple(child for child in current.named_children if not child.is_extra)
        if len(children) != 1:
            break
        current = children[0]
    return current


def _declared_type(capture: Node) -> Node:
    if capture.type == "as_pattern":
        declared = next(
            (child for child in capture.named_children if child.type not in _AUXILIARY_NODES),
            None,
        )
        if declared is not None:
            return declared
    return capture


def _wide_type(declared: Node) -> Node | None:
    if declared.type == "identifier":
        return declared if node_text(declared) in _WIDE_TYPES else None
    if declared.type == "tuple":
        for element in declared.named_children:
            child = _unwrapped(element)
            if child.type == "identifier" and node_text(child) in _WIDE_TYPES:
                return child
    return None


def _wide_handler(clause: Node) -> str | None:
    """Return the handler spelling when a clause captures a wide exception type."""
    captures = _capture_types(clause)
    if not captures:
        return "except"
    if len(captures) > 1 and _has_header_error(clause):
        captures = captures[:1]
    declared = tuple(_declared_type(capture) for capture in captures)
    wider = tuple(_unwrapped(node) for node in declared)
    if not any(_wide_type(node) is not None for node in wider):
        return None
    if len(wider) == 1:
        return f"except {node_text(wider[0])}"
    return f"except {', '.join(node_text(node) for node in declared)}"


def _handler_block(clause: Node) -> Node | None:
    return next((child for child in clause.named_children if child.type == "block"), None)


def _has_raise(block: Node) -> bool:
    return any(node.type == "raise_statement" for node in walk(block))


def _walk_current_scope(root: Node) -> Iterator[Node]:
    """Yield syntax in root, excluding nested function, lambda and class scopes."""
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type in _NESTED_SCOPE_TYPES:
            continue
        yield node
        pending.extend(reversed(node.named_children))


def _nonzero_integer(node: Node | None) -> bool:
    """Recognize an integer, optionally signed, whose literal value is nonzero."""
    while node is not None and node.type == "unary_operator":
        operator = field(node, "operator")
        if operator is None or operator.type not in {"+", "-"}:
            return False
        node = field(node, "argument")
    if node is None or node.type != "integer":
        return False
    try:
        return int(node_text(node), 0) != 0
    except ValueError:
        return False


def _returns_failure(node: Node) -> bool:
    """Recognize a return statement with a directly nonzero integer value."""
    if node.type != "return_statement":
        return False
    value = next(
        (child for child in node.named_children if child.type not in _AUXILIARY_NODES),
        None,
    )
    return _nonzero_integer(value)


def _identifier_named(node: Node | None, name: str) -> bool:
    """Check whether a node is an identifier with the exact given spelling."""
    return node is not None and node.type == "identifier" and node_text(node) == name


def _is_sys_exit_function(function: Node | None) -> bool:
    """Recognize the exact sys.exit attribute spelling."""
    if function is None or function.type != "attribute":
        return False
    return _identifier_named(field(function, "object"), "sys") and _identifier_named(
        field(function, "attribute"), "exit"
    )


def _positional_arguments(call: Node) -> tuple[Node, ...]:
    """Return value arguments of a call, excluding comments and line continuations."""
    arguments = field(call, "arguments")
    if arguments is None or arguments.type != "argument_list":
        return ()
    return tuple(child for child in arguments.named_children if child.type not in _AUXILIARY_NODES)


def _exits_failure(node: Node) -> bool:
    """Recognize sys.exit with one directly nonzero integer or string argument."""
    if node.type != "call" or not _is_sys_exit_function(field(node, "function")):
        return False
    positional = _positional_arguments(node)
    if len(positional) != 1:
        return False
    argument = positional[0]
    if argument.type == "keyword_argument":
        return False
    return argument.type == "string" or _nonzero_integer(argument)


def _has_terminal_propagation(block: Node) -> bool:
    """Find current-scope failure returns or process exits in a handler."""
    for node in _walk_current_scope(block):
        if _returns_failure(node) or _exits_failure(node):
            return True
    return False


def _assigned_true_name(assignment: Node) -> str | None:
    """Return the direct bare target name when the assignment chain ends in True."""
    left = field(assignment, "left")
    if left is None or left.type != "identifier":
        return None
    value = field(assignment, "right")
    while value is not None and value.type == "assignment":
        value = field(value, "right")
    if value is None or value.type != "true":
        return None
    return node_text(left)


def _failure_flag_names(block: Node) -> frozenset[str]:
    """Collect bare names assigned True, including links in a True-valued chain."""
    names: set[str] = set()
    for node in _walk_current_scope(block):
        if node.type != "assignment":
            continue
        name = _assigned_true_name(node)
        if name is not None:
            names.add(name)
    return frozenset(names)


def _observation_roots(trial: Node) -> tuple[Node, ...]:
    """Return finally bodies and later direct statements in the nearest lexical block."""
    roots: list[Node] = []
    for child in trial.named_children:
        if child.type == "finally_clause":
            block = _handler_block(child)
            if block is not None:
                roots.append(block)
    scope = trial.parent
    if scope is not None:
        roots.extend(child for child in scope.named_children if child.start_byte > trial.end_byte)
    return tuple(roots)


def _is_write_target(node: Node) -> bool:
    """Check whether an identifier occupies a binding target position."""
    child = node
    parent = node.parent
    while parent is not None:
        if parent.type in _BINDING_CONTAINER_TYPES:
            child, parent = parent, parent.parent
            continue
        if parent.type == "as_pattern_target":
            return True
        if parent.type in _LEFT_TARGET_TYPES and field(parent, "left") == child:
            return True
        if parent.type == "named_expression":
            return field(parent, "name") == child
        if parent.type == "delete_statement":
            return True
        return False
    return False


def _is_non_value_name(node: Node) -> bool:
    """Check whether an identifier names a member, keyword, annotation, import or pattern."""
    child = node
    parent = node.parent
    while parent is not None:
        if parent.type in _NON_VALUE_ANCESTORS:
            return True
        if parent.type == "attribute" and field(parent, "attribute") == child:
            return True
        if parent.type == "keyword_argument" and field(parent, "name") == child:
            return True
        if parent.type == "case_clause" and all(
            field(parent, name) != child for name in ("guard", "consequence")
        ):
            return True
        child, parent = parent, parent.parent
    return False


def _is_read(node: Node) -> bool:
    """Distinguish a bare-name value read from write targets and non-value names."""
    return not _is_write_target(node) and not _is_non_value_name(node)


def _has_observed_failure_flag(clause: Node, names: frozenset[str]) -> bool:
    """Check whether a True-valued handler flag is read in an observation root."""
    if not names:
        return False
    trial = clause.parent
    if trial is None:
        return False
    for root in _observation_roots(trial):
        for node in _walk_current_scope(root):
            if node.type == "identifier" and node_text(node) in names and _is_read(node):
                return True
    return False


def _has_propagation(clause: Node, block: Node) -> bool:
    """Combine terminal and observed-failure-flag evidence for one Python handler."""
    if _has_terminal_propagation(block):
        return True
    return _has_observed_failure_flag(clause, _failure_flag_names(block))


class PythonFailureSyntax:
    """Interpret bare and typed `except` clauses without runtime evaluation."""

    def swallowed_handlers(self, root: Node) -> tuple[SwallowedHandler, ...]:
        handlers: list[SwallowedHandler] = []
        for clause in walk(root):
            if clause.type != "except_clause":
                continue
            handler = _wide_handler(clause)
            if handler is None:
                continue
            block = _handler_block(clause)
            if block is None or _has_raise(block) or _has_propagation(clause, block):
                continue
            handlers.append(SwallowedHandler(clause, handler))
        return tuple(handlers)

    def fallback_chains(self, _: Node) -> tuple[FallbackChain, ...]:
        return ()
