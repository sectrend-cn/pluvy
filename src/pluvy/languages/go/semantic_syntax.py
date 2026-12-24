"""Go grammar interpretation for shared semantic analysis."""

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.languages.go.consumed_fields import GoConsumedFields
from pluvy.languages.go.project_values import GoProjectValues
from pluvy.languages.semantic_nodes import SemanticNodes
from pluvy.parsing.treesitter import field, spelling
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ImportedName


class GoSemanticSyntax(SemanticNodes):
    """Go exported names and runtime entry points retain external callers."""

    references = frozenset({"type_identifier"})
    members = frozenset({"selector_expression"})
    assignments = frozenset(
        {"assignment_statement", "short_var_declaration", "range_clause", "receive_statement"}
    )
    functions = frozenset({"function_declaration", "method_declaration", "func_literal"})
    classes = frozenset({"type_spec", "type_alias"})
    fields = frozenset({"field_declaration"})
    declarations = frozenset({"var_spec", "const_spec"})
    destructuring = frozenset({"expression_list"})
    subscripts = frozenset({"index_expression"})
    wrappers = frozenset({"parenthesized_expression", "unary_expression", "pointer_expression"})
    constructors = frozenset({"call_expression", "composite_literal"})
    iterations = frozenset({"for_statement", "communication_case"})
    annotations = frozenset({"type", "type_arguments", "import_spec"})
    blocks = frozenset({"block"})
    calls = frozenset({"call_expression"})
    broad_types = frozenset({"any", "interface{}"})
    no_results = frozenset({"()"})
    outgoing_wrappers = frozenset(
        {"expression_list", "variadic_argument", "unary_expression", "parenthesized_expression"}
    )
    variadic_patterns = frozenset({"variadic_parameter_declaration"})
    dictionary_prefixes = ("map[",)

    block_scopes = frozenset(
        {"block", "for_statement", "communication_case", "type_switch_statement"}
    )

    def __init__(self) -> None:
        self._project: GoProjectValues | None = None

    def for_session(self) -> "GoSemanticSyntax":
        """Give each analysis session its own project-level Go evidence."""
        return GoSemanticSyntax()

    def sequential_scope(self, node: Node) -> bool:
        """Sequential bindings govern later siblings; a switch initializer binds inside."""
        if self._type_switch_field(node, "alias") is not None:
            return True
        if node.type == "short_var_declaration":
            return self._type_switch_field(node, "initializer") is None
        if node.type in {"for_clause", "labeled_statement"}:
            return True
        if node.type in {"range_clause", "receive_statement"}:
            return self._short_declaration(node)
        return False

    def scope_exterior(self, node: Node) -> tuple[Node, ...]:
        """Evaluate type switch initializers and function signature types outside their names."""
        if node.type in self.functions:
            return self._signature_types(node)
        if node.type != "type_switch_statement":
            return ()
        initializer = field(node, "initializer")
        if initializer is None or initializer.type != "short_var_declaration":
            return ()
        right = field(initializer, "right")
        return (right,) if right is not None else ()

    def _signature_types(self, node: Node) -> tuple[Node, ...]:
        types: list[Node] = []
        for group in (field(node, "receiver"), field(node, "parameters"), field(node, "result")):
            if group is None:
                continue
            if group.type != "parameter_list":
                types.append(group)
                continue
            for declaration in group.named_children:
                declared = field(declaration, "type")
                if declared is not None:
                    types.append(declared)
        return tuple(types)

    def hoisted(self, node: Node) -> bool:
        """Evaluate a type switch's asserted value in its scope before the guard binds."""
        return self._type_switch_field(node, "value") is not None

    def assignment(self, node: Node) -> tuple[Node | None, Node | None]:
        """Type switch guards, range and receive targets bind names without a source value."""
        if self._type_switch_field(node, "alias") is not None:
            return node, None
        if node.type in {"range_clause", "receive_statement"}:
            return field(node, "left"), None
        if node.type in self.declarations and len(node.children_by_field_name("name")) > 1:
            return node, None
        return super().assignment(node)

    def declares_local(self, node: Node) -> bool:
        """Only short-declaration targets and type switch guards introduce local bindings."""
        parent = node.parent
        if parent is None or parent.type != "expression_list":
            return False
        declaration = parent.parent
        if declaration is None:
            return False
        if declaration.type == "type_switch_statement":
            return field(declaration, "alias") == parent
        if field(declaration, "left") != parent:
            return False
        if declaration.type not in {"short_var_declaration", "range_clause", "receive_statement"}:
            return False
        return self._short_declaration(declaration)

    def assignment_targets(self, node: Node) -> tuple[Node, ...]:
        if node.type in self.declarations:
            return tuple(node.children_by_field_name("name"))
        return tuple(
            target
            for target in super().assignment_targets(node)
            if target.type not in self.nonvalue_children
        )

    def declares_unresolved(self, node: Node) -> bool:
        parent = node.parent
        if parent is not None and parent.type in self.declarations:
            return node in parent.children_by_field_name("name")
        return self.declares_local(node)

    def iteration(self, node: Node) -> tuple[tuple[Node, ...], Node | None]:
        """Only targets holding an iterated element or received value inherit that type."""
        if node.type == "for_statement":
            clause = next(
                (child for child in node.named_children if child.type == "range_clause"), None
            )
            targets, right = self._iteration_binding(clause) if clause is not None else ((), None)
            return (targets[1:], right) if len(targets) == 2 else ((), None)
        if node.type == "communication_case":
            receive = next(
                (child for child in node.named_children if child.type == "receive_statement"), None
            )
            if receive is None:
                return (), None
            targets, right = self._iteration_binding(receive)
            return targets[:1], right
        return (), None

    def _iteration_binding(self, clause: Node) -> tuple[tuple[Node, ...], Node | None]:
        if not self._short_declaration(clause):
            return (), None
        target = field(clause, "left")
        right = field(clause, "right")
        if target is None or right is None:
            return (), None
        return self.assignment_targets(target), right

    def named_results(self, node: Node) -> tuple[Node, ...]:
        result = field(node, "result")
        if result is None or result.type != "parameter_list":
            return ()
        return tuple(
            name
            for parameter in result.named_children
            if parameter.type == "parameter_declaration"
            for name in parameter.children_by_field_name("name")
        )

    def _short_declaration(self, node: Node) -> bool:
        return any(child.type == ":=" for child in node.children)

    def _type_switch_field(self, node: Node, name: str) -> Node | None:
        parent = node.parent
        if parent is None or parent.type != "type_switch_statement":
            return None
        target = field(parent, name)
        if target is None or target.id != node.id:
            return None
        return parent

    def consumed_fields(self, index: SemanticIndex) -> frozenset[int]:
        roots = GoProjectValues.root_identity(index)
        project = self._project
        if project is None or project.roots != roots:
            project = GoProjectValues(index)
            self._project = project
        return GoConsumedFields(index, project).used_declarations()

    def input_container(self, node: Node, parent: Node) -> bool:
        if parent.type == "expression_list":
            return parent.named_children == [node]
        return super().input_container(node, parent)

    def forwarded_assignment(self, node: Node) -> Node | None:
        parent = node.parent
        if parent is None or parent.type not in self.assignments | self.declarations:
            return None
        target, value = self.assignment(parent)
        if value != node or target is None:
            return None
        return self.single_value(target)

    def value_type_node(self, node: Node) -> Node | None:
        """Composite literals, make and new spell the type beside the value."""
        current = node
        while current.type in self.wrappers:
            wrapped = self.wrapped_value(current)
            if wrapped is None:
                return None
            current = wrapped
        if current.type == "composite_literal":
            return field(current, "type")
        if current.type in self.calls:
            return self._builtin_type_argument(current)
        return None

    def _builtin_type_argument(self, node: Node) -> Node | None:
        callee = field(node, "function")
        if callee is None or not self.identifier(callee):
            return None
        if callee.text not in {b"make", b"new"}:
            return None
        arguments = field(node, "arguments")
        if arguments is None:
            return None
        return next(
            (
                child
                for child in arguments.named_children
                if child.type not in self.nonvalue_children
            ),
            None,
        )

    def element_type(self, node: Node) -> Node | None:
        """Reduce map values and slice, array and pointer elements to the final type."""
        current = node
        reduced: Node | None = None
        while (child := self._element_child(current)) is not None:
            current = child
            reduced = child
        return reduced

    def _element_child(self, node: Node) -> Node | None:
        if node.type == "map_type":
            return field(node, "value")
        if node.type in {"slice_type", "array_type"}:
            return field(node, "element")
        if node.type in {"pointer_type", "parenthesized_type"}:
            children = [
                child for child in node.named_children if child.type not in self.nonvalue_children
            ]
            return children[0] if len(children) == 1 else None
        return None

    def package(self, context: TreeContext) -> str:
        return next(
            (
                spelling(node, context.source)
                for node in context.root.named_children
                if node.type == "package_clause"
            ),
            "",
        )

    def parameters(self, node: Node) -> tuple[Node, ...]:
        parameters = field(node, "parameters")
        if parameters is None:
            return ()
        return tuple(
            name
            for parameter in parameters.named_children
            for name in parameter.children_by_field_name("name")
        )

    def exported(self, node: Node, name: str, context: TreeContext) -> bool:
        if node.type == "func_literal":
            return False
        return (
            name[:1].isupper()
            or name == "init"
            or (name == "main" and self.package(context) == "package main")
        )

    def imports(self, context: TreeContext) -> tuple[ImportedName, ...]:
        result: list[ImportedName] = []
        for node in context.nodes:
            path = field(node, "path") if node.type == "import_spec" else None
            if path is None:
                continue
            module = spelling(path, context.source)[1:-1]
            alias = field(node, "name")
            name = (
                spelling(alias, context.source) if alias is not None else module.rsplit("/", 1)[-1]
            )
            result.append(ImportedName(name, module, alias or path))
        return tuple(result)
