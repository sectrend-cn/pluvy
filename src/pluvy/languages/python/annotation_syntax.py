"""Python annotation syntax traversal and broad annotation evidence."""

from collections.abc import Mapping
from functools import lru_cache

import tree_sitter_python
from tree_sitter import Language as Grammar
from tree_sitter import Node, Parser

from pluvy.languages.python.import_aliases import (
    _function_bindings,
    _LayeredAliases,
    _LocalNames,
)
from pluvy.languages.python.type_syntax import (
    _LOCAL,
    PythonExternalTypes,
    _expression,
    _name,
    _text,
)
from pluvy.parsing.treesitter import field

_NON_EXPRESSION = frozenset({"comment", "line_continuation"})
_BROAD = frozenset({"Any", "object"})
_BARE = frozenset(
    {
        "list",
        "dict",
        "set",
        "tuple",
        "frozenset",
        "List",
        "Dict",
        "Set",
        "Tuple",
        "Mapping",
        "MutableMapping",
        "Sequence",
        "Iterable",
        "Iterator",
        "Callable",
    }
)

type _AnnotationIssue = tuple[Node, str]


def _annotations(nodes: tuple[Node, ...]) -> tuple[Node, ...]:
    result: list[Node] = []
    for node in nodes:
        annotation = None
        if node.type in {"typed_parameter", "typed_default_parameter", "assignment"}:
            annotation = field(node, "type")
        elif node.type == "function_definition":
            annotation = field(node, "return_type")
        elif node.type == "type_alias_statement":
            annotation = field(node, "right")
        if annotation is not None and not annotation.has_error:
            result.append(_expression(annotation))
    return tuple(result)


def _string_value(node: Node) -> str | None:
    if node.type == "concatenated_string":
        parts: list[str] = []
        for child in node.named_children:
            if child.type in _NON_EXPRESSION:
                continue
            value = _string_value(child)
            if value is None:
                return None
            parts.append(value)
        return "".join(parts)
    start = next((child for child in node.named_children if child.type == "string_start"), None)
    if start is None:
        return None
    return _decode_string(node, _text(start).lower())


def _decode_string(node: Node, prefix: str) -> str | None:
    """Decode Python text literals while preserving UTF-8 characters and raw strings."""
    if "b" in prefix or "f" in prefix:
        return None
    content = "".join(
        _text(child) for child in node.named_children if child.type == "string_content"
    )
    if "r" in prefix:
        return content
    try:
        return content.encode("ascii", "backslashreplace").decode("unicode_escape")
    except UnicodeDecodeError:
        return None


def _invalid_forward_root(root: Node, statements: tuple[Node, ...]) -> bool:
    return (
        root.has_error or len(statements) != 1 or any(child.type == ";" for child in root.children)
    )


def _forward_issues(
    annotation: str, aliases: Mapping[str, str], anchor: Node, external: PythonExternalTypes
) -> tuple[_AnnotationIssue, ...]:
    tree = _forward_parser().parse(annotation.encode("utf-8"))
    root = tree.root_node
    statements = tuple(child for child in root.named_children if child.type != "comment")
    if _invalid_forward_root(root, statements):
        return ((anchor, "Invalid forward type annotation"),)
    statement = statements[0]
    if statement.type != "expression_statement" or statement.named_child_count != 1:
        return ((anchor, "Invalid forward type annotation"),)
    expression = statement.named_children[0]
    if expression.type in {"assignment", "augmented_assignment", "yield"}:
        return ((anchor, "Invalid forward type annotation"),)
    issues = _annotation_issues(expression, aliases, external)
    return tuple((anchor, message) for _, message in issues)


@lru_cache(maxsize=1)
def _forward_parser() -> Parser:
    return Parser(Grammar(tree_sitter_python.language()))


def _generic_arguments(arguments: list[Node]) -> list[Node]:
    return [argument for argument in arguments if argument.type not in _NON_EXPRESSION]


def _generic_parts(expression: Node) -> tuple[Node | None, list[Node]]:
    if expression.type == "generic_type":
        base, parameters = _generic_arguments(expression.named_children)
        return base, _generic_arguments(parameters.named_children)
    return field(expression, "value"), _generic_arguments(
        expression.children_by_field_name("subscript")
    )


