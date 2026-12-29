"""External JavaScript, TypeScript and TSX test declarations and matchers."""

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.external_semantics.views import (
    IndexedExpectationApi,
    LanguageExternalSemantics,
)
from pluvy.languages.javascript.test_syntax import (
    _arguments,
    _callback,
    _callee,
    _chain_has_not,
    _mirrored,
    _unwrapped,
)
from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.testing.contracts import TestAssertion, TestDeclaration


def _name(argument: Node) -> str:
    if argument.type == "string":
        fragments = [
            node_text(child) for child in argument.named_children if child.type == "string_fragment"
        ]
        return "".join(fragments)
    return " ".join(node_text(argument).split())[:80]


def _test_name(call: Node, callback: Node) -> str:
    for argument in _arguments(call):
        if _unwrapped(argument) != callback:
            return _name(argument)
    return "unnamed test"


def _expectation_call(
    function: Node, view: LanguageExternalSemantics
) -> IndexedExpectationApi | None:
    current = function
    while current.type == "member_expression":
        owner = field(current, "object")
        if owner is None:
            return None
        current = owner
    callee = _callee(current) if current.type == "call_expression" else None
    if callee is None or callee.type != "identifier":
        return None
    return view.expectation_apis.get(node_text(callee))


def _equality_mirrored(call: Node, function: Node, factory: str) -> bool:
    receiver = field(function, "object")
    if receiver is None or receiver.type != "call_expression":
        return False
    callee = _callee(receiver)
    expected = _arguments(receiver)
    actual = _arguments(call)
    return (
        callee is not None
        and callee.type == "identifier"
        and node_text(callee) == factory
        and len(expected) == 1
        and len(actual) == 1
        and _mirrored(expected[0], actual[0])
    )


def _matcher_assertion(
    context: TreeContext,
    call: Node,
    function: Node,
    entry: IndexedExpectationApi,
) -> TestAssertion:
    api = entry.declaration
    property_name = field(function, "property")
    matcher = node_text(property_name) if property_name is not None else ""
    inverted = _chain_has_not(function)
    always_true = (matcher in api.always_true_matchers and not inverted) or (
        matcher in api.negated_throw_matchers and inverted and not _arguments(call)
    )
    if entry.key is not None:
        context.record_external_semantic_match(entry.key)
    return TestAssertion(
        call,
        "matcher",
        always_true=always_true,
        mirrored=matcher in api.equality_matchers
        and _equality_mirrored(call, function, api.factory),
        snapshot=matcher in api.snapshot_matchers,
    )


def _classification(
    context: TreeContext, call: Node, view: LanguageExternalSemantics
) -> TestAssertion | None:
    function = _callee(call)
    if function is None or function.type != "member_expression":
        return None
    matched = _expectation_call(function, view)
    if matched is None:
        return None
    return _matcher_assertion(context, call, function, matched)


class JavaScriptExternalTestSyntax:
    """Interpret externally declared JS/TS/TSX test calls and expectation matchers."""

    def declarations(
        self, context: TreeContext, core: tuple[TestDeclaration, ...]
    ) -> tuple[TestDeclaration, ...]:
        view = context.require_external_semantics().for_language(context.source.language)
        if not view.test_call_declarations:
            return core
        declarations: list[TestDeclaration] = []
        for node in walk(context.root):
            if node.type != "call_expression":
                continue
            function = _callee(node)
            if function is None or function.type != "identifier":
                continue
            entry = view.test_call_declarations.get(node_text(function))
            if entry is None:
                continue
            callback = _callback(node)
            if callback is None:
                continue
            declarations.append(TestDeclaration(node, _test_name(node, callback)))
            if entry.key is not None:
                context.record_external_semantic_match(entry.key)
        return (*declarations, *core)

    def assertions(
        self, context: TreeContext, declaration: TestDeclaration
    ) -> tuple[TestAssertion, ...]:
        view = context.require_external_semantics().for_language(context.source.language)
        if not view.expectation_apis:
            return ()
        callback = _callback(declaration.node)
        body = field(callback, "body") if callback is not None else None
        if body is None:
            return ()
        return tuple(
            assertion
            for node in walk(body)
            if node.type == "call_expression"
            for assertion in (_classification(context, node, view),)
            if assertion is not None
        )
