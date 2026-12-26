"""Java grammar interpretation for shared lexical and project usage evidence."""

import copy
from typing import Literal

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.languages.semantic_nodes import SemanticNodes
from pluvy.parsing.treesitter import field, spelling
from pluvy.semantics.model import ImportedName, Symbol

_METHOD_SOURCE = "org.junit.jupiter.params.provider.MethodSource"
_METHOD_SOURCE_PACKAGE = "org.junit.jupiter.params.provider"
_METHOD_SOURCE_BODIES = frozenset(
    {
        "class_body",
        "interface_body",
        "enum_body",
        "enum_body_declarations",
        "annotation_type_body",
    }
)
_METHOD_SOURCE_TYPES = frozenset(
    {
        "class_declaration",
        "interface_declaration",
        "enum_declaration",
        "record_declaration",
        "annotation_type_declaration",
    }
)


type _MethodSourceImportKind = Literal["explicit", "wildcard", "shadow"]


def _named_import_path(declaration: Node) -> Node | None:
    """Select the identifier path node in an import or package declaration."""
    return next(
        (
            child
            for child in declaration.named_children
            if child.type in {"identifier", "scoped_identifier"}
        ),
        None,
    )


def _dotted_name(node: Node, context: TreeContext) -> str | None:
    """Join identifier segments without comparing raw spellings that may contain trivia."""
    if node.type == "identifier":
        return spelling(node, context.source)
    if node.type != "scoped_identifier":
        return None
    scope = field(node, "scope")
    name = field(node, "name")
    if scope is None or name is None:
        return None
    prefix = _dotted_name(scope, context)
    suffix = _dotted_name(name, context)
    if prefix is None or suffix is None:
        return None
    return f"{prefix}.{suffix}"


