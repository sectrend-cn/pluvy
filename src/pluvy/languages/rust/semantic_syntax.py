"""Rust grammar interpretation for shared lexical and project usage evidence."""

import posixpath

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.languages.rust.attributes import _attribute_paths
from pluvy.languages.rust.consumed_fields import RustConsumedFields
from pluvy.languages.rust.imports import _expand_use
from pluvy.languages.rust.modules import (
    ModuleUses,
    _module_reachable,
    _module_uses,
    _qualified_root,
)
from pluvy.languages.rust.patterns import _pattern_names
from pluvy.languages.semantic_nodes import SemanticNodes
from pluvy.parsing.treesitter import field, node_text, spelling, walk
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ImportedName
from pluvy.semantics.results import ResultKind, ResultResolver

_FUNCTIONS = frozenset({"function_item", "function_signature_item", "closure_expression"})
_CLASSES = frozenset({"struct_item", "enum_item", "trait_item", "union_item", "mod_item"})
_FIELD_OWNERS = frozenset({"struct_item", "union_item"})
_BLOCK_SCOPES = frozenset(
    {
        "block",
        "mod_item",
        "declaration_list",
        "for_expression",
        "while_expression",
        "loop_expression",
        "match_arm",
    }
)
_PATHS = frozenset({"scoped_identifier", "scoped_type_identifier"})
_PATTERNS = frozenset(
    {
        "tuple_pattern",
        "slice_pattern",
        "struct_pattern",
        "tuple_struct_pattern",
        "or_pattern",
        "ref_pattern",
        "reference_pattern",
        "mut_pattern",
        "match_pattern",
        "field_pattern",
    }
)
_BINDING_OWNERS = frozenset(
    {
        "let_declaration",
        "for_expression",
        "let_condition",
        "match_arm",
        "parameter",
        "closure_parameters",
        "const_item",
        "static_item",
    }
)
_PATTERN_BINDINGS = frozenset({"for_expression", "let_condition", "match_arm"})
_ASSIGNMENTS = frozenset({"assignment_expression", "compound_assignment_expr"})
_WRAPPERS = frozenset(
    {
        "parenthesized_expression",
        "reference_expression",
        "try_expression",
        "await_expression",
        "type_cast_expression",
    }
)
_SUBSCRIPTS = frozenset({"index_expression"})
_ITEMS = frozenset(
    {
        "function_item",
        "function_signature_item",
        "struct_item",
        "enum_item",
        "trait_item",
        "impl_item",
        "mod_item",
        "union_item",
        "foreign_mod_item",
        "type_item",
        "use_declaration",
        "macro_definition",
        "extern_crate_declaration",
        "attribute_item",
        "inner_attribute_item",
    }
)
_VALUE_EXPRESSIONS = frozenset(
    {
        "integer_literal",
        "float_literal",
        "string_literal",
        "raw_string_literal",
        "char_literal",
        "boolean_literal",
        "array_expression",
        "tuple_expression",
        "struct_expression",
        "closure_expression",
        "binary_expression",
        "unary_expression",
        "type_cast_expression",
        "reference_expression",
    }
)
_ELEMENTS = frozenset(
    {b"Vec", b"VecDeque", b"LinkedList", b"HashSet", b"BTreeSet", b"BinaryHeap", b"Box", b"Cow"}
)
_CONTAINERS = frozenset({"parenthesized_expression"})
_TYPE_NODES = frozenset(
    {
        "type_arguments",
        "type_parameters",
        "type_parameter",
        "where_clause",
        "trait_bounds",
        "generic_type",
        "scoped_type_identifier",
        "reference_type",
        "tuple_type",
        "array_type",
        "slice_type",
        "pointer_type",
        "function_type",
        "dynamic_type",
        "bounded_type",
        "abstract_type",
        "qualified_type",
        "bracketed_type",
        "use_declaration",
        "attribute_item",
        "inner_attribute_item",
        "macro_definition",
    }
)
_CONVERTERS = frozenset(
    {
        "to_string",
        "to_owned",
        "into",
        "try_into",
        "parse",
        "String::from",
        "String::from_utf8",
        "str::from_utf8",
        "i8::from",
        "i16::from",
        "i32::from",
        "i64::from",
        "i128::from",
        "isize::from",
        "u8::from",
        "u16::from",
        "u32::from",
        "u64::from",
        "u128::from",
        "usize::from",
        "f32::from",
        "f64::from",
    }
)
_JSON_VALUES = frozenset({"serde_json::Value", "serde_json::value::Value"})
_CLIMB = frozenset({"parenthesized_expression", "reference_expression"})
_COMMENTS = frozenset({"line_comment", "block_comment"})


