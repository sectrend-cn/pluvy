"""Resolve declared Java test annotations and assertion APIs over core syntax."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.external_semantics.views import (
    IndexedAssertionApi,
    IndexedTestAnnotation,
    LanguageExternalSemantics,
)
from pluvy.languages.java.annotation_resolution import JavaAnnotationResolution
from pluvy.languages.java.overload_evidence import JavaOverloadEvidence
from pluvy.languages.java.test_syntax import (
    _ASSERTION_PREFIX,
    _EQUALITY_ASSERTIONS,
    _IDENTITY_ASSERTIONS,
    _arguments,
    _call_name,
    _equality_mirrored,
    _identity_mirrored,
    _unwrapped,
)
from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.testing.contracts import TestAssertion, TestDeclaration
from pluvy.source import Language

_ANONYMOUS_SUPERCLASS = "<anonymous>"
_TYPE_BODIES = frozenset({"class_body", "interface_body", "enum_body_declarations"})


def _superclass_fqn(enclosing: Node, resolution: JavaAnnotationResolution) -> str | None:
    superclass = field(enclosing, "superclass")
    if superclass is None:
        return None
    children = superclass.named_children
    if len(children) != 1:
        return node_text(superclass)
    parent = children[0]
    text = node_text(parent)
    if parent.type == "type_identifier":
        if resolution.shadowed_by_member_type(parent, text) or resolution.declares_top_level_type(
            text
        ):
            return text
        return resolution.imports.type_imports.get(text, text)
    return text


def _class_chain(call: Node) -> tuple[Node | None, ...]:
    """List enclosing class declarations from nearest to outermost; None marks anonymous bodies."""
    frames: list[Node | None] = []
    current = call.parent
    while current is not None:
        if current.type == "class_declaration":
            frames.append(current)
        elif current.type == "class_body" and current.parent is not None:
            if current.parent.type == "object_creation_expression":
                frames.append(None)
        current = current.parent
    return tuple(frames)


def _mirrored_call(call: Node, position: Literal["first", "last"], identity: bool) -> bool:
    arguments = _arguments(call)
    if position == "last":
        left, right, message = arguments[0], arguments[1], arguments[2]
    else:
        message, left, right = arguments[0], arguments[1], arguments[2]
    if _unwrapped(message).type != "string_literal":
        return False
    if identity:
        return _identity_mirrored(left, right)
    return _equality_mirrored(left, right)


def _declaring_bodies(call: Node) -> tuple[Node, ...]:
    """List enclosing type bodies from nearest to outermost, including anonymous and local types."""
    bodies: list[Node] = []
    current = call.parent
    while current is not None:
        if current.type in _TYPE_BODIES:
            bodies.append(current)
        current = current.parent
    return tuple(bodies)


def _declared_overload(
    call: Node, name: str, resolution: JavaAnnotationResolution, bodies: tuple[Node, ...]
) -> bool:
    """Report whether the innermost enclosing type owning ``name`` declares a method that may bind.

    Java resolves a bare name within the innermost enclosing type that declares or inherits a
    member of that name, so the lookup leaves a type only when it is a plain class declaring
    neither a superclass nor a method of that name.
    """
    arguments = _arguments(call)
    for body in bodies:
        overloads = JavaOverloadEvidence.declared(name, (body,), len(arguments))
        if overloads:
            return any(overload.may_bind(arguments) for overload in overloads)
        if JavaOverloadEvidence.declares(name, body) or not _passes_outward(body, resolution):
            return False
    return False


def _passes_outward(body: Node, resolution: JavaAnnotationResolution) -> bool:
    """Report whether a bare-name lookup continues from this type body to its enclosing type."""
    parent = body.parent
    return (
        parent is not None
        and parent.type == "class_declaration"
        and _superclass_fqn(parent, resolution) is None
    )


@dataclass(frozen=True)
class _AssertionResolution:
    """Resolve one call's owner candidates against declared Java assertion APIs.

    A same-name method declared by the innermost enclosing type that owns the name displaces
    every external owner: Java resolves the simple name within that type first, so the
    declaration hides or overloads an inherited assertion and shadows a static import unless a
    literal argument proves that the call cannot bind to its parameters.
    """

    resolution: JavaAnnotationResolution
    view: LanguageExternalSemantics

    @classmethod
    def for_context(cls, context: TreeContext) -> _AssertionResolution:
        return cls(
            JavaAnnotationResolution.for_context(context),
            context.require_external_semantics().for_language(Language.JAVA),
        )

    def matches(self, call: Node) -> tuple[IndexedAssertionApi, ...]:
        candidates = self._candidates(call, _call_name(call))
        if not candidates:
            return ()
        found: dict[str, IndexedAssertionApi] = {}
        for candidate in candidates:
            indexed = self.view.assertion_apis.get(candidate)
            if indexed is None:
                return ()
            found[candidate] = indexed
        return tuple(found.values())

    def _candidates(self, call: Node, name: str) -> tuple[str, ...]:
        receiver = field(call, "object")
        if receiver is not None:
            return self._receiver_candidates(receiver, call)
        if _declared_overload(call, name, self.resolution, _declaring_bodies(call)):
            return ()
        imports = self.resolution.imports
        inherited = self._inherited_superclasses(call)
        if inherited:
            return (*imports.static_members.get(name, ()), *inherited)
        if self.resolution.shadowed_by_member_method(call, name):
            return ()
        members = imports.static_members.get(name, ())
        if members:
            return members
        return imports.static_wildcards

    def _receiver_candidates(self, receiver: Node, call: Node) -> tuple[str, ...]:
        if receiver.type == "identifier":
            simple = node_text(receiver)
            if self.resolution.shadowed_by_member_type(
                receiver, simple
            ) or self.resolution.shadowed_by_visible_declaration(receiver, simple):
                return ()
            imported = self.resolution.imports.type_imports.get(simple)
            return () if imported is None else (imported,)
        if receiver.type == "field_access":
            return (node_text(receiver),)
        if receiver.type == "this":
            return self._this_candidates(call)
        return ()

    def _this_candidates(self, call: Node) -> tuple[str, ...]:
        """Resolve a `this.` call against the nearest enclosing type only."""
        frame = next(iter(_class_chain(call)), None)
        if frame is None:
            return ()
        if _declared_overload(call, _call_name(call), self.resolution, _declaring_bodies(call)[:1]):
            return ()
        superclass = _superclass_fqn(frame, self.resolution)
        return () if superclass is None else (superclass,)

    def _inherited_superclasses(self, call: Node) -> tuple[str, ...]:
        superclasses: list[str] = []
        for frame in _class_chain(call):
            if frame is None:
                superclasses.append(_ANONYMOUS_SUPERCLASS)
                continue
            superclass = _superclass_fqn(frame, self.resolution)
            if superclass is not None:
                superclasses.append(superclass)
        return tuple(superclasses)


def _is_declared_assertion(node: Node) -> bool:
    if node.type != "method_invocation":
        return False
    name = _call_name(node)
    return (
        name.startswith(_ASSERTION_PREFIX)
        and name in _EQUALITY_ASSERTIONS
        and len(_arguments(node)) == 3
    )


class JavaExternalTestSyntax:
    """Apply declared JUnit annotations and assertion APIs to Java test syntax."""

    def declarations(
        self, context: TreeContext, core: tuple[TestDeclaration, ...]
    ) -> tuple[TestDeclaration, ...]:
        view = context.require_external_semantics().for_language(Language.JAVA)
        resolution = JavaAnnotationResolution.for_context(context)
        declarations = list(core)
        seen = {declaration.node.id for declaration in core}
        for node in walk(context.root):
            if node.type == "method_declaration":
                declaration = self._declaration(context, view, resolution, node)
                if declaration is not None and node.id not in seen:
                    seen.add(node.id)
                    declarations.append(declaration)
        return tuple(declarations)

    def assertions(
        self, context: TreeContext, declaration: TestDeclaration
    ) -> tuple[TestAssertion, ...]:
        body = field(declaration.node, "body")
        if body is None:
            return ()
        resolution = _AssertionResolution.for_context(context)
        assertions: list[TestAssertion] = []
        for node in walk(body):
            assertion = self._assertion(context, resolution, node)
            if assertion is not None:
                assertions.append(assertion)
        return tuple(assertions)

    def _declaration(
        self,
        context: TreeContext,
        view: LanguageExternalSemantics,
        resolution: JavaAnnotationResolution,
        method: Node,
    ) -> TestDeclaration | None:
        matches = tuple(
            indexed
            for annotation in resolution.annotations(method)
            for indexed in self._annotation_matches(view, resolution, annotation)
        )
        if not matches:
            return None
        for indexed in matches:
            key = indexed.key
            if key is not None:
                context.record_external_semantic_match(key)
        name = field(method, "name")
        return TestDeclaration(method, node_text(name)) if name is not None else None

    def _assertion(
        self,
        context: TreeContext,
        resolution: _AssertionResolution,
        node: Node,
    ) -> TestAssertion | None:
        if not _is_declared_assertion(node):
            return None
        matches = resolution.matches(node)
        if not matches:
            return None
        for indexed in matches:
            key = indexed.key
            if key is not None:
                context.record_external_semantic_match(key)
        positions = {indexed.declaration.message_position for indexed in matches}
        if len(positions) != 1:
            return None
        position = next(iter(positions))
        identity = _call_name(node) in _IDENTITY_ASSERTIONS
        return TestAssertion(node, "assertion", mirrored=_mirrored_call(node, position, identity))

    def _annotation_matches(
        self,
        view: LanguageExternalSemantics,
        resolution: JavaAnnotationResolution,
        annotation: Node,
    ) -> tuple[IndexedTestAnnotation, ...]:
        simple = resolution.simple(annotation)
        matches: list[IndexedTestAnnotation] = []
        named = view.test_annotation_names.get(simple)
        if named is not None:
            matches.append(named)
        matches.extend(
            indexed
            for qualified, indexed in view.test_annotations.items()
            if resolution.proves(annotation, qualified)
        )
        return tuple(matches)
