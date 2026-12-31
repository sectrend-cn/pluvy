"""External Python test decorator exclusions and raises assertions."""

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.external_semantics.views import (
    IndexedRaisesApi,
    IndexedTestDecoratorExclusion,
    LanguageExternalSemantics,
)
from pluvy.languages.python.test_syntax import _callee_name, _operands, _unwrapped
from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.testing.contracts import TestAssertion, TestDeclaration
from pluvy.source import Language


def _decorator_name(decorator: Node) -> str:
    expressions = _operands(decorator)
    if not expressions:
        return ""
    expression = _unwrapped(expressions[0])
    while expression.type == "call":
        function = field(expression, "function")
        if function is None:
            return ""
        expression = _unwrapped(function)
    if expression.type == "attribute":
        attribute = field(expression, "attribute")
        return node_text(attribute) if attribute is not None else ""
    return node_text(expression) if expression.type == "identifier" else ""


def _decorator_exclusions(
    node: Node, view: LanguageExternalSemantics
) -> tuple[IndexedTestDecoratorExclusion, ...]:
    parent = node.parent
    if parent is None or parent.type != "decorated_definition":
        return ()
    matched: list[IndexedTestDecoratorExclusion] = []
    for child in parent.named_children:
        if child.type != "decorator":
            continue
        entry = view.test_decorator_exclusions.get(_decorator_name(child))
        if entry is not None:
            matched.append(entry)
    return tuple(matched)


def _raises_entry(node: Node, view: LanguageExternalSemantics) -> IndexedRaisesApi | None:
    return view.raises_apis.get(_callee_name(node))


class PythonExternalTestSyntax:
    """Apply externally declared Python fixture exclusions and raises families."""

    def declarations(
        self, context: TreeContext, core: tuple[TestDeclaration, ...]
    ) -> tuple[TestDeclaration, ...]:
        view = context.require_external_semantics().for_language(Language.PYTHON)
        if not view.test_decorator_exclusions:
            return core
        kept: list[TestDeclaration] = []
        for declaration in core:
            excluded = _decorator_exclusions(declaration.node, view)
            if not excluded:
                kept.append(declaration)
                continue
            for entry in excluded:
                if entry.key is not None:
                    context.record_external_semantic_match(entry.key)
        return tuple(kept)

    def assertions(
        self, context: TreeContext, declaration: TestDeclaration
    ) -> tuple[TestAssertion, ...]:
        view = context.require_external_semantics().for_language(Language.PYTHON)
        if not view.raises_apis:
            return ()
        body = field(declaration.node, "body")
        if body is None:
            return ()
        assertions: list[TestAssertion] = []
        for node in walk(body):
            if node.type != "call":
                continue
            entry = _raises_entry(node, view)
            if entry is None:
                continue
            assertions.append(TestAssertion(node, "raises"))
            if entry.key is not None:
                context.record_external_semantic_match(entry.key)
        return tuple(assertions)