class JavaSemanticSyntax(SemanticNodes):
    """Resolve explicit Java bindings without claiming compiler overload resolution."""

    references = frozenset({"this", "type_identifier"})
    members = frozenset({"field_access", "method_reference"})
    assignments = frozenset({"assignment_expression"})
    functions = frozenset(
        {
            "method_declaration",
            "constructor_declaration",
            "compact_constructor_declaration",
            "lambda_expression",
        }
    )
    classes = frozenset(
        {"class_declaration", "interface_declaration", "enum_declaration", "record_declaration"}
    )
    declarations = frozenset({"variable_declarator"})
    subscripts = frozenset({"array_access"})
    constructors = frozenset({"object_creation_expression"})
    annotations = frozenset(
        {
            "type_arguments",
            "import_declaration",
            "package_declaration",
            "annotation",
            "marker_annotation",
        }
    )
    blocks = frozenset({"block", "constructor_body"})
    block_scopes = frozenset({"block", "for_statement", "enhanced_for_statement", "catch_clause"})
    receiver_names = ("this",)
    no_results = frozenset({"void"})
    broad_types = frozenset({"Object", "?"})
    variadic_patterns = frozenset({"spread_parameter"})

    def __init__(self) -> None:
        self._overload_tables: dict[int, dict[int, dict[str, int]]] = {}
        self._method_source_tables: dict[int, dict[int, frozenset[str]]] = {}

    def for_session(self) -> "JavaSemanticSyntax":
        """Give each session a copy of this adapter that owns its own evidence caches."""
        session = copy.copy(self)
        object.__setattr__(session, "_overload_tables", {})
        object.__setattr__(session, "_method_source_tables", {})
        return session

    def base_receiver(self, node: Node) -> bool:
        return node.type == "super"

    def static_member(self, node: Node) -> bool:
        modifiers = next((n for n in node.named_children if n.type == "modifiers"), None)
        return modifiers is not None and any(n.type == "static" for n in modifiers.children)

    def input_container(self, node: Node, parent: Node) -> bool:
        if parent.type == "ternary_expression":
            return node in (field(parent, "consequence"), field(parent, "alternative"))
        return super().input_container(node, parent)

    def forwarded_assignment(self, node: Node) -> Node | None:
        parent = node.parent
        if parent is not None and parent.type == "variable_declarator":
            return field(parent, "name") if field(parent, "value") == node else None
        return super().forwarded_assignment(node)

    def parameters(self, node: Node) -> tuple[Node, ...]:
        parameters = field(node, "parameters")
        if parameters is None:
            return ()
        if parameters.type == "identifier":
            return (parameters,)
        return tuple(
            name
            for parameter in parameters.named_children
            if (name := self._parameter_name(parameter)) is not None
        )

    def _parameter_name(self, parameter: Node) -> Node | None:
        if parameter.type == "receiver_parameter":
            return None
        if parameter.type == "identifier":
            return parameter
        if parameter.type == "spread_parameter":
            declarator = next(
                (n for n in parameter.named_children if n.type == "variable_declarator"), None
            )
            return field(declarator, "name") if declarator is not None else None
        return field(parameter, "name")

    def function_name(self, node: Node) -> Node | None:
        return field(node, "name") if node.type == "method_declaration" else None

    def result_annotation(self, node: Node) -> Node | None:
        return field(node, "type") if node.type == "method_declaration" else None

    def field_names(self, node: Node) -> tuple[Node, ...]:
        if node.type != "variable_declarator" or node.parent is None:
            return ()
        name = field(node, "name")
        return (name,) if node.parent.type == "field_declaration" and name is not None else ()

    def annotation(self, node: Node) -> Node | None:
        if node.type == "variable_declarator" and node.parent is not None:
            return field(node.parent, "type")
        return super().annotation(node)

    def assignment(self, node: Node) -> tuple[Node | None, Node | None]:
        if node.type in {"enhanced_for_statement", "catch_formal_parameter"}:
            return field(node, "name"), None
        if node.type == "variable_declarator" and node.parent is not None:
            if node.parent.type == "spread_parameter":
                return None, None
        return super().assignment(node)

    def member_expression(self, node: Node) -> bool:
        return super().member_expression(node) or (
            node.type == "method_invocation" and field(node, "object") is not None
        )

    def member_parts(self, node: Node) -> tuple[Node | None, Node | None]:
        if node.type == "method_reference" and len(node.named_children) >= 2:
            return node.named_children[0], node.named_children[-1]
        if node.type == "method_invocation":
            return field(node, "object"), field(node, "name")
        return super().member_parts(node)

    def call(self, node: Node) -> Node | None:
        if node.type == "object_creation_expression":
            return field(node, "type")
        if node.type == "method_invocation":
            return node if field(node, "object") is not None else field(node, "name")
        return None

    def read(self, node: Node) -> bool:
        parent = node.parent
        if parent is not None and parent.type == "assignment_expression":
            if field(parent, "left") == node:
                operator = field(parent, "operator")
                return operator is not None and operator.type != "="
        return super().read(node)

    def wrapped_value(self, node: Node) -> Node | None:
        """Array access wraps its receiver in the grammar's array field."""
        if node.type == "array_access":
            return field(node, "array")
        return super().wrapped_value(node)

    def value_type_node(self, node: Node) -> Node | None:
        """Array creation spells the created element type beside its value."""
        if node.type == "array_creation_expression":
            return field(node, "type")
        return None

    def declares_local(self, node: Node) -> bool:
        parent = node.parent
        return super().declares_local(node) or (
            parent is not None
            and parent.type in {"enhanced_for_statement", "catch_formal_parameter"}
        )

    def has_result(self, symbol: Symbol) -> bool:
        method = symbol.value
        if method is None or method.parent is None:
            return super().has_result(symbol)
        siblings = method.parent.named_children
        return super().has_result(symbol) and not any(
            sibling.type == "method_declaration"
            and (name := field(sibling, "name")) is not None
            and name.text == symbol.node.text
            and (result := field(sibling, "type")) is not None
            and result.type == "void_type"
            for sibling in siblings
        )

    def inherited_types(self, node: Node) -> tuple[Node, ...]:
        return tuple(
            base.named_children[0] if base.type == "generic_type" else base
            for child in node.named_children
            if child.type in {"superclass", "super_interfaces", "extends_interfaces"}
            for group in child.named_children
            for base in (group.named_children if group.type == "type_list" else [group])
        )

    def typed_construction(self, node: Node) -> bool:
        return node.type == "object_creation_expression"

    def exported(self, node: Node, name: str, context: TreeContext) -> bool:
        if self._overload_count(node, name, context) > 1:
            return True
        modifiers = next(
            (child for child in node.named_children if child.type == "modifiers"), None
        )
        if modifiers is None:
            return True
        if any(
            child.type in {"annotation", "marker_annotation"} for child in modifiers.named_children
        ):
            return True
        if any(child.type == "private" for child in modifiers.children):
            return name in self._method_sources(node, context)
        return True

    def _method_sources(self, node: Node, context: TreeContext) -> frozenset[str]:
        """Collect factory names named by sibling JUnit @MethodSource annotations."""
        parent = node.parent
        if parent is None:
            return frozenset()
        tables = self._method_source_tables.setdefault(context.root.id, {})
        table = tables.get(parent.id)
        if table is None:
            table = tables[parent.id] = self._method_source_table(parent, context)
        return table

    def _method_source_table(self, parent: Node, context: TreeContext) -> frozenset[str]:
        imported = self._imports_method_source(context) and not self._shadowed_by_member_type(
            parent, context
        )
        names: set[str] = set()
        for sibling in parent.named_children:
            if sibling.type != "method_declaration":
                continue
            modifiers = next(
                (child for child in sibling.named_children if child.type == "modifiers"), None
            )
            if modifiers is not None:
                names.update(self._method_source_names(sibling, modifiers, imported, context))
        return frozenset(names)

    def _method_source_names(
        self, method: Node, modifiers: Node, imported: bool, context: TreeContext
    ) -> set[str]:
        names: set[str] = set()
        for child in modifiers.named_children:
            if child.type not in {"annotation", "marker_annotation"}:
                continue
            if self._references_method_source(child, imported, context):
                names.update(self._annotation_method_sources(child, method, context))
        return names

    def _imports_method_source(self, context: TreeContext) -> bool:
        wildcard = False
        shadowed = self._declares_method_source_type(context)
        for declaration in context.root.named_children:
            if declaration.type != "import_declaration":
                continue
            imported = self._method_source_import(declaration, context)
            if imported is None:
                continue
            text, kind = imported
            if kind == "explicit":
                return True
            if kind == "wildcard":
                wildcard = wildcard or text == _METHOD_SOURCE_PACKAGE
            elif kind == "shadow":
                shadowed = True
        return wildcard and not shadowed

    def _method_source_import(
        self, declaration: Node, context: TreeContext
    ) -> tuple[str, _MethodSourceImportKind] | None:
        target = _named_import_path(declaration)
        if target is None:
            return None
        text = _dotted_name(target, context)
        if text is None:
            return None
        child_types = {child.type for child in declaration.children}
        wildcard = "asterisk" in child_types
        is_static = "static" in child_types
        final = text.rsplit(".", 1)[-1]
        if is_static:
            if wildcard or final != "MethodSource":
                return None
            return text, "shadow"
        if wildcard:
            return text, "wildcard"
        if text == _METHOD_SOURCE:
            return text, "explicit"
        if final == "MethodSource":
            return text, "shadow"
        return None

    def _declares_method_source_type(self, context: TreeContext) -> bool:
        return self._declares_method_source_in(context.root, context)

    def _shadowed_by_member_type(self, body: Node, context: TreeContext) -> bool:
        current: Node | None = body
        while current is not None:
            if current.type in _METHOD_SOURCE_BODIES and self._declares_method_source_in(
                current, context
            ):
                return True
            current = current.parent
        return False

    def _declares_method_source_in(self, container: Node, context: TreeContext) -> bool:
        for child in container.named_children:
            if child.type == "enum_body_declarations":
                if self._declares_method_source_in(child, context):
                    return True
            elif (
                child.type in _METHOD_SOURCE_TYPES
                and (name := field(child, "name")) is not None
                and spelling(name, context.source) == "MethodSource"
            ):
                return True
        return False

    def _references_method_source(
        self, annotation: Node, imported: bool, context: TreeContext
    ) -> bool:
        name = field(annotation, "name")
        if name is None:
            return False
        if name.type == "scoped_identifier":
            return _dotted_name(name, context) == _METHOD_SOURCE
        return imported and spelling(name, context.source) == "MethodSource"

    def _annotation_method_sources(
        self, annotation: Node, method: Node, context: TreeContext
    ) -> frozenset[str]:
        arguments = field(annotation, "arguments")
        values = tuple(arguments.named_children) if arguments is not None else ()
        if not values:
            declared = field(method, "name")
            if declared is None:
                return frozenset()
            return frozenset({spelling(declared, context.source)})
        names: set[str] = set()
        for value in values:
            names.update(self._method_source_arguments(value, context))
        return frozenset(names)

    def _method_source_arguments(self, value: Node, context: TreeContext) -> frozenset[str]:
        if value.type == "string_literal":
            return self._literal_names((value,), context)
        if value.type == "element_value_array_initializer":
            literals = tuple(
                child for child in value.named_children if child.type == "string_literal"
            )
            return self._literal_names(literals, context)
        if value.type == "element_value_pair":
            key = field(value, "key")
            if key is None or spelling(key, context.source) != "value":
                return frozenset()
            selected = field(value, "value")
            if selected is None:
                return frozenset()
            return self._method_source_arguments(selected, context)
        return frozenset()

    def _literal_names(self, values: tuple[Node, ...], context: TreeContext) -> frozenset[str]:
        names: set[str] = set()
        for literal in values:
            children = literal.named_children
            if len(children) != 1 or children[0].type != "string_fragment":
                continue
            name = spelling(children[0], context.source)
            if "#" not in name:
                names.add(name)
        return frozenset(names)

    def _overload_count(self, node: Node, name: str, context: TreeContext) -> int:
        """Count same-named method siblings through one table per class body."""
        parent = node.parent
        if parent is None:
            return 0
        tables = self._overload_tables.setdefault(context.root.id, {})
        table = tables.get(parent.id)
        if table is None:
            table = tables[parent.id] = self._overload_table(parent, context)
        return table.get(name, 0)

    def _overload_table(self, parent: Node, context: TreeContext) -> dict[str, int]:
        """Count each method name declared directly inside one class body."""
        counts: dict[str, int] = {}
        for sibling in parent.named_children:
            if sibling.type != "method_declaration":
                continue
            declared = field(sibling, "name")
            if declared is not None:
                declared_name = spelling(declared, context.source)
                counts[declared_name] = counts.get(declared_name, 0) + 1
        return counts

    def package(self, context: TreeContext) -> str:
        declaration = next(
            (n for n in context.root.named_children if n.type == "package_declaration"), None
        )
        if declaration is None:
            return ""
        name = _named_import_path(declaration)
        return spelling(name, context.source) if name is not None else ""

    def module_names(self, context: TreeContext) -> tuple[str, ...]:
        package = self.package(context)
        return tuple(
            ".".join(part for part in (package, spelling(name, context.source)) if part)
            for node in context.root.named_children
            if (name := self.class_name(node)) is not None
        )

    def imports(self, context: TreeContext) -> tuple[ImportedName, ...]:
        result: list[ImportedName] = []
        for node in context.root.named_children:
            if node.type != "import_declaration":
                continue
            if any(child.type == "asterisk" for child in node.named_children):
                continue
            target = _named_import_path(node)
            if target is not None:
                module = spelling(target, context.source)
                name = field(target, "name") or target
                result.append(ImportedName(spelling(name, context.source), module, name))
        return tuple(result)