class RustSemanticSyntax(SemanticNodes):
    """Resolve explicit Rust bindings without claiming trait or borrow resolution."""

    identifiers = frozenset({"identifier", "shorthand_field_identifier"})
    references = frozenset({"self", "type_identifier"})
    members = _PATHS | frozenset({"field_expression", "generic_function"})
    assignments = _ASSIGNMENTS
    functions = _FUNCTIONS
    classes = _CLASSES
    fields = frozenset({"field_declaration"})
    declarations = frozenset({"let_declaration", "const_item", "static_item"})
    wrappers = _WRAPPERS | {"parenthesized_expression"}
    subscripts = _SUBSCRIPTS
    constructors = frozenset({"call_expression", "struct_expression"})
    annotations = _TYPE_NODES
    blocks = frozenset({"block"})
    calls = frozenset({"call_expression", "macro_invocation"})
    receiver_names = ("self",)
    no_results = frozenset({"()", "!"})
    outgoing_wrappers = _WRAPPERS | {"parenthesized_expression"}
    builtin_converters = _CONVERTERS
    nonvalue_children = frozenset({"line_comment", "block_comment"})
    block_scopes = _BLOCK_SCOPES

    def __init__(self) -> None:
        self._module_evidence: tuple[TreeContext, ModuleUses] | None = None

    def module_uses(self, context: TreeContext) -> ModuleUses:
        """Reuse one snapshot's resolved module paths instead of rescanning per declaration."""
        cached = self._module_evidence
        if cached is not None and cached[0] is context:
            return cached[1]
        uses = _module_uses(context.root)
        self._module_evidence = (context, uses)
        return uses

    def consumed_fields(self, index: SemanticIndex) -> frozenset[int]:
        return RustConsumedFields(index).used_declarations()

    def block_scope(self, node: Node) -> bool:
        """Keep an inline module's items in the module's own owner scope."""
        parent = node.parent
        if node.type == "declaration_list" and parent is not None and parent.type == "mod_item":
            return False
        return super().block_scope(node)

    def implicit_use(self, name: str) -> bool:
        return name.startswith("_") or super().implicit_use(name)

    def parameters(self, node: Node) -> tuple[Node, ...]:
        parameters = field(node, "parameters")
        if parameters is None:
            return ()
        return tuple(name for child in parameters.named_children for name in self._bindings(child))

    def _bindings(self, child: Node) -> tuple[Node, ...]:
        if child.type == "self_parameter":
            receiver = next((n for n in child.named_children if n.type == "self"), None)
            return (receiver,) if receiver is not None else ()
        pattern = field(child, "pattern")
        if pattern is None:
            return _pattern_names(child)
        return (pattern,) if pattern.type == "self" else _pattern_names(pattern)

    def receivers(self, node: Node) -> tuple[tuple[Node | None, Node | None], ...]:
        """Pair an impl's type with its self parameter, or with an associated function's None."""
        implemented = _implemented(node)
        if implemented is None:
            return ()
        receiver = self._self_parameter(node)
        if receiver is None:
            return ((None, implemented),)
        name = next((n for n in receiver.named_children if n.type == "self"), None)
        return ((name, implemented),) if name is not None else ()

    def _self_parameter(self, node: Node) -> Node | None:
        parameters = field(node, "parameters")
        if parameters is None:
            return None
        return next((child for child in parameters.named_children if _receiver(child)), None)

    def result_annotation(self, node: Node) -> Node | None:
        """Spell a bare Self result as the type of the impl that declares it."""
        return _self_type(node, super().result_annotation(node))

    def parameter_annotation(self, node: Node, stop: Node) -> Node | None:
        return _self_type(node, super().parameter_annotation(node, stop))

    def function_name(self, node: Node) -> Node | None:
        if node.type == "closure_expression":
            parent = node.parent
            if parent is not None and parent.type == "let_declaration":
                pattern = field(parent, "pattern")
                if pattern is not None and pattern.type == "identifier":
                    return pattern
            return None
        return field(node, "name")

    def field_names(self, node: Node) -> tuple[Node, ...]:
        parent = node.parent
        owner = parent.parent if parent is not None else None
        if node.type != "field_declaration" or owner is None or owner.type not in _FIELD_OWNERS:
            return ()
        name = field(node, "name")
        return (name,) if name is not None else ()

    def assignment(self, node: Node) -> tuple[Node | None, Node | None]:
        if node.type in _ASSIGNMENTS:
            return field(node, "left"), field(node, "right")
        if node.type in self.declarations:
            return field(node, "name") or field(node, "pattern"), field(node, "value")
        if node.type in _PATTERN_BINDINGS:
            return field(node, "pattern"), None
        return None, None

    def single_value(self, node: Node) -> Node:
        """Reduce ?, await and borrow wrappers to the single value they carry."""
        while node.type in self.wrappers:
            value = self.wrapped_value(node)
            if value is None:
                break
            node = value
        return super().single_value(node)

    def assignment_targets(self, node: Node) -> tuple[Node, ...]:
        return _pattern_names(node) if node.type in _PATTERNS else (node,)

    def declares_local(self, node: Node) -> bool:
        current = node
        while current.parent is not None and current.parent.type in _PATTERNS:
            current = current.parent
        parent = current.parent
        return parent is not None and parent.type in _BINDING_OWNERS

    def wrapped_value(self, node: Node) -> Node | None:
        value = field(node, "value")
        if node.type in self.wrappers and value is not None:
            return value
        if node.type in self.subscripts:
            children = [n for n in node.named_children if n.type not in self.nonvalue_children]
            return children[0] if children else None
        return super().wrapped_value(node)

    def value_type_node(self, node: Node) -> Node | None:
        if node.type == "struct_expression":
            return field(node, "name")
        if node.type == "identifier" and node_text(node) == "Self":
            return _self_annotation(node)
        return None

    def element_type(self, node: Node) -> Node | None:
        """Reduce owned and borrowed single-element containers to their element type."""
        if node.type == "reference_type":
            inner = field(node, "type")
            return self.element_type(inner) if inner is not None else None
        if node.type != "generic_type":
            return None
        base, arguments = field(node, "type"), field(node, "type_arguments")
        if base is None or arguments is None or len(arguments.named_children) != 1:
            return None
        return (
            arguments.named_children[0]
            if node_text(base).rsplit("::", 1)[-1].encode() in (_ELEMENTS)
            else None
        )

    def constructor(self, node: Node) -> Node | None:
        return (
            field(node, "name") if node.type == "struct_expression" else super().constructor(node)
        )

    def member_expression(self, node: Node) -> bool:
        return super().member_expression(node) or _member_token(node)

    def member_parts(self, node: Node) -> tuple[Node | None, Node | None]:
        if node.type in _PATHS:
            return field(node, "path"), field(node, "name")
        if node.type == "field_expression":
            return field(node, "value"), field(node, "field")
        if node.type == "generic_function":
            inner = field(node, "function")
            return self.member_parts(inner) if inner is not None else (None, None)
        return _token_parts(node) or super().member_parts(node)

    def call(self, node: Node) -> Node | None:
        if node.type == "macro_invocation":
            return field(node, "macro")
        return super().call(node)

    def iteration(self, node: Node) -> tuple[tuple[Node, ...], Node | None]:
        if node.type != "for_expression":
            return (), None
        pattern = field(node, "pattern")
        if pattern is None:
            return (), None
        return _pattern_names(pattern) or (pattern,), field(node, "value")

    def in_annotation(self, node: Node) -> bool:
        current = node
        while current is not None:
            parent = current.parent
            if parent is None:
                return False
            if parent.type in _TYPE_NODES:
                return True
            if self.function(parent) or parent.type in self.blocks:
                return False
            if field(parent, "type") == current or field(parent, "return_type") == current:
                return True
            current = parent
        return False

    def read(self, node: Node) -> bool:
        parent = node.parent
        if parent is not None and parent.type == "compound_assignment_expr":
            return True
        return super().read(node)

    def returned_values(self, node: Node) -> tuple[Node, ...]:
        body = field(node, "body")
        if body is None:
            return ()
        if body.type not in self.blocks:
            return (body,) if body.type in _VALUE_EXPRESSIONS else ()
        returns = tuple(
            value
            for statement in self._body_nodes(body)
            if statement.type == "return_expression"
            for value in statement.named_children
            if value.type in _VALUE_EXPRESSIONS
        )
        tail = self._tail(body)
        return (*returns, tail) if tail is not None else returns

    def _tail(self, body: Node) -> Node | None:
        """Return a proven literal or constructor tail expression of one block."""
        for child in reversed(body.named_children):
            if child.type in self.nonvalue_children or child.type in _ITEMS:
                continue
            return child if child.type in _VALUE_EXPRESSIONS else None
        return None

    def discarded(self, node: Node, context: TreeContext) -> bool:
        parent = node.parent
        if parent is None:
            return False
        if parent.type == "expression_statement":
            return True
        pattern = field(parent, "pattern") if parent.type == "let_declaration" else None
        return pattern is not None and pattern.type == "_"

    def expression_result(self, node: Node, results: ResultResolver) -> ResultKind:
        if node.type == "parenthesized_expression" and node.named_child_count == 1:
            return results.expression(node.named_children[0])
        return ResultKind.VALUE if node.type in _VALUE_EXPRESSIONS else ResultKind.UNRESOLVED

    def result_consumed(self, node: Node) -> bool:
        """Treat a let binding as ingress rather than a use of a third-party result."""
        parent = node.parent
        if parent is not None and parent.type in self.wrappers:
            return self.result_consumed(parent)
        if parent is not None and parent.type == "let_declaration":
            return False
        return super().result_consumed(node)

    def typed_construction(self, node: Node) -> bool:
        return node.type == "struct_expression"

    def input_container(self, node: Node, parent: Node) -> bool:
        return parent.type in _CONTAINERS | _WRAPPERS

    def forwarded_assignment(self, node: Node) -> Node | None:
        parent = node.parent
        if parent is None:
            return None
        if parent.type in _WRAPPERS:
            return self.forwarded_assignment(parent)
        if parent.type == "let_declaration" and field(parent, "value") == node:
            return field(parent, "pattern")
        if parent.type in _ASSIGNMENTS and field(parent, "right") == node:
            return field(parent, "left")
        return None

    def conversion(self, node: Node) -> Node | None:
        """Locate the converter consuming a value through arguments, receivers or macros."""
        consumer = self._consumer(node)
        if consumer is None:
            return None
        callee = self.call(consumer)
        return callee if consumer.type == "macro_invocation" else self._converter(callee)

    def _consumer(self, node: Node) -> Node | None:
        """Return the innermost call or macro invocation that first consumes the value."""
        current = node
        while current.parent is not None:
            parent = current.parent
            if parent.type in {"arguments", "token_tree"}:
                return parent.parent
            if parent.type == "call_expression":
                return parent
            if not _wrapped(current):
                return None
            current = parent
        return None

    def _converter(self, callee: Node | None) -> Node | None:
        """Spell the converter name through turbofish and member call syntax."""
        while callee is not None and callee.type == "generic_function":
            callee = field(callee, "function")
        if callee is not None and callee.type == "field_expression":
            return field(callee, "field")
        return callee

    def builtin_converter(self, name: str) -> bool:
        return name in self.builtin_converters

    def dictionary(self, node: Node, context: TreeContext) -> bool:
        text = spelling(node, context.source).replace(" ", "")
        if text in _JSON_VALUES:
            return True
        module = self._imported_module(node, context)
        return module in _JSON_VALUES

    def _imported_module(self, node: Node, context: TreeContext) -> str:
        """Resolve one binding's declared module from the use declaration that owns it."""
        symbol = context.require_index().resolve(node)
        if symbol is None or symbol.kind != "import":
            return ""
        declaration = _enclosing(symbol.node, "use_declaration")
        argument = field(declaration, "argument") if declaration is not None else None
        if argument is None:
            return ""
        return next(
            (
                entry.module
                for entry in _expand_use(argument)
                if entry.node.id == symbol.node.id or entry.name == symbol.name
            ),
            "",
        )

    def specialized(self, node: Node, context: TreeContext) -> bool:
        return node.type == "generic_function" and not self._broad(node, context)

    def _broad(self, node: Node, context: TreeContext) -> bool:
        return any(self._erased(child, context) for child in walk(node))

    def _erased(self, child: Node, context: TreeContext) -> bool:
        if child.type == "dynamic_type":
            trait = field(child, "trait")
            return trait is not None and node_text(trait).rsplit("::", 1)[-1] == "Any"
        return child.type in _PATHS | {"type_identifier"} and self.dictionary(child, context)

    def package(self, context: TreeContext) -> str:
        """Rust modules never share lexical scope by directory; keep each file its own package."""
        return context.source.path

    def exported(self, node: Node, name: str, context: TreeContext) -> bool:
        if node.type == "closure_expression":
            return False
        if name == "main" and _crate_root(node, context):
            return True
        if _attribute_paths(node) or any(c.type == "visibility_modifier" for c in node.children):
            return True
        if _contract_member(node):
            return True
        return _module_reachable(node, self.module_uses(context))

    def imports(self, context: TreeContext) -> tuple[ImportedName, ...]:
        result: list[ImportedName] = []
        for node in walk(context.root):
            if node.type == "use_declaration":
                argument = field(node, "argument")
                if argument is not None:
                    result.extend(self._entries(argument))
            elif node.type == "extern_crate_declaration":
                result.extend(self._extern(node, context))
        return (*result, *self._configured_roots(context))

    def _extern(self, node: Node, context: TreeContext) -> tuple[ImportedName, ...]:
        name = field(node, "name")
        if name is None:
            return ()
        alias = field(node, "alias")
        return (
            ImportedName(
                spelling(alias or name, context.source),
                spelling(name, context.source),
                alias or name,
            ),
        )

    def _entries(self, argument: Node) -> tuple[ImportedName, ...]:
        """Bind each use entry and the crate root that makes qualified paths resolve."""
        entries = [
            ImportedName(entry.name, entry.module, entry.node)
            for entry in _expand_use(argument)
            if not entry.wildcard
        ]
        root = _root_node(argument)
        if root is not None:
            entries.append(ImportedName(node_text(root), node_text(root), root))
        return tuple(entries)

    def _configured_roots(self, context: TreeContext) -> tuple[ImportedName, ...]:
        """Bind configured third-party crate roots so direct paths keep their library identity."""
        roots: dict[str, Node] = {}
        for node in walk(context.root):
            if node.type == "identifier" and _qualified_root(node):
                roots.setdefault(node_text(node), node)
        return tuple(
            ImportedName(root, module, roots[root])
            for module in context.policy.third_party_modules
            for root in (module.split("::")[0],)
            if root in roots
        )


