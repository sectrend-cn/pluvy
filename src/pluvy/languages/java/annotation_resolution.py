"""Canonical Java annotation name evidence from imports and enclosing type scopes."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.languages.java.syntax import _qualified_name
from pluvy.parsing.treesitter import field, node_text, spelling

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
_LOCAL_TYPE_DECLARATIONS = frozenset(
    {
        "class_declaration",
        "interface_declaration",
        "enum_declaration",
        "record_declaration",
    }
)
_BLOCK_BODIES = frozenset({"block", "constructor_body"})
_FIELD_DECLARATIONS = frozenset({"field_declaration", "constant_declaration"})
_PARAMETER_OWNERS = frozenset(
    {
        "method_declaration",
        "constructor_declaration",
        "lambda_expression",
        "record_declaration",
    }
)
_ANNOTATIONS = frozenset({"annotation", "marker_annotation"})
_COMMENTS = frozenset({"line_comment", "block_comment"})
_CONDITION_PATTERN_SCOPES = {
    "if_statement": ("condition", ("consequence",)),
    "while_statement": ("condition", ("body",)),
    "ternary_expression": ("condition", ("consequence",)),
    "for_statement": ("condition", ("body", "update")),
}
_SWITCH_PATTERN_SCOPES = frozenset({"switch_rule", "switch_block_statement_group"})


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


def _within(span: Node | None, node: Node) -> bool:
    return span is not None and span.start_byte <= node.start_byte < span.end_byte


def _is_logical_and(expression: Node) -> bool:
    operator = field(expression, "operator")
    return operator is not None and node_text(operator) == "&&"


def _sole_expression(parenthesized: Node) -> Node | None:
    return next(
        (child for child in parenthesized.named_children if child.type not in _COMMENTS),
        None,
    )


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

    def shadowed_by_visible_declaration(self, node: Node, simple: str) -> bool:
        """Report a lexical declaration visible at the node shadowing the simple name."""
        current = node.parent
        while current is not None:
            if self._declares_visible(current, node, simple) or self._declares_pattern_binding(
                current, node, simple
            ):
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

    def _declares_visible(self, ancestor: Node, node: Node, simple: str) -> bool:
        kind = ancestor.type
        if kind in _BLOCK_BODIES:
            return self._declares_block_local(ancestor, simple, node.start_byte)
        if kind == "enum_body":
            return self._declares_enum_body(ancestor, simple)
        if kind in _TYPE_BODIES:
            return self._declares_field(ancestor, simple)
        if kind in _PARAMETER_OWNERS:
            return self._declares_parameters(ancestor, simple)
        if kind == "catch_clause":
            return self._declares_catch_parameter(ancestor, simple)
        if kind == "enhanced_for_statement":
            return self._declares_enhanced_for(ancestor, simple, node)
        if kind == "for_statement":
            return self._declares_for_variable(ancestor, simple, node.start_byte)
        if kind == "try_with_resources_statement":
            return self._declares_resource(ancestor, simple, node.start_byte)
        if kind == "switch_block":
            return self._declares_switch_block(ancestor, simple, node.start_byte)
        return False

    def _declares_pattern_binding(self, ancestor: Node, node: Node, simple: str) -> bool:
        kind = ancestor.type
        scope = _CONDITION_PATTERN_SCOPES.get(kind)
        if scope is not None:
            condition, regions = scope
            return self._within_condition_scope(
                ancestor, node, regions
            ) and simple in self._pattern_bindings(field(ancestor, condition))
        if kind == "binary_expression":
            return (
                _is_logical_and(ancestor)
                and _within(field(ancestor, "right"), node)
                and simple in self._pattern_bindings(field(ancestor, "left"))
            )
        if kind in _SWITCH_PATTERN_SCOPES:
            return self._declares_switch_pattern(ancestor, node, simple)
        return False

    def _within_condition_scope(self, ancestor: Node, node: Node, regions: tuple[str, ...]) -> bool:
        return any(
            _within(span, node)
            for name in regions
            for span in ancestor.children_by_field_name(name)
        )

    def _pattern_bindings(self, expression: Node | None) -> frozenset[str]:
        if expression is None:
            return frozenset[str]()
        if expression.type == "parenthesized_expression":
            return self._pattern_bindings(_sole_expression(expression))
        if expression.type == "instanceof_expression":
            name = field(expression, "name")
            return frozenset[str]() if name is None else frozenset({node_text(name)})
        if expression.type == "binary_expression" and _is_logical_and(expression):
            return self._pattern_bindings(field(expression, "left")) | self._pattern_bindings(
                field(expression, "right")
            )
        return frozenset[str]()

    def _declares_switch_pattern(self, ancestor: Node, node: Node, simple: str) -> bool:
        label = next(
            (child for child in ancestor.named_children if child.type == "switch_label"),
            None,
        )
        if label is None:
            return False
        pattern = self._switch_label_pattern(label)
        if (
            pattern is not None
            and pattern.end_byte <= node.start_byte
            and self._label_binding(pattern, simple)
        ):
            return True
        if label.end_byte <= node.start_byte:
            return simple in self._pattern_bindings(self._guard_expression(label))
        return False

    def _switch_label_pattern(self, label: Node) -> Node | None:
        return next(
            (child for child in label.named_children if child.type == "pattern"),
            None,
        )

    def _guard_expression(self, label: Node) -> Node | None:
        guard = next(
            (child for child in label.named_children if child.type == "guard"),
            None,
        )
        return None if guard is None else _sole_expression(guard)

    def _label_binding(self, pattern: Node, simple: str) -> bool:
        type_pattern = next(
            (child for child in pattern.named_children if child.type == "type_pattern"),
            None,
        )
        if type_pattern is None:
            return False
        return any(
            child.type == "identifier" and node_text(child) == simple
            for child in type_pattern.named_children
        )

    def _declares_block_local(self, block: Node, simple: str, start: int) -> bool:
        for child in block.named_children:
            if child.type == "local_variable_declaration" and self._declares_variable(
                child, simple, start
            ):
                return True
            if child.type in _LOCAL_TYPE_DECLARATIONS and self._declares_name(child, simple, start):
                return True
        return False

    def _declares_field(self, body: Node, simple: str) -> bool:
        return any(
            child.type in _FIELD_DECLARATIONS and self._declares_variable(child, simple)
            for child in body.named_children
        )

    def _declares_enum_body(self, body: Node, simple: str) -> bool:
        if self._declares_field(body, simple):
            return True
        for child in body.named_children:
            if child.type == "enum_constant" and self._declares_name(child, simple):
                return True
            if child.type == "enum_body_declarations" and self._declares_field(child, simple):
                return True
        return False

    def _declares_enhanced_for(self, statement: Node, simple: str, receiver: Node) -> bool:
        body = field(statement, "body")
        return (
            body is not None
            and body.start_byte <= receiver.start_byte < body.end_byte
            and self._declares_name(statement, simple)
        )

    def _declares_switch_block(self, block: Node, simple: str, start: int) -> bool:
        for group in block.named_children:
            if group.type != "switch_block_statement_group":
                continue
            for child in group.named_children:
                if child.type == "local_variable_declaration" and self._declares_variable(
                    child, simple, start
                ):
                    return True
                if (
                    child.type in _LOCAL_TYPE_DECLARATIONS
                    and group.start_byte <= start < group.end_byte
                    and self._declares_name(child, simple, start)
                ):
                    return True
        return False

    def _declares_parameters(self, ancestor: Node, simple: str) -> bool:
        parameters = field(ancestor, "parameters")
        if parameters is None:
            return False
        if parameters.type == "identifier":
            return node_text(parameters) == simple
        if parameters.type == "inferred_parameters":
            return any(
                child.type == "identifier" and node_text(child) == simple
                for child in parameters.named_children
            )
        return self._declares_formal_parameter(parameters, simple)

    def _declares_formal_parameter(self, parameters: Node, simple: str) -> bool:
        for child in parameters.named_children:
            if child.type == "formal_parameter" and self._declares_name(child, simple):
                return True
            if child.type == "spread_parameter" and self._declares_variable(child, simple):
                return True
        return False

    def _declares_catch_parameter(self, clause: Node, simple: str) -> bool:
        return any(
            child.type == "catch_formal_parameter" and self._declares_name(child, simple)
            for child in clause.named_children
        )

    def _declares_for_variable(self, statement: Node, simple: str, start: int) -> bool:
        init = field(statement, "init")
        return (
            init is not None
            and init.type == "local_variable_declaration"
            and self._declares_variable(init, simple, start)
        )

    def _declares_resource(self, statement: Node, simple: str, start: int) -> bool:
        resources = field(statement, "resources")
        body = field(statement, "body")
        if resources is None or body is None:
            return False
        if not (
            resources.start_byte <= start < resources.end_byte
            or body.start_byte <= start < body.end_byte
        ):
            return False
        return any(
            child.type == "resource" and self._declares_name(child, simple, start)
            for child in resources.named_children
        )

    def _declares_variable(self, container: Node, simple: str, before: int | None = None) -> bool:
        return any(
            child.type == "variable_declarator" and self._declares_name(child, simple, before)
            for child in container.named_children
        )

    def _declares_name(self, node: Node, simple: str, before: int | None = None) -> bool:
        name = field(node, "name")
        return (
            name is not None
            and (before is None or name.end_byte <= before)
            and node_text(name) == simple
        )
