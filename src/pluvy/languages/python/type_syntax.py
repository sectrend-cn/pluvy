"""Python qualified names, import aliases and expression-use syntax."""

from collections.abc import Mapping
from dataclasses import dataclass

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.external_semantics.declarations import ExternalDeclaration
from pluvy.external_semantics.selection import IndexedDeclaration, LanguageExternalSemantics
from pluvy.parsing.treesitter import field

_LOCAL = "<local>"
_NON_EXPRESSION = frozenset({"comment", "line_continuation"})


def _text(node: Node) -> str:
    content = node.text
    if content is None:
        raise ValueError("Python syntax evidence requires retained source text")
    return content.decode("utf-8")


def _expression_children(node: Node) -> tuple[Node, ...]:
    return tuple(child for child in node.named_children if child.type not in _NON_EXPRESSION)


def _expression(node: Node) -> Node:
    while node.type in {"type", "parenthesized_expression"}:
        children = _expression_children(node)
        if len(children) != 1:
            break
        node = children[0]
    return node


def _name(node: Node, aliases: Mapping[str, str]) -> str:
    node = _expression(node)
    if node.type in {"identifier", "dotted_name"}:
        name = _text(node)
        return aliases.get(name, name)
    receiver, member = field(node, "object"), field(node, "attribute")
    if node.type == "attribute" and receiver is not None and member is not None:
        resolved = _name(receiver, aliases)
        if resolved == _LOCAL:
            return _LOCAL
        return f"{resolved}.{_text(member)}"
    return ""


def _expression_name(node: Node) -> bool:
    parent = node.parent
    if parent is None:
        return False
    if parent.type in {
        "dotted_name",
        "aliased_import",
        "import_statement",
        "import_from_statement",
        "parameters",
        "list_splat_pattern",
        "dictionary_splat_pattern",
    }:
        return False
    if (
        parent.type
        in {
            "function_definition",
            "class_definition",
            "default_parameter",
            "typed_default_parameter",
            "keyword_argument",
        }
        and field(parent, "name") == node
    ):
        return False
    if parent.type == "typed_parameter" and field(parent, "type") != node:
        return False
    return field(parent, "attribute") != node


@dataclass(frozen=True)
class PythonExternalTypes:
    """Match external erased annotations and type assertions with liveness evidence."""

    semantics: LanguageExternalSemantics
    context: TreeContext

    @classmethod
    def for_context(cls, context: TreeContext) -> "PythonExternalTypes":
        return cls(
            context.require_external_semantics().for_language(context.source.language), context
        )

    def annotation(self, qualified: str, terminal: str | None) -> bool:
        """Report an erased type named by an annotation expression."""
        matched = False
        entries = (
            self.semantics.erased_types.get(qualified),
            self.semantics.erased_type_names.get(terminal) if terminal is not None else None,
        )
        for entry in entries:
            if entry is not None:
                matched = self._matched(entry) or matched
        return matched

    def reference(self, qualified: str) -> bool:
        """Report an erased type named by a qualified expression reference."""
        return self._matched(self.semantics.erased_types.get(qualified))

    def assertion(self, qualified: str) -> bool:
        """Report a third-party type assertion API."""
        return self._matched(self.semantics.type_assertion_apis.get(qualified))

    def _matched[DeclarationT: ExternalDeclaration](
        self, entry: IndexedDeclaration[DeclarationT] | None
    ) -> bool:
        if entry is None:
            return False
        if entry.key is not None:
            self.context.record_external_semantic_match(entry.key)
        return True
