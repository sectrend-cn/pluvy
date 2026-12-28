"""Python-specific metrics and dependency interpretation."""

import posixpath

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.analysis.requirements import RuleRequirements
from pluvy.architecture.models import Import
from pluvy.languages.comments import GrammarComments
from pluvy.languages.metric_syntax import GrammarMetrics
from pluvy.languages.python.import_aliases import ImportAliases
from pluvy.languages.python.type_syntax import _expression_name, _name
from pluvy.parsing.treesitter import field, node_text, spelling
from pluvy.source import Source


def _dotted_name(node: Node) -> str:
    """Spell a Python dotted or relative name from its identifier and prefix nodes."""
    if node.type == "identifier":
        return node_text(node)
    if node.type == "relative_import":
        prefix = _first_child(node, "import_prefix")
        level = sum(child.type == "." for child in prefix.children) if prefix is not None else 0
        dotted = _first_child(node, "dotted_name")
        suffix = _dotted_name(dotted) if dotted is not None else ""
        return "." * level + suffix
    return ".".join(node_text(child) for child in node.named_children if child.type == "identifier")


def _docstring_scope(node: Node) -> bool:
    if node.type == "module":
        return True
    return (
        node.type == "block"
        and node.parent is not None
        and node.parent.type in {"function_definition", "class_definition"}
    )


def _docstring(node: Node) -> bool:
    if node.type != "expression_statement":
        return False
    parent = node.parent
    if parent is None or not _docstring_scope(parent):
        return False
    statements = [child for child in parent.named_children if child.type != "comment"]
    return bool(
        statements
        and statements[0] == node
        and node.named_children
        and node.named_children[0].type in {"string", "concatenated_string"}
    )


def _first_child(node: Node, kind: str) -> Node | None:
    for child in node.named_children:
        if child.type == kind:
            return child
    return None


def _wildcard_pattern(pattern: Node, source: Source) -> bool:
    if spelling(pattern, source) == "_":
        return True
    if pattern.named_child_count != 1:
        return False
    alias = pattern.named_children[0]
    if alias.type != "as_pattern":
        return False
    target = _first_child(alias, "case_pattern")
    return target is not None and spelling(target, source) == "_"


def _default_case(node: Node, source: Source) -> bool:
    if field(node, "guard") is not None or any(child.type == "," for child in node.children):
        return False
    patterns = [child for child in node.named_children if child.type == "case_pattern"]
    return len(patterns) == 1 and _wildcard_pattern(patterns[0], source)


def _parameter_name(node: Node, source: Source) -> str:
    """Read the declared name of a Python parameter node."""
    if node.type == "typed_parameter":
        declared = next(
            (child for child in node.named_children if child.type == "identifier"), node
        )
        return spelling(declared, source)
    if node.type == "typed_default_parameter":
        return spelling(field(node, "name") or node, source)
    return spelling(node, source)


class PythonMetrics(GrammarMetrics):
    """Exclude docstrings and implicit Python receivers."""

    def is_docstring(self, node: Node) -> bool:
        return _docstring(node)

    def parameter_count(self, node: Node, source: Source) -> int:
        return int(_parameter_name(node, source) not in {"self", "cls"})

    def decisions(self, node: Node, source: Source) -> int:
        if node.type == "case_clause" and _default_case(node, source):
            return 0
        return super().decisions(node, source)


class PythonImports:
    """Resolve Python module and member imports from the original recovered tree."""

    def extract(self, context: TreeContext) -> tuple[Import, ...]:
        imports: list[Import] = []
        for node in context.nodes:
            names = self._modules(node, context.source)
            imports.extend(
                Import(name, node.start_point.row + 1, node.start_point.column + 1)
                for name in names
            )
        return tuple(imports)

    def _modules(self, node: Node, source: Source) -> tuple[str, ...]:
        if node.type == "import_statement":
            return tuple(self._name(child) for child in node.children_by_field_name("name"))
        if node.type != "import_from_statement":
            return ()
        module_node = field(node, "module_name")
        if module_node is None:
            return ()
        module = self._module_name(module_node, source)
        names = [self._name(child) for child in node.children_by_field_name("name")]
        if any(child.type == "wildcard_import" for child in node.named_children):
            names.append("*")
        return (module, *(f"{module}.{name}".strip(".") for name in names))

    def _module_name(self, module_node: Node, source: Source) -> str:
        raw = _dotted_name(module_node)
        level = len(raw) - len(raw.lstrip("."))
        package = posixpath.dirname(source.path).split("/")
        parts = package[: len(package) - level + 1] if level else []
        if raw.lstrip("."):
            parts.append(raw.lstrip("."))
        return ".".join(parts)

    def _name(self, node: Node) -> str:
        target = field(node, "name") if node.type == "aliased_import" else node
        return _dotted_name(target or node)


class PythonSuppressions(GrammarComments):
    """Identify aliases of typing markers that disable checking."""

    requirements = RuleRequirements(semantic_evidence=True)

    def disabled_types(self, context: TreeContext) -> tuple[Node, ...]:
        aliases = ImportAliases(context.nodes)
        return tuple(
            node
            for node in context.nodes
            if node.type in {"identifier", "attribute"}
            and _expression_name(node)
            and _name(node, aliases.visible(node))
            in {"typing.no_type_check", "typing.no_type_check_decorator"}
        )
