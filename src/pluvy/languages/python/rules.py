"""Python contract checks over the shared tree-sitter source context."""

from dataclasses import dataclass

import tree_sitter_python
from tree_sitter import Language as Grammar
from tree_sitter import Node, Parser

from pluvy.analysis.context import TreeContext
from pluvy.analysis.requirements import RuleRequirements
from pluvy.diagnostics import Finding
from pluvy.languages.python.type_syntax import (
    _aliases,
    _expression,
    _expression_name,
    _name,
    _text,
)
from pluvy.parsing.treesitter import field, walk
from pluvy.policy.type_options import ANNOTATION, ASSERTION, SIGNATURE, WILDCARD
from pluvy.semantics.encoding import EncodingRule
from pluvy.semantics.encoding_options import BROAD_TYPE
from pluvy.source import Source

_BROAD = frozenset({"Any", "object", "JsonValue", "BaseModel"})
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


def _finding(source: Source, node: Node, rule: str, message: str) -> Finding:
    return Finding(
        path=source.path,
        line=node.start_point.row + 1,
        column=node.start_point.column + 1,
        rule=rule,
        message=message,
    )


def _annotations(root: Node) -> tuple[Node, ...]:
    result: list[Node] = []
    for node in walk(root):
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


@dataclass(frozen=True)
class _AnnotationReport:
    """Carry annotation problems with the annotation nodes that already report them."""

    messages: tuple[str, ...] = ()
    nodes: frozenset[int] = frozenset()

    @classmethod
    def own(cls, node: Node, messages: tuple[str, ...]) -> "_AnnotationReport":
        """Report problems an annotation expression states for that very node."""
        return cls(messages, frozenset({node.id}))

    @classmethod
    def combined(cls, reports: tuple["_AnnotationReport", ...]) -> "_AnnotationReport":
        """Merge child reports without losing the nodes they explain."""
        return cls(
            tuple(message for report in reports for message in report.messages),
            frozenset(node for report in reports for node in report.nodes),
        )

    def at(self, node: Node | None, messages: tuple[str, ...]) -> "_AnnotationReport":
        """Add problems that explain a marker carried by the given node."""
        nodes = self.nodes if node is None else self.nodes | frozenset({node.id})
        return _AnnotationReport(self.messages + messages, nodes)


def _forward_report(annotation: str, aliases: dict[str, str]) -> _AnnotationReport:
    """Re-read a forward annotation, whose own tree cannot explain source markers."""
    tree = Parser(Grammar(tree_sitter_python.language())).parse(annotation.encode("utf-8"))
    root = tree.root_node
    invalid = _AnnotationReport(("Invalid forward type annotation",))
    statements = tuple(child for child in root.named_children if child.type != "comment")
    if root.has_error or len(statements) != 1:
        return invalid
    statement = statements[0]
    if statement.type != "expression_statement" or statement.named_child_count != 1:
        return invalid
    expression = statement.named_children[0]
    if expression.type in {"assignment", "augmented_assignment", "yield"}:
        return invalid
    return _AnnotationReport(_annotation_report(expression, aliases).messages)


def _generic_parts(expression: Node) -> tuple[Node | None, list[Node]]:
    if expression.type == "generic_type":
        base, parameters = expression.named_children
        return base, parameters.named_children
    return field(expression, "value"), expression.children_by_field_name("subscript")


def _has_ellipsis(arguments: list[Node]) -> bool:
    return any(node.type == "ellipsis" for argument in arguments for node in walk(argument))


def _generic_report(expression: Node, aliases: dict[str, str]) -> _AnnotationReport:
    """Report the type positions of a generic annotation, skipping runtime metadata."""
    base, arguments = _generic_parts(expression)
    name = _name(base, aliases).rsplit(".", 1)[-1] if base is not None else ""
    if name == "Literal":
        return _AnnotationReport()
    if name == "Annotated" and arguments:
        return _annotation_report(arguments[0], aliases)
    report = _AnnotationReport.combined(
        tuple(_annotation_report(argument, aliases) for argument in arguments)
    )
    if name in _BROAD and base is not None:
        report = report.at(_expression(base), (f"Preserve a concrete contract instead of {name}",))
    if name == "Callable" and _has_ellipsis(arguments):
        report = report.at(None, ("Preserve Callable parameter types instead of ellipsis",))
    return report


def _string_report(expression: Node, aliases: dict[str, str]) -> _AnnotationReport:
    value = _string_value(expression)
    if value is not None:
        return _forward_report(value, aliases)
    return _AnnotationReport.combined(
        tuple(
            _annotation_report(child, aliases)
            for child in expression.named_children
            if child.type == "interpolation"
        )
    )


