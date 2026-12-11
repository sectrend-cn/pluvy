"""Go grammar interpretation for shared semantic analysis."""

from functools import cached_property

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.languages.go.consumed_fields import GoFieldEvidence
from pluvy.languages.semantic_nodes import SemanticNodes
from pluvy.parsing.treesitter import field, spelling, walk
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ImportedName


class GoSemanticSyntax(SemanticNodes):
    """Go exported names and runtime entry points retain external callers."""

    references = frozenset({"type_identifier"})
    members = frozenset({"selector_expression"})
    assignments = frozenset({"assignment_statement", "short_var_declaration"})
    functions = frozenset({"function_declaration", "method_declaration", "func_literal"})
    classes = frozenset({"type_spec", "type_alias"})
    fields = frozenset({"field_declaration"})
    declarations = frozenset({"var_spec", "const_spec"})
    destructuring = frozenset({"expression_list"})
    subscripts = frozenset({"index_expression"})
    wrappers = frozenset({"parenthesized_expression", "unary_expression", "pointer_expression"})
    constructors = frozenset({"call_expression", "composite_literal"})
    iterations = frozenset({"for_statement"})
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

    block_scopes = frozenset({"block"})

    @cached_property
    def _import_specs_by_root(self) -> dict[int, tuple[ImportedName, ...]]:
        """Retain one analysis session's interpreted import tables per snapshot."""
        return {}

    @cached_property
    def _package_clauses_by_root(self) -> dict[int, str]:
        """Retain one analysis session's package clauses per snapshot."""
        return {}

    def for_session(self) -> "GoSemanticSyntax":
        """Give each analysis session its own per-snapshot interpretation."""
        return GoSemanticSyntax()

    @cached_property
    def _field_evidence(self) -> GoFieldEvidence:
        """Retain one session's proven reads for the snapshot set that proved them."""
        return GoFieldEvidence()

    def consumed_fields(self, index: SemanticIndex) -> frozenset[int]:
        """Report the reads one snapshot contributes to its prepared set's proof."""
        return self._field_evidence.contribution(index)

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
        """Read one snapshot's package clause once per analysis session."""
        key = context.root.id
        package = self._package_clauses_by_root.get(key)
        if package is None:
            package = self._package_clause(context)
            self._package_clauses_by_root[key] = package
        return package

    def _package_clause(self, context: TreeContext) -> str:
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

    def field_exported(self, name: str) -> bool:
        """Go exposes only struct fields whose names begin with an upper-case letter."""
        return name[:1].isupper()

    def imports(self, context: TreeContext) -> tuple[ImportedName, ...]:
        """Read one snapshot's import table once per analysis session."""
        key = context.root.id
        imports = self._import_specs_by_root.get(key)
        if imports is None:
            imports = self._import_specs(context)
            self._import_specs_by_root[key] = imports
        return imports

    def _import_specs(self, context: TreeContext) -> tuple[ImportedName, ...]:
        result: list[ImportedName] = []
        for node in walk(context.root):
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
