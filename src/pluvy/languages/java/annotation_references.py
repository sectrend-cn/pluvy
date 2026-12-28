"""Resolve active Java external semantic declarations to sibling method references."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.external_semantics.selection import IndexedSiblingMethodReference
from pluvy.languages.java.syntax import _qualified_name
from pluvy.parsing.treesitter import field, spelling
from pluvy.source import Language

_TYPE_DECLARATIONS = frozenset(
    {
        "class_declaration",
        "interface_declaration",
        "enum_declaration",
        "record_declaration",
        "annotation_type_declaration",
    }
)
_TYPE_BODIES = frozenset(
    {
        "class_body",
        "interface_body",
        "enum_body",
        "enum_body_declarations",
        "annotation_type_body",
    }
)
_ANNOTATIONS = frozenset({"annotation", "marker_annotation"})


class _JavaImport(NamedTuple):
    """Carry one parsed import target with its wildcard and static flags."""

    target: str
    wildcard: bool
    is_static: bool


@dataclass(frozen=True)
class _ImportIndex:
    """Summarize compilation-unit imports used to prove simple annotation names."""

    single_types: frozenset[str]
    static_singles: frozenset[str]
    wildcards: frozenset[str]

    @classmethod
    def from_context(cls, context: TreeContext) -> _ImportIndex:
        single_types: set[str] = set()
        static_singles: set[str] = set()
        wildcards: set[str] = set()
        for declaration in context.root.named_children:
            imported = _parse_import(declaration)
            if imported is None:
                continue
            if imported.is_static:
                if not imported.wildcard:
                    static_singles.add(_simple_name(imported.target))
            elif imported.wildcard:
                wildcards.add(imported.target)
            else:
                single_types.add(imported.target)
        return cls(
            single_types=frozenset(single_types),
            static_singles=frozenset(static_singles),
            wildcards=frozenset(wildcards),
        )

    def imports_single_type(self, qualified: str) -> bool:
        """Report a non-static single-type import of the exact annotation."""
        return qualified in self.single_types

    def imports_other_single_type(self, simple: str, qualified: str) -> bool:
        """Report a single-type import binding the simple name to another type."""
        return any(
            _simple_name(target) == simple and target != qualified for target in self.single_types
        )

    def imports_wildcard_for(self, simple: str, qualified: str) -> bool:
        """Report a wildcard import whose package exposes the exact annotation."""
        return any(f"{package}.{simple}" == qualified for package in self.wildcards)


class _ReferenceTable:
    """Resolve annotations in one method container against active declarations."""

    def __init__(self, parent: Node, context: TreeContext) -> None:
        self._parent = parent
        self._context = context
        self._imports = _ImportIndex.from_context(context)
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
            for annotation in _method_annotations(sibling)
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
        name = field(annotation, "name")
        if name is None:
            return False
        spelled = _qualified_name(name)
        if spelled == qualified:
            return True
        simple = _simple_name(qualified)
        if spelled != simple:
            return False
        return self._proves_simple(simple, qualified)

    def _proves_simple(self, simple: str, qualified: str) -> bool:
        if self._imports.imports_single_type(qualified):
            return not self._shadowed_by_member_type(simple)
        if simple in self._imports.static_singles:
            return False
        if self._imports.imports_other_single_type(simple, qualified):
            return False
        if not self._imports.imports_wildcard_for(simple, qualified):
            return False
        return self._wildcard_unshadowed(simple)

    def _wildcard_unshadowed(self, simple: str) -> bool:
        if _declares_type_in(self._context.root, simple, self._context):
            return False
        return not self._shadowed_by_member_type(simple)

    def _shadowed_by_member_type(self, simple: str) -> bool:
        current: Node | None = self._parent
        while current is not None:
            if current.type in _TYPE_BODIES and _declares_type_in(current, simple, self._context):
                return True
            current = current.parent
        return False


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


def _parse_import(declaration: Node) -> _JavaImport | None:
    if declaration.type != "import_declaration":
        return None
    target = next(
        (
            child
            for child in declaration.named_children
            if child.type in {"identifier", "scoped_identifier"}
        ),
        None,
    )
    if target is None:
        return None
    child_types = {child.type for child in declaration.children}
    return _JavaImport(
        target=_qualified_name(target),
        wildcard="asterisk" in child_types,
        is_static="static" in child_types,
    )


def _simple_name(qualified: str) -> str:
    return qualified.rsplit(".", 1)[-1]


def _method_annotations(method: Node) -> tuple[Node, ...]:
    modifiers = next(
        (child for child in method.named_children if child.type == "modifiers"),
        None,
    )
    if modifiers is None:
        return ()
    return tuple(child for child in modifiers.named_children if child.type in _ANNOTATIONS)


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


def _declares_type_in(container: Node, simple: str, context: TreeContext) -> bool:
    for child in container.named_children:
        if child.type == "enum_body_declarations":
            if _declares_type_in(child, simple, context):
                return True
        elif child.type in _TYPE_DECLARATIONS:
            name = field(child, "name")
            if name is not None and spelling(name, context.source) == simple:
                return True
    return False


def _record_reference(reference: IndexedSiblingMethodReference, context: TreeContext) -> None:
    key = reference.key
    if key is not None:
        context.record_external_semantic_match(key)