def _annotation_report(expression: Node, aliases: dict[str, str]) -> _AnnotationReport:
    if expression.type in {"string", "concatenated_string"}:
        return _string_report(expression, aliases)
    if expression.type in {"generic_type", "subscript"}:
        return _generic_report(expression, aliases)
    name = _name(expression, aliases).rsplit(".", 1)[-1]
    if name in _BROAD:
        return _AnnotationReport.own(
            _expression(expression), (f"Preserve a concrete contract instead of {name}",)
        )
    if name in _BARE:
        return _AnnotationReport.own(
            _expression(expression), (f"Supply concrete element types for {name}",)
        )
    return _AnnotationReport.combined(
        tuple(_annotation_report(child, aliases) for child in expression.named_children)
    )


def _splat_names(parameter: Node) -> tuple[str, ...]:
    return tuple(
        _text(child)
        for child in parameter.named_children
        if child.type == "identifier" and _text(child) not in {"self", "cls"}
    )


def _untyped_parameters(parameters: Node) -> list[str]:
    missing: list[str] = []
    variadic: list[str] = []
    for parameter in parameters.named_children:
        if field(parameter, "type") is not None:
            continue
        name = field(parameter, "name") or parameter
        if name.type in {"list_splat_pattern", "dictionary_splat_pattern"}:
            variadic.extend(_splat_names(name))
        elif name.type == "identifier" and _text(name) not in {"self", "cls"}:
            missing.append(_text(name))
    return [*missing, *variadic]


def _signature_findings(source: Source, node: Node) -> tuple[Finding, ...]:
    if node.type != "function_definition" or node.has_error:
        return ()
    parameters = field(node, "parameters")
    if parameters is None:
        return ()
    missing = _untyped_parameters(parameters)
    if field(node, "return_type") is None:
        missing.append("return")
    return (
        (
            _finding(
                source,
                node,
                SIGNATURE.name,
                f"Declare concrete interface types: {', '.join(missing)}",
            ),
        )
        if missing
        else ()
    )


def _escape_findings(
    source: Source, node: Node, aliases: dict[str, str], annotated: frozenset[int]
) -> tuple[Finding, ...]:
    callee = field(node, "function") if node.type == "call" else None
    if callee is not None:
        name = _name(callee, aliases)
        if name in {"typing.cast", "typing_extensions.cast", "typing.no_type_check"}:
            return (_finding(source, node, ASSERTION.name, f"Do not bypass typing with {name}"),)
    if (
        node.type in {"identifier", "attribute"}
        and _expression_name(node)
        and node.id not in annotated
    ):
        return _marker_findings(source, node, _name(node, aliases))
    if node.type == "import_from_statement" and any(
        child.type == "wildcard_import" for child in node.named_children
    ):
        return (_finding(source, node, WILDCARD.name, "Import explicit supported names"),)
    return ()


def _marker_findings(source: Source, node: Node, name: str) -> tuple[Finding, ...]:
    if name in {"typing.Any", "typing_extensions.Any", "pydantic.JsonValue"}:
        return (_finding(source, node, BROAD_TYPE.name, f"Do not erase contracts with {name}"),)
    return ()


@dataclass(frozen=True)
class PythonTypeRule:
    """Own Python annotation, interface and escape policy over tree evidence."""

    encoding: EncodingRule
    name: str = "builtin.types.python"
    api_version: int = 2
    requirements: RuleRequirements = RuleRequirements(semantic_evidence=True)
    rule_ids: tuple[str, ...] = (
        ANNOTATION.name,
        SIGNATURE.name,
        ASSERTION.name,
        BROAD_TYPE.name,
        WILDCARD.name,
    )

    def check(self, context: TreeContext) -> tuple[Finding, ...]:
        aliases = _aliases(context.root)
        boundary = context.require_boundary()
        reports = tuple(
            (expression, _annotation_report(expression, aliases))
            for expression in _annotations(context.root)
            if not boundary.contains(expression)
        )
        annotated = frozenset(node for _, report in reports for node in report.nodes)
        findings: list[Finding] = []
        for expression, report in reports:
            for message in report.messages:
                findings.append(_finding(context.source, expression, ANNOTATION.name, message))
        for node in walk(context.root):
            findings.extend(_signature_findings(context.source, node))
            if not boundary.contains(node):
                findings.extend(_escape_findings(context.source, node, aliases, annotated))
        findings.extend(self.encoding.check(context))
        return tuple(findings)