def _root_node(argument: Node) -> Node | None:
    """Return the identifier that roots a use declaration's path."""
    root = _use_root(_wildcard_value(argument) or argument)
    return root if root is not None and root.type == "identifier" else None


def _wildcard_value(node: Node) -> Node | None:
    if node.type != "use_wildcard":
        return None
    children = [child for child in node.named_children if child.type not in _COMMENTS]
    return children[0] if children else None


def _use_root(node: Node) -> Node | None:
    current: Node | None = node
    while current is not None and current.type == "scoped_use_list":
        current = field(current, "path")
    while current is not None and current.type in _PATHS:
        inner = field(current, "path")
        current = inner if inner is not None else field(current, "name")
        if inner is None:
            return current
    return current


def _wrapped(node: Node) -> bool:
    """Report whether a node is carried by a transparent wrapper, receiver or callee slot."""
    parent = node.parent
    if parent is None:
        return False
    return (
        parent.type in _CLIMB or _slot(parent, "value") == node or _slot(parent, "function") == node
    )


def _slot(parent: Node, name: str) -> Node | None:
    return field(parent, name) if parent.type in {"field_expression", "call_expression"} else None


_ACCESS = frozenset({".", "::"})


def _member_token(node: Node) -> bool:
    """Report macro tokens that name a member, since macro bodies stay untyped token trees."""
    parent = node.parent
    previous = _previous(node)
    return (
        node.type == "identifier"
        and parent is not None
        and parent.type == "token_tree"
        and previous is not None
        and previous.type in _ACCESS
    )