def _has_ellipsis(arguments: list[Node]) -> bool:
    if not arguments:
        return False
    node = arguments[0]
    while node.type in {"type", "parenthesized_expression"}:
        children = _generic_arguments(node.named_children)
        if len(children) != 1:
            return False
        node = children[0]
    return node.type == "ellipsis"


def _is_ast_reference(qualified: str) -> bool:
    return qualified.startswith("ast.")


def _generic_base_issues(
    base: Node, qualified: str, arguments: list[Node], external: PythonExternalTypes
) -> list[_AnnotationIssue]:
    name = qualified.rsplit(".", 1)[-1]
    issues: list[_AnnotationIssue] = []
    broad = name in _BROAD
    external_match = external.annotation(qualified, name)
    if broad or external_match:
        issues.append((base, f"Preserve a concrete contract instead of {name}"))
    if name == "Callable" and _has_ellipsis(arguments):
        issues.append((base, "Preserve Callable parameter types instead of ellipsis"))
    return issues


def _generic_issues(
    expression: Node, aliases: Mapping[str, str], external: PythonExternalTypes
) -> tuple[_AnnotationIssue, ...]:
    base, arguments = _generic_parts(expression)
    base = _expression(base) if base is not None else None
    qualified = _name(base, aliases) if base is not None else ""
    name = qualified.rsplit(".", 1)[-1]
    if name == "Literal":
        return ()
    if name == "Annotated" and arguments:
        return _annotation_issues(arguments[0], aliases, external)
    issues = [issue for arg in arguments for issue in _annotation_issues(arg, aliases, external)]
    if base is not None:
        issues.extend(_generic_base_issues(base, qualified, arguments, external))
    return tuple(issues)


def _string_issues(
    expression: Node, aliases: Mapping[str, str], external: PythonExternalTypes
) -> tuple[_AnnotationIssue, ...]:
    value = _string_value(expression)
    if value is not None:
        return _forward_issues(value, aliases, expression, external)
    return tuple(
        issue
        for child in expression.named_children
        if child.type == "interpolation"
        for issue in _annotation_issues(child, aliases, external)
    )


def _lambda_issues(
    expression: Node, aliases: Mapping[str, str], external: PythonExternalTypes
) -> tuple[_AnnotationIssue, ...]:
    parameters = field(expression, "parameters")
    shadowed: Mapping[str, str] = _LayeredAliases(
        (_LocalNames(_function_bindings(expression).parameters), aliases)
    )
    issues: list[_AnnotationIssue] = []
    if parameters is not None:
        for parameter in parameters.named_children:
            value = field(parameter, "value")
            if value is not None:
                issues.extend(_annotation_issues(value, aliases, external))
    body = field(expression, "body")
    if body is not None:
        issues.extend(_annotation_issues(body, shadowed, external))
    return tuple(issues)


def _annotation_issues(
    expression: Node, aliases: Mapping[str, str], external: PythonExternalTypes
) -> tuple[_AnnotationIssue, ...]:
    expression = _expression(expression)
    if expression.type in {"string", "concatenated_string"}:
        return _string_issues(expression, aliases, external)
    if expression.type in {"generic_type", "subscript"}:
        return _generic_issues(expression, aliases, external)
    if expression.type == "lambda":
        return _lambda_issues(expression, aliases, external)
    qualified = _name(expression, aliases)
    if qualified == _LOCAL:
        return ()
    named = _named_annotation_issues(expression, qualified, external)
    if named is not None:
        return named
    if expression.type in {"attribute", "dotted_name"}:
        receiver = field(expression, "object")
        return _annotation_issues(receiver, aliases, external) if receiver is not None else ()
    issues: list[_AnnotationIssue] = []
    for child in expression.named_children:
        issues.extend(_annotation_issues(child, aliases, external))
    return tuple(issues)


def _named_annotation_issues(
    expression: Node, qualified: str, external: PythonExternalTypes
) -> tuple[_AnnotationIssue, ...] | None:
    name = qualified.rsplit(".", 1)[-1]
    broad = name in _BROAD
    external_match = external.annotation(qualified, name)
    if broad or external_match:
        return ((expression, f"Preserve a concrete contract instead of {name}"),)
    if name in _BARE:
        if _is_ast_reference(qualified):
            return ()
        return ((expression, f"Supply concrete element types for {name}"),)
    return None
