"""Resolve active Java external semantic declarations to sibling method references."""

from __future__ import annotations

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.external_semantics.selection import IndexedSiblingMethodReference
from pluvy.languages.java.annotation_resolution import JavaAnnotationResolution
from pluvy.parsing.treesitter import field, spelling
from pluvy.source import Language


class _ReferenceTable:
    """Resolve annotations in one method container against active declarations."""

    def __init__(self, parent: Node, context: TreeContext) -> None:
        self._parent = parent
        self._context = context
        self._resolution = JavaAnnotationResolution.for_context(context)
        self._methods_by_name = _declared_methods(parent, context)
        self._references: dict[str, list[IndexedSiblingMethodReference]] = {}

    def build(self) -> dict[str, tuple[IndexedSiblingMethodReference, ...]]:
        annotations = self._annotations()
        if not annotations:
            return {}
        view = self._context.require_external_semantics().for_language(Language.JAVA)
        for method, annotation in annotations:
            self._collect(method, annotation, view.sibling_method_references)
        return {name: tuple(dict.fromkeys(items)) for name, items in self._references.items()}

    def _annotations(self) -> tuple[tuple[Node, Node], ...]:
        return tuple(
            (sibling, annotation)
            for sibling in self._parent.named_children
            if sibling.type == "method_declaration"
            for annotation in self._resolution.annotations(sibling)
        )

    def _collect(
        self,
        method: Node,
        annotation: Node,
        declarations: tuple[IndexedSiblingMethodReference, ...],
    ) -> None:
        for reference in declarations:
            names = tuple(
                name
                for name in self._names(annotation, method, reference)
                if self._has_sibling(name, method)
            )
            if not names:
                continue
            for name in names:
                self._references.setdefault(name, []).append(reference)

    def _has_sibling(self, name: str, method: Node) -> bool:
        return any(declaration != method for declaration in self._methods_by_name.get(name, ()))

    def _names(
        self,
        annotation: Node,
        method: Node,
        reference: IndexedSiblingMethodReference,
    ) -> tuple[str, ...]:
        declaration = reference.declaration
        if not self._proves(annotation, declaration.annotation):
            return ()
        values = _annotation_arguments(annotation)
        if not values:
            if not declaration.default_to_annotated_name:
                return ()
            declared = field(method, "name")
            return (spelling(declared, self._context.source),) if declared is not None else ()
        names: list[str] = []
        for value in values:
            names.extend(_argument_names(value, declaration.argument, self._context))
        return tuple(dict.fromkeys(names))

    def _proves(self, annotation: Node, qualified: str) -> bool:
        return self._resolution.proves(annotation, qualified)


class JavaAnnotationReferences:
    """Map sibling method names to declarations proven by their annotations."""

    def __init__(self) -> None:
        self._referenced_methods: dict[
            tuple[int, int], dict[str, tuple[IndexedSiblingMethodReference, ...]]
        ] = {}

    def for_session(self) -> JavaAnnotationReferences:
        """Return an independent adapter with an empty session reference cache."""
        return JavaAnnotationReferences()

    def observe(self, method: Node, context: TreeContext) -> None:
        """Build the container table once, recording resolved declaration matches."""
        parent = method.parent
        if parent is not None:
            references = self._container_references(parent, context)
            if not references:
                return

    def is_referenced(self, method: Node, name: str, context: TreeContext) -> bool:
        """Report whether sibling annotations reference the method name."""
        parent = method.parent
        if parent is None:
            return False
        return bool(self._container_references(parent, context).get(name))

    def _container_references(
        self, parent: Node, context: TreeContext
    ) -> dict[str, tuple[IndexedSiblingMethodReference, ...]]:
        key = context.root.id, parent.id
        references = self._referenced_methods.get(key)
        if references is None:
            references = _ReferenceTable(parent, context).build()
            for reference in dict.fromkeys(
                reference for items in references.values() for reference in items
            ):
                _record_reference(reference, context)
            self._referenced_methods[key] = references
        return references


def _annotation_arguments(annotation: Node) -> tuple[Node, ...]:
    arguments = field(annotation, "arguments")
    if arguments is None:
        return ()
    return tuple(
        child
        for child in arguments.named_children
        if child.type not in {"line_comment", "block_comment"}
    )


def _declared_methods(parent: Node, context: TreeContext) -> dict[str, tuple[Node, ...]]:
    declarations: dict[str, list[Node]] = {}
    for sibling in parent.named_children:
        if sibling.type != "method_declaration":
            continue
        declared = field(sibling, "name")
        if declared is not None:
            name = spelling(declared, context.source)
            declarations.setdefault(name, []).append(sibling)
    return {name: tuple(nodes) for name, nodes in declarations.items()}


def _argument_names(value: Node, argument: str, context: TreeContext) -> tuple[str, ...]:
    if value.type == "element_value_pair":
        key = field(value, "key")
        selected = field(value, "value")
        if key is None or selected is None:
            return ()
        if spelling(key, context.source) != argument:
            return ()
        return _value_names(selected, context)
    if argument != "value":
        return ()
    return _value_names(value, context)


def _value_names(value: Node, context: TreeContext) -> tuple[str, ...]:
    if value.type == "string_literal":
        return _literal_names((value,), context)
    if value.type == "element_value_array_initializer":
        literals = tuple(child for child in value.named_children if child.type == "string_literal")
        return _literal_names(literals, context)
    return ()


def _literal_names(literals: tuple[Node, ...], context: TreeContext) -> tuple[str, ...]:
    names: list[str] = []
    for literal in literals:
        children = literal.named_children
        if len(children) != 1 or children[0].type != "string_fragment":
            continue
        name = spelling(children[0], context.source)
        if "#" not in name:
            names.append(name)
    return tuple(names)


def _record_reference(reference: IndexedSiblingMethodReference, context: TreeContext) -> None:
    key = reference.key
    if key is not None:
        context.record_external_semantic_match(key)
