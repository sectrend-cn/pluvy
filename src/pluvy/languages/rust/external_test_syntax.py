"""External Rust test attributes layered over bare core test attributes."""

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.external_semantics.views import IndexedTestAttribute, LanguageExternalSemantics
from pluvy.languages.rust.attributes import _attribute_paths
from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.testing.contracts import TestAssertion, TestDeclaration
from pluvy.source import Language


def _matching_attributes(
    node: Node, view: LanguageExternalSemantics
) -> tuple[IndexedTestAttribute, ...]:
    matched: list[IndexedTestAttribute] = []
    for path in _attribute_paths(node):
        exact = view.test_attributes.get(path)
        if exact is not None:
            matched.append(exact)
        for suffix, entry in view.test_attribute_suffixes.items():
            if path.endswith(f"::{suffix}"):
                matched.append(entry)
    return tuple(matched)


def _has_attributes(view: LanguageExternalSemantics) -> bool:
    return bool(view.test_attributes or view.test_attribute_suffixes)


def _external_declaration(
    node: Node, view: LanguageExternalSemantics
) -> tuple[TestDeclaration, tuple[IndexedTestAttribute, ...]] | None:
    name = field(node, "name")
    if name is None:
        return None
    matched = _matching_attributes(node, view)
    if not matched:
        return None
    return TestDeclaration(node, node_text(name)), matched


def _record_matches(context: TreeContext, matched: tuple[IndexedTestAttribute, ...]) -> None:
    for entry in matched:
        if entry.key is not None:
            context.record_external_semantic_match(entry.key)


class RustExternalTestSyntax:
    """Recognize Rust test functions declared by external attribute paths."""

    def declarations(
        self, context: TreeContext, core: tuple[TestDeclaration, ...]
    ) -> tuple[TestDeclaration, ...]:
        view = context.require_external_semantics().for_language(Language.RUST)
        if not _has_attributes(view):
            return core
        core_nodes = {declaration.node.id for declaration in core}
        declarations: list[TestDeclaration] = []
        for node in walk(context.root):
            if node.type != "function_item":
                continue
            found = _external_declaration(node, view)
            if found is None:
                continue
            declaration, matched = found
            if node.id not in core_nodes:
                declarations.append(declaration)
            _record_matches(context, matched)
        return tuple(
            sorted((*declarations, *core), key=lambda declaration: declaration.node.start_byte)
        )

    def assertions(
        self, context: TreeContext, declaration: TestDeclaration
    ) -> tuple[TestAssertion, ...]:
        _ = (context, declaration)
        return ()