def _token_parts(node: Node) -> tuple[Node, Node] | None:
    """Pair a macro member token with the receiver token written ahead of it."""
    receiver = _previous_named(node)
    if not _member_token(node) or receiver is None:
        return None
    return receiver, node


def _previous(node: Node) -> Node | None:
    sibling = node.prev_sibling
    while sibling is not None and sibling.type in _COMMENTS:
        sibling = sibling.prev_sibling
    return sibling


def _previous_named(node: Node) -> Node | None:
    sibling = node.prev_named_sibling
    while sibling is not None and sibling.type in _COMMENTS:
        sibling = sibling.prev_named_sibling
    return sibling


def _receiver(child: Node) -> bool:
    pattern = field(child, "pattern")
    return child.type == "self_parameter" or (
        child.type == "parameter" and pattern is not None and pattern.type == "self"
    )


def _implemented(node: Node) -> Node | None:
    """Return the impl type only for a method declared directly in that impl's list."""
    declarations = node.parent
    owner = declarations.parent if declarations is not None else None
    if (
        declarations is None
        or declarations.type != "declaration_list"
        or owner is None
        or owner.type != "impl_item"
    ):
        return None
    return field(owner, "type")


def _enclosing_impl(node: Node) -> Node | None:
    current = node.parent
    while current is not None and current.type != "impl_item":
        current = current.parent
    return current


def _self_annotation(node: Node) -> Node | None:
    impl = _enclosing_impl(node)
    return field(impl, "type") if impl is not None else None


def _self_type(node: Node, annotation: Node | None) -> Node | None:
    """Replace a Self annotation with the impl type, keeping trait declarations untouched."""
    if annotation is None:
        return None
    if not any(
        child.type == "type_identifier" and child.text == b"Self" for child in walk(annotation)
    ):
        return annotation
    return _self_annotation(node) or annotation


def _enclosing(node: Node, kind: str) -> Node | None:
    current: Node | None = node
    while current is not None and current.type != kind:
        current = current.parent
    return current


def _crate_root(node: Node, context: TreeContext) -> bool:
    """Report whether a root function may be a binary entry point; lib.rs has none."""
    return (
        node.parent is not None
        and node.parent.type == "source_file"
        and posixpath.basename(context.source.path) != "lib.rs"
    )


def _contract_member(node: Node) -> bool:
    parent = node.parent
    if parent is None or parent.type != "declaration_list":
        return False
    owner = parent.parent
    return (
        owner is None
        or owner.type == "trait_item"
        or (owner.type == "impl_item" and field(owner, "trait") is not None)
    )
