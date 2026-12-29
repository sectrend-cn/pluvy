"""Python contract checks over the shared tree-sitter source context."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.analysis.requirements import RuleRequirements
from pluvy.diagnostics import Finding
from pluvy.languages.python.annotation_syntax import _annotation_issues, _annotations
from pluvy.languages.python.import_aliases import ImportAliases
from pluvy.languages.python.type_syntax import (
    PythonExternalTypes,
    _expression_name,
    _name,
    _text,
)
from pluvy.parsing.treesitter import field
from pluvy.policy.type_options import ANNOTATION, ASSERTION, SIGNATURE, WILDCARD
from pluvy.semantics.encoding import EncodingRule
from pluvy.semantics.encoding_options import BROAD_TYPE
from pluvy.source import Source

_ESCAPE_NODES = frozenset({"call", "identifier", "attribute"})


def _finding(source: Source, node: Node, rule: str, message: str) -> Finding:
    return Finding(
        path=source.path,
        line=node.start_point.row + 1,
        column=node.start_point.column + 1,
        rule=rule,
        message=message,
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
    source: Source, node: Node, aliases: ImportAliases, external: PythonExternalTypes
) -> tuple[Finding, ...]:
    callee = field(node, "function") if node.type == "call" else None
    if callee is not None:
        name = _name(callee, aliases.visible(node))
        standard = name in {"typing.cast", "typing.no_type_check"}
        external_match = external.assertion(name)
        if standard or external_match:
            return (_finding(source, node, ASSERTION.name, f"Do not bypass typing with {name}"),)
    if node.type in {"identifier", "attribute"} and _expression_name(node):
        return _marker_findings(source, node, _name(node, aliases.visible(node)), external)
    return ()


def _marker_findings(
    source: Source, node: Node, name: str, external: PythonExternalTypes
) -> tuple[Finding, ...]:
    standard = name == "typing.Any"
    external_match = external.reference(name)
    if standard or external_match:
        return (_finding(source, node, BROAD_TYPE.name, f"Do not erase contracts with {name}"),)
    return ()


@dataclass(frozen=True)
class PythonAnnotationRule:
    """Own Python annotation policy while recording matched external declarations."""

    name: str = "builtin.annotation.python"
    api_version: int = 2
    requirements: RuleRequirements = RuleRequirements(semantic_evidence=True)
    rule_ids: tuple[str, ...] = (ANNOTATION.name,)

    def check(self, context: TreeContext) -> tuple[Finding, ...]:
        aliases = ImportAliases(context.nodes)
        external = PythonExternalTypes.for_context(context)
        boundary = context.require_boundary()
        findings: list[Finding] = []
        for expression in _annotations(context.nodes):
            issues = _annotation_issues(expression, aliases.visible(expression), external)
            if boundary.contains(expression):
                continue
            for anchor, issue in issues:
                findings.append(_finding(context.source, anchor, ANNOTATION.name, issue))
        return tuple(findings)


@dataclass(frozen=True)
class PythonSignatureRule:
    """Own Python interface annotation policy over pure syntax evidence."""

    name: str = "builtin.signature.python"
    api_version: int = 2
    requirements: RuleRequirements = RuleRequirements()
    rule_ids: tuple[str, ...] = (SIGNATURE.name,)

    def check(self, context: TreeContext) -> tuple[Finding, ...]:
        return tuple(
            finding
            for node in context.nodes
            for finding in _signature_findings(context.source, node)
        )


@dataclass(frozen=True)
class PythonBroadTypeRule:
    """Own Python escape and broad-type policy while preserving liveness evidence."""

    encoding: EncodingRule
    name: str = "builtin.types.python"
    api_version: int = 2
    requirements: RuleRequirements = RuleRequirements(semantic_evidence=True)
    rule_ids: tuple[str, ...] = (ASSERTION.name, BROAD_TYPE.name)

    def check(self, context: TreeContext) -> tuple[Finding, ...]:
        aliases = ImportAliases(context.nodes)
        external = PythonExternalTypes.for_context(context)
        boundary = context.require_boundary()
        findings: list[Finding] = []
        for node in context.nodes:
            if node.type in _ESCAPE_NODES:
                escapes = _escape_findings(context.source, node, aliases, external)
                if not boundary.contains(node):
                    findings.extend(escapes)
        findings.extend(self.encoding.check(context))
        return tuple(findings)


@dataclass(frozen=True)
class PythonImportRule:
    """Own Python wildcard-import policy over pure syntax evidence."""

    name: str = "builtin.imports.python"
    api_version: int = 2
    requirements: RuleRequirements = RuleRequirements()
    rule_ids: tuple[str, ...] = (WILDCARD.name,)

    def check(self, context: TreeContext) -> tuple[Finding, ...]:
        return tuple(
            _finding(context.source, node, WILDCARD.name, "Import explicit supported names")
            for node in context.nodes
            if node.type == "import_from_statement"
            and any(child.type == "wildcard_import" for child in node.named_children)
        )
