"""Python grammar interpretation for shared semantic analysis."""

import copy
import posixpath

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.languages.python.annotation_syntax import _erased_annotation
from pluvy.languages.python.import_aliases import ImportAliases
from pluvy.languages.python.result_syntax import PythonResultSyntax
from pluvy.languages.python.type_syntax import PythonExternalTypes
from pluvy.parsing.treesitter import field, node_text, spelling
from pluvy.semantics.model import ImportedName, Symbol
from pluvy.source import Source


def _names(node: Node) -> tuple[Node, ...]:
    if node.type in {"identifier", "shorthand_property_identifier_pattern"}:
        return (node,)
    target = (
        field(node, "value" if node.type == "pair_pattern" else "name")
        or field(node, "pattern")
        or field(node, "left")
    )
    if target is not None:
        return _names(target)
    return tuple(
        name
        for child in node.named_children
        if child != field(node, "type") and child != field(node, "value")
        for name in _names(child)
    )


class PythonSemanticSyntax(PythonResultSyntax):
    """Python public module APIs may be imported outside the selected snapshot."""

    functions = frozenset({"function_definition", "lambda"})
    members = frozenset({"attribute"})
    assignments = frozenset({"assignment"})
    classes = frozenset({"class_definition"})
    destructuring = frozenset({"expression_list", "pattern_list", "tuple_pattern", "list_pattern"})
    subscripts = frozenset({"subscript"})
    wrappers = frozenset({"parenthesized_expression", "unary_expression"})
    constructors = frozenset({"call"})
    iterations = frozenset({"for_statement", "for_in_clause"})
    annotations = frozenset(
        {"type", "type_annotation", "type_arguments", "import_statement", "import_from_statement"}
    )
    blocks = frozenset({"block"})
    calls = frozenset({"call"})
    receiver_names = ("self", "cls")
    abstract_names = frozenset({"Protocol"})
    collection_methods = frozenset({"values", "items"})
    constructor_names = frozenset({"__init__", "__new__"})
    builtin_converters = frozenset({"int", "str", "float", "bool", "bytes"})
    broad_types = frozenset({"Any", "object"})
    no_results = frozenset({"None", "NoReturn"})
    outgoing_wrappers = frozenset(
        {
            "expression_list",
            "dictionary_splat",
            "list_splat",
            "keyword_argument",
            "unary_expression",
            "parenthesized_expression",
        }
    )
    variadic_patterns = frozenset({"list_splat_pattern"})
    dictionary_names = frozenset({"dict", "Dict", "Mapping"})
    dictionary_prefixes = ("dict[", "Dict[", "Mapping[")

    block_scopes = frozenset[str]()

    def __init__(self) -> None:
        self._import_aliases: dict[Source, ImportAliases] = {}

    def for_session(self) -> "PythonSemanticSyntax":
        """Give each analysis session its own copy of per-snapshot import alias evidence."""
        session = copy.copy(self)
        object.__setattr__(session, "_import_aliases", {})
        return session

    def value_type_node(self, node: Node) -> Node | None:
        """Use a list's element constructor name only when every element constructs it."""
        if node.type != "list":
            return None
        elements = [child for child in node.named_children if child.type != "comment"]
        names = tuple(self._element_type_name(child) for child in elements)
        first = names[0] if names else None
        if first is None:
            return None
        if any(name is None or name.text != first.text for name in names):
            return None
        return first

    def element_inferred(self, node: Node | None) -> bool:
        """Report list values whose type evidence comes from their elements."""
        return node is not None and node.type == "list"

    def _element_type_name(self, node: Node) -> Node | None:
        """Return a call's identifier constructor name; other elements carry no spelling."""
        if node.type != "call":
            return None
        name = field(node, "function")
        return name if name is not None and name.type == "identifier" else None

    def inherited_types(self, node: Node) -> tuple[Node, ...]:
        bases = field(node, "superclasses")
        return (
            tuple(
                field(base, "value") or base
                for base in bases.named_children
                if base.type != "keyword_argument"
            )
            if bases is not None
            else ()
        )

    def base_receiver(self, node: Node) -> bool:
        callee, arguments = field(node, "function"), field(node, "arguments")
        return (
            node.type == "call"
            and callee is not None
            and callee.text == b"super"
            and arguments is not None
            and arguments.named_child_count == 0
        )

    def static_member(self, node: Node) -> bool:
        parent = node.parent
        return (
            parent is not None
            and parent.type == "decorated_definition"
            and any(
                child.type == "decorator" and child.text == b"@staticmethod"
                for child in parent.named_children
            )
        )

    def shared_member_namespace(self) -> bool:
        return True

    def input_container(self, node: Node, parent: Node) -> bool:
        if parent.type == "conditional_expression":
            branches = [child for child in parent.named_children if child.type != "comment"]
            return len(branches) == 3 and node in (branches[0], branches[2])
        return super().input_container(node, parent)

    def result_consumed(self, node: Node) -> bool:
        """Decorator factories supply declaration behavior, not application payloads."""
        if node.parent is not None and node.parent.type == "decorator":
            return False
        return super().result_consumed(node)

    def concrete_result(self, symbol: Symbol, context: TreeContext) -> bool:
        """Also reject declared results that name an enabled erased external type."""
        annotation = symbol.annotation
        if annotation is None or not super().concrete_result(symbol, context):
            return False
        aliases = self.import_aliases(context)
        external = PythonExternalTypes.for_context(context)
        return not _erased_annotation(annotation, aliases.visible(annotation), external)

    def import_aliases(self, context: TreeContext) -> ImportAliases:
        """Reuse one snapshot's import aliases for every result in the session."""
        aliases = self._import_aliases.get(context.source)
        if aliases is None:
            aliases = ImportAliases(context.nodes)
            self._import_aliases[context.source] = aliases
        return aliases

    def package(self, context: TreeContext) -> str:
        return context.source.path

    def parameters(self, node: Node) -> tuple[Node, ...]:
        parameters = field(node, "parameters")
        return _names(parameters) if parameters is not None else ()

    def arguments(self, node: Node) -> tuple[Node, ...]:
        arguments = field(node, "arguments")
        if arguments is None:
            return ()
        if arguments.type == "generator_expression":
            return (arguments,)
        return tuple(child for child in arguments.named_children if not child.is_extra)

    def exported(self, node: Node, name: str, context: TreeContext) -> bool:
        if context.source.path.endswith(".pyi"):
            return True
        if name.startswith("__") and name.endswith("__"):
            return True
        parent = node.parent
        if parent is not None and parent.type == "decorated_definition":
            return True
        if parent is not None and parent.type == "module":
            return not name.startswith("_")
        return self._unittest_testcase_method(node, name, context)

    def _unittest_testcase_method(self, node: Node, name: str, context: TreeContext) -> bool:
        """Recognize methods the unittest loader discovers directly on a TestCase subclass."""
        parent = node.parent
        if parent is None or parent.type != "block" or not name.startswith("test"):
            return False
        owner = parent.parent
        if owner is None or owner.type != "class_definition":
            return False
        return self._inherits_unittest_testcase(owner, context)

    def _inherits_unittest_testcase(self, node: Node, context: TreeContext) -> bool:
        """Check direct bases against a TestCase imported explicitly from unittest."""
        bases = self.inherited_types(node)
        if not bases:
            return False
        module_aliases, case_names = self._unittest_bindings(context, node)
        return any(
            self._is_unittest_testcase_base(base, module_aliases, case_names) for base in bases
        )

    def _unittest_bindings(
        self, context: TreeContext, target: Node
    ) -> tuple[frozenset[str], frozenset[str]]:
        """Collect module-level unittest imports still in effect before a class."""
        module_aliases: set[str] = set()
        case_names: set[str] = set()
        for statement in context.root.named_children:
            if statement.end_byte > target.start_byte:
                break
            self._update_unittest_bindings(statement, module_aliases, case_names)
        return frozenset(module_aliases), frozenset(case_names)

    def _update_unittest_bindings(
        self,
        statement: Node,
        module_aliases: set[str],
        case_names: set[str],
    ) -> None:
        """Apply one module-level statement to the active unittest import bindings."""
        if statement.type in {"import_statement", "import_from_statement"}:
            for name in self._import_bindings(statement):
                self._rebind_unittest_name(name, module_aliases, case_names)
            if statement.type == "import_statement":
                self._collect_unittest_module_aliases(statement, module_aliases)
            else:
                self._collect_unittest_case_names(statement, case_names)
        elif statement.type in {"class_definition", "function_definition"}:
            self._rebind_unittest_definition(statement, module_aliases, case_names)
        elif statement.type == "decorated_definition":
            self._rebind_unittest_definition(
                field(statement, "definition"), module_aliases, case_names
            )
        elif statement.type == "expression_statement":
            self._rebind_unittest_assignment(statement, module_aliases, case_names)

    def _rebind_unittest_definition(
        self, definition: Node | None, module_aliases: set[str], case_names: set[str]
    ) -> None:
        """Drop evidence shadowed by a module-level class or function definition."""
        name = field(definition, "name") if definition is not None else None
        if name is not None:
            self._rebind_unittest_name(node_text(name), module_aliases, case_names)

    def _import_bindings(self, statement: Node) -> tuple[str, ...]:
        """Read the local names an import rebinds, keeping dotted package imports unchanged."""
        names: list[str] = []
        for entry in statement.children_by_field_name("name"):
            if entry.type == "aliased_import":
                alias = field(entry, "alias")
                if alias is not None:
                    names.append(node_text(alias))
                continue
            target = field(entry, "name") or entry
            target_name = node_text(target)
            if "." in target_name:
                continue
            names.append(target_name)
        return tuple(names)

    def _rebind_unittest_name(
        self, name: str, module_aliases: set[str], case_names: set[str]
    ) -> None:
        """Drop unittest import evidence shadowed by an explicit module-level rebinding."""
        module_aliases.discard(name)
        case_names.discard(name)

    def _rebind_unittest_assignment(
        self, statement: Node, module_aliases: set[str], case_names: set[str]
    ) -> None:
        """Drop evidence shadowed by a top-level assignment to one identifier."""
        assignment = next(
            (child for child in statement.named_children if child.type == "assignment"),
            None,
        )
        left = field(assignment, "left") if assignment is not None else None
        if left is not None and left.type == "identifier":
            self._rebind_unittest_name(node_text(left), module_aliases, case_names)

    def _collect_unittest_module_aliases(self, statement: Node, aliases: set[str]) -> None:
        """Record module bindings whose imported module is exactly unittest."""
        for entry in statement.children_by_field_name("name"):
            if entry.type == "aliased_import":
                target = field(entry, "name")
                alias = field(entry, "alias")
            else:
                target, alias = entry, None
            if target is not None and node_text(target) == "unittest":
                aliases.add(node_text(alias) if alias is not None else "unittest")

    def _collect_unittest_case_names(self, statement: Node, names: set[str]) -> None:
        """Record bindings named by from-unittest imports of TestCase."""
        module = field(statement, "module_name")
        if module is None or node_text(module) != "unittest":
            return
        for entry in statement.children_by_field_name("name"):
            if entry.type == "aliased_import":
                target = field(entry, "name")
                alias = field(entry, "alias")
            else:
                target, alias = entry, None
            if target is None or node_text(target) != "TestCase":
                continue
            names.add(node_text(alias) if alias is not None else "TestCase")

    def _is_unittest_testcase_base(
        self,
        base: Node,
        module_aliases: frozenset[str],
        case_names: frozenset[str],
    ) -> bool:
        """Match only direct unittest.TestCase attributes or imported TestCase identifiers."""
        if base.type == "identifier":
            return node_text(base) in case_names
        if base.type != "attribute":
            return False
        owner = field(base, "object")
        attribute = field(base, "attribute")
        return (
            owner is not None
            and owner.type == "identifier"
            and node_text(owner) in module_aliases
            and attribute is not None
            and attribute.type == "identifier"
            and node_text(attribute) == "TestCase"
        )

    def imports(self, context: TreeContext) -> tuple[ImportedName, ...]:
        result: list[ImportedName] = []
        for node in context.nodes:
            if node.type not in {"import_statement", "import_from_statement"}:
                continue
            module = field(node, "module_name")
            prefix = spelling(module, context.source) if module is not None else ""
            prefix = self._module(prefix, context)
            for entry in node.children_by_field_name("name"):
                target = field(entry, "name") or entry
                alias = field(entry, "alias")
                name = spelling(alias or target, context.source)
                origin = prefix or spelling(target, context.source)
                result.append(
                    ImportedName(
                        name.split(".")[0],
                        origin,
                        alias or target,
                        spelling(target, context.source),
                    )
                )
        return tuple(result)

    def _module(self, name: str, context: TreeContext) -> str:
        level = len(name) - len(name.lstrip("."))
        if not level:
            return name
        parts = context.source.path.split("/")[:-level]
        return ".".join((*parts, name[level:])).rstrip(".")

    def module_names(self, context: TreeContext) -> tuple[str, ...]:
        path = posixpath.splitext(context.source.path)[0]
        names = (path, path.replace("/", "."), path.removeprefix("src/").replace("/", "."))
        return tuple(name.removesuffix(".__init__") for name in names)
