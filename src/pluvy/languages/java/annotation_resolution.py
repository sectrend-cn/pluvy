"""Canonical Java annotation name evidence from imports and enclosing type scopes."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.languages.java.syntax import _qualified_name
from pluvy.parsing.treesitter import field, spelling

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


def _terminal_name(qualified: str) -> str:
    return qualified.rsplit(".", maxsplit=1)[-1]


def _import_target(declaration: Node) -> str | None:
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
    return _qualified_name(target) if target is not None else None


@dataclass(frozen=True)
class JavaImports:
    """Summarize compilation-unit imports for annotation and assertion evidence."""

    type_imports: Mapping[str, str]
    static_members: Mapping[str, tuple[str, ...]]
    wildcard_packages: tuple[str, ...]
    static_wildcards: tuple[str, ...]

    @classmethod
    def from_context(cls, context: TreeContext) -> JavaImports:
        type_imports: dict[str, str] = {}
        static_members: dict[str, list[str]] = {}
        wildcard_packages: list[str] = []
        static_wildcards: list[str] = []
        for declaration in context.root.named_children:
            target = _import_target(declaration)
            if target is None:
                continue
            static = any(child.type == "static" for child in declaration.children)
            wildcard = any(child.type == "asterisk" for child in declaration.children)
            if wildcard:
                if static:
                    static_wildcards.append(target)
                else:
                    wildcard_packages.append(target)
                continue
            if static:
                owners = target.rpartition(".")
                if owners[1]:
                    static_members.setdefault(owners[2], []).append(owners[0])
                continue
            type_imports[_terminal_name(target)] = target
        return cls(
            type_imports=MappingProxyType(type_imports),
            static_members=MappingProxyType(
                {member: tuple(owners) for member, owners in static_members.items()}
            ),
            wildcard_packages=tuple(wildcard_packages),
            static_wildcards=tuple(static_wildcards),
        )


@dataclass(frozen=True)
class JavaAnnotationResolution:
    """Resolve Java annotation names against imports and enclosing type declarations."""

    context: TreeContext
    imports: JavaImports

    @classmethod
    def for_context(cls, context: TreeContext) -> JavaAnnotationResolution:
        return cls(context, JavaImports.from_context(context))

    def annotations(self, declaration: Node) -> tuple[Node, ...]:
        modifiers = next(
            (child for child in declaration.named_children if child.type == "modifiers"),
            None,
        )
        if modifiers is None:
            return ()
        return tuple(child for child in modifiers.named_children if child.type in _ANNOTATIONS)

    def qualified(self, node: Node) -> str:
        """Spell a qualified Java name from identifier leaves, ignoring whitespace and comments."""
        return _qualified_name(node)

    def spelled(self, annotation: Node) -> str:
        """Spell the annotation's written name or return an empty string when absent."""
        name = field(annotation, "name")
        return self.qualified(name) if name is not None else ""

    def simple(self, annotation: Node) -> str:
        """Return the final segment of the annotation's written name."""
        return _terminal_name(self.spelled(annotation))

    def proves(self, annotation: Node, qualified: str) -> bool:
        """Report whether this annotation spelling proves the qualified annotation name."""
        spelled = self.spelled(annotation)
        if not spelled:
            return False
        if spelled == qualified:
            return True
        simple = _terminal_name(qualified)
        if spelled != simple:
            return False
        return self._proves_simple(annotation, simple, qualified)

    def declares_top_level_type(self, simple: str) -> bool:
        """Report a top-level type declaration in the file matching the simple name."""
        return self._declares_type(self.context.root, simple)

    def shadowed_by_member_type(self, node: Node, simple: str) -> bool:
        """Report an enclosing member type declaration shadowing the simple name."""
        current = node.parent
        while current is not None:
            if current.type in _TYPE_BODIES and self._declares_type(current, simple):
                return True
            current = current.parent
        return False

    def shadowed_by_member_method(self, node: Node, name: str) -> bool:
        """Report an enclosing member method declaration shadowing a bare call name."""
        current = node.parent
        while current is not None:
            if current.type in _TYPE_BODIES and self._declares_method(current, name):
                return True
            current = current.parent
        return False

    def _proves_simple(self, annotation: Node, simple: str, qualified: str) -> bool:
        imported = self.imports.type_imports.get(simple)
        if imported == qualified:
            return not self.shadowed_by_member_type(annotation, simple)
        if simple in self.imports.static_members:
            return False
        if imported is not None:
            return False
        if not any(
            f"{package}.{simple}" == qualified for package in self.imports.wildcard_packages
        ):
            return False
        if self.declares_top_level_type(simple):
            return False
        return not self.shadowed_by_member_type(annotation, simple)

    def _declares_type(self, container: Node, simple: str) -> bool:
        for child in container.named_children:
            if child.type == "enum_body_declarations":
                if self._declares_type(child, simple):
                    return True
            elif child.type in _TYPE_DECLARATIONS:
                name = field(child, "name")
                if name is not None and spelling(name, self.context.source) == simple:
                    return True
        return False

    def _declares_method(self, container: Node, name: str) -> bool:
        for child in container.named_children:
            if child.type == "enum_body_declarations":
                if self._declares_method(child, name):
                    return True
            elif child.type == "method_declaration":
                declared = field(child, "name")
                if declared is not None and spelling(declared, self.context.source) == name:
                    return True
        return False
