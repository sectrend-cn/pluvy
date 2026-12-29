"""Python annotation syntax traversal and broad annotation evidence."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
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
    _NON_EXPRESSION,
    PythonExternalTypes,
    _expression,
    _name,
    _text,
)
from pluvy.parsing.treesitter import field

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


@dataclass(frozen=True)
class _AnnotationScan:
    """Annotation issues and erased-type evidence collected in one traversal."""

    issues: tuple[_AnnotationIssue, ...] = ()
    erased: bool = False


def _merge_scans(scans: Iterable[_AnnotationScan]) -> _AnnotationScan:
    """Combine annotation scans while keeping issue order and any erased match."""
    issues: list[_AnnotationIssue] = []
    erased = False
    for scan in scans:
        issues.extend(scan.issues)
        erased = erased or scan.erased
    return _AnnotationScan(tuple(issues), erased)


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


def _forward_scan(
    annotation: str, aliases: Mapping[str, str], anchor: Node, external: PythonExternalTypes
) -> _AnnotationScan:
    tree = _forward_parser().parse(annotation.encode("utf-8"))
    root = tree.root_node
    statements = tuple(child for child in root.named_children if child.type != "comment")
    if _invalid_forward_root(root, statements):
        return _AnnotationScan(((anchor, "Invalid forward type annotation"),))
    statement = statements[0]
    if statement.type != "expression_statement" or statement.named_child_count != 1:
        return _AnnotationScan(((anchor, "Invalid forward type annotation"),))
    expression = statement.named_children[0]
    if expression.type in {"assignment", "augmented_assignment", "yield"}:
        return _AnnotationScan(((anchor, "Invalid forward type annotation"),))
    scan = _annotation_scan(expression, aliases, external)
    return _AnnotationScan(
        tuple((anchor, message) for _, message in scan.issues),
        scan.erased,
    )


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


def _written_terminal(node: Node) -> str:
    """Return the last type name segment exactly as written in source."""
    node = _expression(node)
    if node.type in {"identifier", "dotted_name"}:
        return _text(node).rsplit(".", 1)[-1]
    if node.type == "attribute":
        member = field(node, "attribute")
    elif node.type == "member_type":
        _, member = _member_type_parts(node)
    else:
        return ""
    return _text(member) if member is not None else ""


def _member_type_parts(node: Node) -> tuple[Node | None, Node | None]:
    children = tuple(child for child in node.named_children if child.type not in _NON_EXPRESSION)
    if len(children) < 2:
        return None, None
    return children[0], children[-1]


def _generic_base_scan(
    base: Node,
    qualified: str,
    arguments: list[Node],
    external: PythonExternalTypes,
    terminal_evidence: bool,
) -> _AnnotationScan:
    name = qualified.rsplit(".", 1)[-1]
    issues: list[_AnnotationIssue] = []
    broad = name in _BROAD
    external_match = external.annotation(
        qualified, _written_terminal(base) if terminal_evidence else None
    )
    if broad or external_match:
        issues.append((base, f"Preserve a concrete contract instead of {name}"))
    if name == "Callable" and _has_ellipsis(arguments):
        issues.append((base, "Preserve Callable parameter types instead of ellipsis"))
    return _AnnotationScan(tuple(issues), external_match)


def _generic_scan(
    expression: Node,
    aliases: Mapping[str, str],
    external: PythonExternalTypes,
    terminal_evidence: bool,
) -> _AnnotationScan:
    base, arguments = _generic_parts(expression)
    base = _expression(base) if base is not None else None
    qualified = _name(base, aliases) if base is not None else ""
    name = qualified.rsplit(".", 1)[-1]
    if name == "Literal":
        return _AnnotationScan()
    if name == "Annotated" and arguments:
        return _annotation_scan(arguments[0], aliases, external)
    scans = [_annotation_scan(arg, aliases, external) for arg in arguments]
    if base is not None and qualified != _LOCAL:
        scans.append(_generic_base_scan(base, qualified, arguments, external, terminal_evidence))
    return _merge_scans(scans)


def _string_scan(
    expression: Node, aliases: Mapping[str, str], external: PythonExternalTypes
) -> _AnnotationScan:
    value = _string_value(expression)
    if value is not None:
        return _forward_scan(value, aliases, expression, external)
    return _merge_scans(
        [
            _annotation_scan(child, aliases, external)
            for child in expression.named_children
            if child.type == "interpolation"
        ]
    )


def _lambda_scan(
    expression: Node, aliases: Mapping[str, str], external: PythonExternalTypes
) -> _AnnotationScan:
    parameters = field(expression, "parameters")
    shadowed: Mapping[str, str] = _LayeredAliases(
        (_LocalNames(_function_bindings(expression).parameters), aliases)
    )
    scans: list[_AnnotationScan] = []
    if parameters is not None:
        for parameter in parameters.named_children:
            value = field(parameter, "value")
            if value is not None:
                scans.append(_annotation_scan(value, aliases, external))
    body = field(expression, "body")
    if body is not None:
        scans.append(_annotation_scan(body, shadowed, external))
    return _merge_scans(scans)


def _annotation_scan(
    expression: Node,
    aliases: Mapping[str, str],
    external: PythonExternalTypes,
    terminal_evidence: bool = True,
) -> _AnnotationScan:
    expression = _expression(expression)
    if expression.type in {"string", "concatenated_string"}:
        return _string_scan(expression, aliases, external)
    if expression.type in {"generic_type", "subscript"}:
        return _generic_scan(expression, aliases, external, terminal_evidence)
    if expression.type == "lambda":
        return _lambda_scan(expression, aliases, external)
    qualified = _name(expression, aliases)
    if qualified == _LOCAL:
        return _AnnotationScan()
    if expression.type in {"attribute", "dotted_name", "member_type"}:
        return _qualified_scan(expression, qualified, aliases, external, terminal_evidence)
    named = _named_annotation_scan(expression, qualified, external, terminal_evidence)
    if named is not None:
        return named
    return _merge_scans(
        [_annotation_scan(child, aliases, external) for child in expression.named_children]
    )


def _qualified_scan(
    expression: Node,
    qualified: str,
    aliases: Mapping[str, str],
    external: PythonExternalTypes,
    terminal_evidence: bool,
) -> _AnnotationScan:
    receiver = field(expression, "object")
    anchor = expression
    if expression.type == "member_type":
        receiver, member = _member_type_parts(expression)
        if member is not None:
            anchor = member
    scans: list[_AnnotationScan] = []
    if receiver is not None:
        scans.append(_annotation_scan(receiver, aliases, external, False))
    named = _named_annotation_scan(anchor, qualified, external, terminal_evidence)
    if named is not None:
        scans.append(named)
    return _merge_scans(scans)


def _named_annotation_scan(
    expression: Node,
    qualified: str,
    external: PythonExternalTypes,
    terminal_evidence: bool,
) -> _AnnotationScan | None:
    written = _written_terminal(expression)
    name = qualified.rsplit(".", 1)[-1] or written
    broad = name in _BROAD
    external_match = external.annotation(qualified, written if terminal_evidence else None)
    if broad or external_match:
        return _AnnotationScan(
            ((expression, f"Preserve a concrete contract instead of {name}"),),
            external_match,
        )
    if name in _BARE:
        if _is_ast_reference(qualified):
            return _AnnotationScan()
        return _AnnotationScan(((expression, f"Supply concrete element types for {name}"),))
    return None


def _annotation_issues(
    expression: Node, aliases: Mapping[str, str], external: PythonExternalTypes
) -> tuple[_AnnotationIssue, ...]:
    return _annotation_scan(expression, aliases, external).issues


def _erased_annotation(
    expression: Node, aliases: Mapping[str, str], external: PythonExternalTypes
) -> bool:
    """Report whether any annotation name matches an enabled erased type."""
    if expression.has_error:
        return False
    return _annotation_scan(expression, aliases, external).erased
