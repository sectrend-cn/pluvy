"""Rust grammar interpretation for shared lexical and project usage evidence."""

import posixpath
from dataclasses import dataclass

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.languages.rust.attributes import _attribute_paths
from pluvy.languages.rust.bindings import _type_namespace, _value_entry, _visible_binding
from pluvy.languages.rust.captures import _argument_name_token, _internal_capture
from pluvy.languages.rust.consumed_fields import RustConsumedFields
from pluvy.languages.rust.imports import (
    COMMENTS as _COMMENTS,
)
from pluvy.languages.rust.imports import (
    MODULES as _MODULES,
)
from pluvy.languages.rust.imports import (
    PATHS as _PATHS,
)
from pluvy.languages.rust.imports import (
    UseEntry,
    _declaration_entries,
    _item_absolute,
    _module_root,
    _qualified_root,
    _root_node,
    _scope_modules,
)
from pluvy.languages.rust.modules import (
    ModuleUses,
    ResolvedScope,
    StoppedScope,
    _declares_type_parameter,
    _module_reachable,
    _module_rooted,
    _module_scopes,
    _module_uses,
    _path_target,
    _target,
    _targets,
    _type_item_target,
    _type_path_scope,
)
from pluvy.languages.rust.paths import (
    RustPathNames,
    _path_root,
    _qualified_path,
    _transparent_call,
)
from pluvy.languages.rust.patterns import _pattern_names
from pluvy.languages.semantic_nodes import SemanticNodes
from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.aliases import QualifiedNames
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ImportedName, Symbol
from pluvy.semantics.results import ResultKind, ResultResolver

_FUNCTIONS = frozenset({"function_item", "function_signature_item", "closure_expression"})
_MEMBER_OWNERS = frozenset({"impl_item", "trait_item"})
_CLASSES = frozenset({"struct_item", "enum_item", "trait_item", "union_item", "mod_item"})
_FIELD_OWNERS = frozenset({"struct_item", "union_item"})
_BLOCK_SCOPES = frozenset(
    {
        "block",
        "declaration_list",
        "for_expression",
        "while_expression",
        "loop_expression",
        "match_arm",
    }
)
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
        "captured_pattern",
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
_CLIMB = frozenset({"generic_function", "parenthesized_expression", "reference_expression"})


@dataclass(frozen=True)
class ImportEvidence:
    """One snapshot's expanded use tree, binding identities and module links."""

    entries: tuple[ImportedName, ...]
    modules: dict[int, str]
    aliases: dict[int, tuple[tuple[str, str], ...]]
    external: frozenset[int]
    values: dict[int, frozenset[str]]
    type_only: frozenset[int]


@dataclass(frozen=True)
class RustTypeAliases:
    """One snapshot's type-namespace names, keyed by the scope that declares them."""

    scopes: dict[int, dict[str, Node]]
    declared: dict[int, frozenset[str]]


@dataclass(frozen=True)
class _AliasStep:
    """One position in a type alias chain: a qualified path or a name with its scopes."""

    path: Node | None
    name: Node | None
    scopes: tuple[Node, ...]


class RustSemanticSyntax(SemanticNodes):
    """Resolve explicit Rust bindings without claiming trait or borrow resolution."""

    identifiers = frozenset({"identifier", "shorthand_field_identifier"})
    references = frozenset({"self", "type_identifier"})
    members = _PATHS | frozenset({"field_expression"})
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
    nonvalue_children = _COMMENTS
    block_scopes = _BLOCK_SCOPES

    def __init__(self) -> None:
        self._module_evidence: dict[int, ModuleUses] = {}
        self._imports: dict[int, ImportEvidence] = {}
        self._aliases: dict[int, RustTypeAliases] = {}
        self._expanded: dict[int, tuple[tuple[Node, tuple[UseEntry, ...]], ...]] = {}

    def for_session(self) -> "RustSemanticSyntax":
        """Give each analysis session its own per-snapshot evidence."""
        return RustSemanticSyntax()

    def module_uses(self, context: TreeContext) -> ModuleUses:
        """Reuse each snapshot's resolved module paths instead of rescanning per declaration."""
        key = context.root.id
        uses = self._module_evidence.get(key)
        if uses is None:
            uses = _module_uses(context.root)
            self._module_evidence[key] = uses
        return uses

    def import_evidence(self, context: TreeContext) -> ImportEvidence:
        """Expand each snapshot's use tree once and reuse it for bindings and identities."""
        key = context.root.id
        evidence = self._imports.get(key)
        if evidence is None:
            evidence = _import_evidence(context, self._expanded_entries(context.root))
            self._imports[key] = evidence
        return evidence

    def _expanded_entries(self, root: Node) -> tuple[tuple[Node, tuple[UseEntry, ...]], ...]:
        """Expand one snapshot's binding declarations once for every reader of them."""
        key = root.id
        expanded = self._expanded.get(key)
        if expanded is None:
            expanded = _declaration_entries(root)
            self._expanded[key] = expanded
        return expanded

    def consumed_fields(self, index: SemanticIndex) -> frozenset[int]:
        return RustConsumedFields(index).used_declarations()

    def binds_value(self, node: Node) -> bool:
        """Report a declared name that a bare lexical value reference reaches as a value.

        An associated function of an ``impl`` or ``trait`` body is reachable only through
        its type, and an imported name whose in-file target is type-only stays in the type
        namespace.
        """
        if node.type in _FUNCTIONS:
            return not _member_declaration(node)
        if node.parent is not None and node.parent.type == "extern_crate_declaration":
            return False
        evidence = self._evidence_for(node)
        return evidence is None or node.id not in evidence.type_only

    def block_scope(self, node: Node) -> bool:
        """Keep an inline module's items in the module's own owner scope."""
        parent = node.parent
        if node.type == "declaration_list" and parent is not None and parent.type == "mod_item":
            return False
        if node.type == "if_expression":
            return _first_let(field(node, "condition")) is not None
        return super().block_scope(node)

    def sequential_scope(self, node: Node) -> bool:
        """A `let` binds only for the code evaluated after its own value.

        A match arm whose guard has a let condition is one sequence: the arm pattern
        binds first, each guard operand sees the bindings written ahead of it, and the
        arm body inherits the guard's final bindings.
        """
        parent = node.parent
        if parent is None:
            return False
        if node.type == "match_pattern":
            return _first_let(field(node, "condition")) is not None
        return (node.type == "let_declaration" and parent.type == "block") or node.type in {
            "let_chain",
            "let_condition",
        }

    def hoisted(self, node: Node) -> bool:
        """Items stay visible to the whole block even inside a sequential scope."""
        return node.type in _ITEMS or node.type in {"const_item", "static_item"}

    def scope_exterior(self, node: Node) -> tuple[Node, ...]:
        """Place values and item names in the enclosing scope before the node's own bindings."""
        if node.type == "for_expression":
            value = field(node, "value")
            return (value,) if value is not None else ()
        if node.type in {"if_expression", "while_expression"}:
            return _guarded_exterior(node)
        name = field(node, "name")
        if name is None or node.type not in _CLASSES | {"function_item"}:
            return ()
        return (name,)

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
        """Spell a bare Self result as the type of the impl that declares it.

        A result whose alias chain stops keeps the type it writes, because the shared result
        contract reads the declaration as the proof that the function returns a value.
        """
        written = super().result_annotation(node)
        return _self_type(node, self._alias_type(node, written, written))

    def result_type(self, node: Node, declared: Node) -> Node | None:
        """Report a result whose alias chain stops inside the file as no type evidence.

        The function still declares a value, but the written name is no evidence for the
        type it returns, so the shared index leaves the result untyped instead of binding
        it to a same-named in-file type. Every other result keeps the declaration the
        result contract already read: that declaration already names a resolved alias
        target and spells a bare Self as its impl type, so a chain that resolves, a path
        that leaves the file and an unaliased result all give it as their own evidence.
        """
        written = super().result_annotation(node)
        return declared if self._alias_type(node, written, None) is not None else None

    def parameter_annotation(self, node: Node, stop: Node) -> Node | None:
        """Report a parameter whose alias chain stops inside the file as untyped.

        The written type names a declaration the file never confirms, so it is no evidence
        for the parameter; the shared index then records the reads of its members as
        unresolved instead of binding them to a same-named in-file type.
        """
        written = super().parameter_annotation(node, stop)
        return _self_type(node, self._alias_type(node, written, None))

    def _alias_type(self, node: Node, annotation: Node | None, stopped: Node | None) -> Node | None:
        """Replace a type alias visible at the node with the type it finally names.

        ``stopped`` is the answer a chain that stops inside the file gives: the parameter
        position and the result-evidence position both pass ``None``, while the declared
        result passes its own written type.
        """
        base = _annotation_base(annotation)
        if annotation is None or base is None:
            return annotation
        target = self._alias_chain(node, annotation, base)
        if target is None:
            return annotation
        if isinstance(target, StoppedScope):
            return stopped
        named = _annotation_base(target)
        if named is None or not _declared_type(_tree_root(node), node_text(named)):
            return annotation
        return target

    def _alias_chain(self, node: Node, annotation: Node, base: Node) -> Node | StoppedScope | None:
        """Follow a type annotation through its alias chain in one iterative walk.

        Each hop advances one cursor. A qualified path resolves from the module its own
        root names, while a bare name resolves from the item lists that are visible where
        the alias is declared. Both cursors record the declaration item they enter, so a
        chain that returns to an item it already passed is a cycle and yields no evidence.
        A hop that leaves the file keeps the final-segment reading its own target never
        confirmed. A hop the file itself owns but no declaration confirms stops the chain
        without evidence, and so does a right-hand side that names the alias's own type
        parameter or no name at all.
        """
        aliases = self._alias_scopes(node)
        seen: set[int] = set()
        step = _initial_step(node, _annotation_path(annotation), base)
        target: Node | None = None
        while True:
            item = _alias_target(aliases, step)
            if item is None:
                return target
            if isinstance(item, StoppedScope) or item.id in seen:
                return StoppedScope()
            seen.add(item.id)
            if item.type != "type_item":
                return field(item, "name")
            next_step = _alias_step(field(item, "type"))
            if next_step is None or _own_type_parameter(item, next_step):
                return StoppedScope()
            target = (
                next_step.name if next_step.name is not None else _annotation_base(next_step.path)
            )
            step = next_step

    def _alias_scopes(self, node: Node) -> RustTypeAliases:
        """Collect one snapshot's scoped type aliases once for every annotation."""
        root = _tree_root(node)
        aliases = self._aliases.get(root.id)
        if aliases is None:
            aliases = _scoped_aliases(root, self._expanded_entries(root))
            self._aliases[root.id] = aliases
        return aliases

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
        """Return a pattern's binding leaves, leaving wildcards, literals and paths out."""
        if node.type in _PATTERNS or _pattern_slot(node):
            return _pattern_names(node)
        return (node,)

    def declares_local(self, node: Node) -> bool:
        current = node
        while current.parent is not None and current.parent.type in _PATTERNS:
            current = current.parent
        parent = current.parent
        return parent is not None and parent.type in _BINDING_OWNERS

    def wrapped_value(self, node: Node) -> Node | None:
        """Reduce transparent wrappers and in-file module paths to the value they name."""
        value = field(node, "value")
        if node.type in self.wrappers and value is not None:
            return value
        if node.type in self.subscripts:
            children = [n for n in node.named_children if n.type not in self.nonvalue_children]
            return children[0] if children else None
        return self._named_value(node)

    def _named_value(self, node: Node) -> Node | None:
        """Reduce turbofish calls and module paths to the declared name they reach."""
        if node.type == "generic_function":
            return field(node, "function")
        if node.type in _PATHS and _module_rooted(node):
            return _path_value(node)
        if node.type in _PATHS and _absolute_path(node):
            return field(node, "name")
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
        """Keyword-rooted and absolute paths name a declaration, not a member lookup."""
        if node.type in _PATHS and (_module_rooted(node) or _absolute_path(node)):
            return False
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
        """Resolve a call target through turbofish and the alias bound at the call site."""
        if node.type == "macro_invocation":
            return field(node, "macro")
        callee = super().call(node)
        if callee is None:
            return None
        name = _call_name(callee)
        if name is None or name.type != "identifier":
            return callee
        return self._aliased_name(name) or callee

    def _aliased_name(self, name: Node) -> Node | None:
        """Resolve an identifier that a keyword-rooted use alias binds at this point."""
        evidence = self._evidence_for(name)
        if evidence is None:
            return None
        declaration = _visible_binding(name, node_text(name), evidence.values)
        if declaration is None or declaration.type != "use_declaration":
            return None
        return _declared_alias(declaration, node_text(name), evidence)

    def _evidence_for(self, node: Node) -> ImportEvidence | None:
        """Reuse the expanded use evidence of the snapshot that owns one node."""
        return self._imports.get(_tree_root(node).id)

    def iteration(self, node: Node) -> tuple[tuple[Node, ...], Node | None]:
        if node.type != "for_expression":
            return (), None
        pattern = field(node, "pattern")
        if pattern is None:
            return (), None
        return _pattern_names(pattern) or (pattern,), field(node, "value")

    def in_annotation(self, node: Node) -> bool:
        """Report a type position, including a keyword path root that names a module."""
        if node.type == "identifier" and _path_root(node):
            return True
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
        """Attribute a keyword-rooted path to its target declaration, not to a local name."""
        if _argument_name_token(node):
            return False
        parent = node.parent
        if (
            parent is not None
            and parent.type in _PATHS
            and field(parent, "name") == node
            and (_module_rooted(parent) or _absolute_path(parent))
        ):
            return False
        if parent is not None and parent.type == "compound_assignment_expr":
            return True
        return super().read(node)

    def call_result(self, call: Node, symbol: Symbol, results: ResultResolver) -> ResultKind:
        """Prove a result from the annotation, or from values resolved in this snapshot."""
        if symbol.annotation is not None:
            return ResultKind.NONE if _unit_annotation(symbol.annotation) else ResultKind.VALUE
        if symbol.value is None or field(symbol.value, "body") is None:
            return ResultKind.UNRESOLVED
        index = results.index_for(symbol.node)
        return ResultKind.VALUE if _proven_values(symbol.value, index) else ResultKind.NONE

    def has_result(self, symbol: Symbol) -> bool:
        """Treat a unit return spelled with comments as the unit value it means."""
        if _unit_annotation(symbol.annotation):
            return False
        return super().has_result(symbol)

    def returned_values(self, node: Node) -> tuple[Node, ...]:
        body = field(node, "body")
        if body is None:
            return ()
        if body.type not in self.blocks:
            return (body,) if _proven_value(body) else ()
        returns = tuple(
            value
            for statement in self._body_nodes(body)
            if statement.type == "return_expression"
            for value in statement.named_children
            if _proven_value(value)
        )
        tail = self._tail(body)
        return (*returns, tail) if tail is not None else returns

    def _tail(self, body: Node) -> Node | None:
        """Return a proven literal, constructor or annotated-call tail of one block."""
        for child in reversed(body.named_children):
            if child.type in self.nonvalue_children or child.type in _ITEMS:
                continue
            return child if _proven_value(child) else None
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
        """Follow volatile and proven unwrap/expect wrappers as value containers."""
        if parent.type in _CONTAINERS | _WRAPPERS:
            return True
        if parent.type == "field_expression":
            return field(parent, "value") == node and _transparent_receiver(parent)
        return parent.type == "call_expression" and _transparent_call(parent)

    def forwarded_assignment(self, node: Node) -> Node | None:
        """Forward a single-assignment local unless an internal capture consumes it."""
        parent = node.parent
        if parent is None:
            return None
        if parent.type in _WRAPPERS:
            return self.forwarded_assignment(parent)
        if parent.type == "let_declaration" and field(parent, "value") == node:
            pattern = field(parent, "pattern")
            return None if pattern is not None and self._internally_captured(pattern) else pattern
        if parent.type in _ASSIGNMENTS and field(parent, "right") == node:
            return field(parent, "left")
        return None

    def _internally_captured(self, pattern: Node) -> bool:
        """Report a binding that an inline capture outside a print macro consumes."""
        if pattern.type != "identifier":
            return False
        evidence = self._evidence_for(pattern)
        return evidence is not None and _internal_capture(
            pattern, node_text(pattern), evidence.values
        )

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
        """Judge erased value types on the binding identity, never on the written text."""
        if self._imported_module(node, context) in _JSON_VALUES:
            return True
        if node.type not in _PATHS:
            return False
        names = QualifiedNames(context.require_index(), RustPathNames())
        return _qualified_path(node, names) in _JSON_VALUES

    def _imported_module(self, node: Node, context: TreeContext) -> str:
        """Read one binding's canonical module from the snapshot's expanded use tree."""
        symbol = context.require_index().resolve(node)
        if symbol is None or symbol.kind != "import":
            return ""
        return self.import_evidence(context).modules.get(symbol.node.id, "")

    def specialized(self, node: Node, context: TreeContext) -> bool:
        return node.type == "generic_function" and not self._broad(node, context)

    def _broad(self, node: Node, context: TreeContext) -> bool:
        return any(self._erased(child, context) for child in walk(node))

    def _erased(self, child: Node, context: TreeContext) -> bool:
        if child.type == "dynamic_type":
            trait = field(child, "trait")
            return trait is not None and node_text(trait).rsplit("::", 1)[-1] == "Any"
        return child.type in _PATHS | {"type_identifier"} and self.dictionary(child, context)

    def interop_group(self) -> str:
        """Rust snapshots never import or read another language's declarations."""
        return "rust"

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
        return self.import_evidence(context).entries

    def configured_import(self, entry: ImportedName, context: TreeContext) -> bool:
        """A configured crate root also covers items imported from that external crate."""
        configured = context.policy.third_party_modules
        root = _module_root(entry.module)
        if root in _MODULES:
            return False
        if entry.module in configured:
            return True
        if root not in configured:
            return False
        return entry.node.id in self.import_evidence(context).external

    def import_target(self, entry: ImportedName, context: TreeContext) -> str:
        """Link a keyword-rooted import to the file-level declaration it names."""
        if _module_root(entry.module) not in _MODULES:
            return super().import_target(entry, context)
        target = _target(entry.node, tuple(entry.module.split("::")))
        if target is None or target.parent is None or target.parent.type != "source_file":
            return ""
        return posixpath.splitext(context.source.path)[0]


def _import_evidence(
    context: TreeContext, declarations: tuple[tuple[Node, tuple[UseEntry, ...]], ...]
) -> ImportEvidence:
    """Expand every use declaration once and resolve the identities its bindings carry."""
    own = posixpath.splitext(context.source.path)[0]
    entries: list[ImportedName] = []
    modules: dict[int, str] = {}
    aliases: dict[int, tuple[tuple[str, str], ...]] = {}
    external: set[int] = set()
    values: dict[int, frozenset[str]] = {}
    type_only: set[int] = set()
    for declaration, expanded in declarations:
        value_names, type_nodes = _import_namespaces(declaration, expanded)
        values[declaration.id] = value_names
        type_only.update(type_nodes)
        local = _scope_modules(declaration)
        root = _root_node(field(declaration, "argument") or declaration)
        aliases[declaration.id] = tuple(
            (entry.name, entry.module) for entry in expanded if not entry.wildcard
        )
        for entry in expanded:
            absolute = _item_absolute(entry.node)
            module = entry.module if absolute else _local_identity(entry.module, local, own)
            if entry.wildcard:
                entries.append(ImportedName(_module_root(module), _module_root(module), entry.node))
                continue
            entries.append(ImportedName(entry.name, module, entry.node, entry.original))
            modules[entry.node.id] = module
            if module == entry.module:
                external.add(entry.node.id)
            entries.extend(_root_binding(root, entry.name, local, own, absolute))
    for module, node in _configured_roots(context):
        entries.append(ImportedName(module, module, node))
    return ImportEvidence(
        tuple(entries), modules, aliases, frozenset(external), values, frozenset(type_only)
    )


def _import_namespaces(
    declaration: Node, expanded: tuple[UseEntry, ...]
) -> tuple[frozenset[str], frozenset[int]]:
    """Split one declaration's imported names into value names and type-only nodes."""
    values = {
        entry.name for entry in expanded if not entry.wildcard and _value_entry(declaration, entry)
    }
    types = {entry.node.id for entry in expanded if not _value_entry(declaration, entry)}
    return frozenset(values), frozenset(types)


def _root_binding(
    root: Node | None,
    name: str,
    local: frozenset[str],
    own: str,
    absolute: bool,
) -> tuple[ImportedName, ...]:
    """Bind the crate root that makes qualified paths resolve to the declaring crate."""
    if root is None:
        return ()
    text = node_text(root)
    if text == name:
        return ()
    module = text if absolute else _local_identity(text, local, own)
    return (ImportedName(text, module, root),)


def _local_identity(module: str, local: frozenset[str], own: str) -> str:
    """Keep a file-declared module's references out of external crate identities."""
    return f"{own}::{module}" if _module_root(module) in local else module


def _configured_roots(context: TreeContext) -> tuple[tuple[str, Node], ...]:
    """Bind every configured crate root once per external use site."""
    configured = {module for module in context.policy.third_party_modules if "::" not in module}
    if not configured:
        return ()
    sites = (
        (node_text(node), node)
        for node in walk(context.root)
        if node.type == "identifier"
        and _qualified_root(node)
        and node_text(node) in configured
        and _root_external(node)
    )
    return tuple(sorted(sites, key=lambda site: (site[0], site[1].start_byte)))


def _root_external(node: Node) -> bool:
    """Report a crate root that names an external crate at this site."""
    return _root_absolute(node) or node_text(node) not in _scope_modules(node)


def _root_absolute(node: Node) -> bool:
    """Report whether a path root was written with a leading ::."""
    parent = node.parent
    return (
        parent is not None
        and parent.type in _PATHS
        and field(parent, "path") is None
        and any(child.type == "::" for child in parent.children)
    )


def _tree_root(node: Node) -> Node:
    root = node
    while root.parent is not None:
        root = root.parent
    return root


def _absolute_path(node: Node) -> bool:
    """Report an absolute path whose leading :: leaves the root segment unnamed."""
    return node.type in _PATHS and field(node, "path") is None


_PROVEN_VALUES = frozenset(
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
    }
)


def _proven_value(node: Node) -> bool:
    """Report a literal, composite value, closure or operator over proven values."""
    while node.type == "parenthesized_expression":
        children = [child for child in node.named_children if child.type not in _COMMENTS]
        if len(children) != 1:
            return False
        node = children[0]
    if node.type in _PROVEN_VALUES:
        return True
    if node.type in {"unary_expression", "binary_expression"}:
        return all(
            _proven_value(child) for child in node.named_children if child.type not in _COMMENTS
        )
    return False


def _proven_values(node: Node, index: SemanticIndex) -> bool:
    """Prove one function body's result from values and resolved in-snapshot calls."""
    body = field(node, "body")
    if body is None:
        return False
    values = list(_body_values(body))
    tail = _tail_value(body)
    if tail is not None:
        values.append(tail)
    return any(_resolved_value(value, index) for value in values)


def _body_values(body: Node) -> tuple[Node, ...]:
    """Collect one body's return operands, never entering a nested function or closure."""
    pending = [body]
    values: list[Node] = []
    while pending:
        node = pending.pop()
        if node.id != body.id and node.type in _FUNCTIONS:
            continue
        if node.type == "return_expression":
            values.extend(child for child in node.named_children if child.type not in _COMMENTS)
        pending.extend(reversed(node.named_children))
    return tuple(values)


def _tail_value(body: Node) -> Node | None:
    if body.type not in {"block"}:
        return body
    for child in reversed(body.named_children):
        if child.type in _COMMENTS or child.type in _ITEMS:
            continue
        return child if child.type != "expression_statement" else None
    return None


def _resolved_value(node: Node, index: SemanticIndex) -> bool:
    """Prove a value expression or a call whose resolved declaration returns a value."""
    value = _parenthesized_value(node)
    if value is None:
        return False
    if _proven_value(value) or value.type == "closure_expression":
        return True
    if value.type in {"unary_expression", "binary_expression"}:
        return _proven_operands(value, index)
    return _proven_call(value, index)


def _proven_operands(node: Node, index: SemanticIndex) -> bool:
    """Require every operand of an operator expression to be a proven value."""
    return all(
        _resolved_value(child, index)
        for child in node.named_children
        if child.type not in _COMMENTS
    )


def _proven_call(node: Node, index: SemanticIndex) -> bool:
    """Prove a plain function call whose resolved declaration returns a value."""
    if node.type != "call_expression":
        return False
    callee = _plain_callee(index.syntax.call(node))
    if callee is None:
        return False
    symbol = index.resolve(callee)
    if symbol is None or symbol.kind != "function" or symbol.annotation is None:
        return False
    return not _unit_annotation(symbol.annotation)


def _call_name(callee: Node | None) -> Node | None:
    """Read a turbofish specialization down to the name it calls."""
    while callee is not None and callee.type == "generic_function":
        callee = field(callee, "function")
    return callee


def _plain_callee(callee: Node | None) -> Node | None:
    """Read a turbofish specialization down to its callee, excluding method receivers."""
    callee = _call_name(callee)
    if callee is None or callee.type == "field_expression":
        return None
    return callee


def _unit_annotation(annotation: Node | None) -> bool:
    """Report a unit or never return type, ignoring wrapping parentheses and comments.

    A type node with its own anonymous comma is a tuple, so ``((),)`` and ``(i32,)`` carry a
    value even though their only named child is the empty type.
    """
    current = annotation
    while current is not None and current.type in {"tuple_type", "parenthesized_type"}:
        if _tuple_comma(current):
            return False
        children = [child for child in current.named_children if child.type not in _COMMENTS]
        current = children[0] if len(children) == 1 else None
    return current is not None and current.type in {"unit_type", "never_type"}


def _tuple_comma(node: Node) -> bool:
    """Report a type node whose own anonymous comma makes it a one-element tuple."""
    return any(child.type == "," for child in node.children)


def _parenthesized_value(node: Node) -> Node | None:
    """Reduce nested parentheses to the single expression they carry."""
    while node.type == "parenthesized_expression":
        children = [child for child in node.named_children if child.type not in _COMMENTS]
        if len(children) != 1:
            return None
        node = children[0]
    return node


def _declared_alias(declaration: Node, name: str, evidence: ImportEvidence) -> Node | None:
    for alias, module in evidence.aliases.get(declaration.id, ()):
        if alias != name or _module_root(module) not in _MODULES:
            continue
        target = _target(declaration, tuple(module.split("::")))
        if target is not None:
            return target
    return None


def _path_value(node: Node) -> Node | None:
    """Resolve a keyword-rooted path to the declaration whose name it reaches."""
    return _path_target(node)


def _transparent_receiver(node: Node) -> bool:
    """Report the receiver slot of a proven unwrap or expect call."""
    call = node.parent
    return call is not None and call.type == "call_expression" and _transparent_call(call)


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


def _member_declaration(node: Node) -> bool:
    """Report an associated function that only its declaring type can reach by name."""
    declarations = node.parent
    owner = declarations.parent if declarations is not None else None
    return (
        declarations is not None
        and declarations.type == "declaration_list"
        and owner is not None
        and owner.type in _MEMBER_OWNERS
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
    """Replace a Self annotation with the impl type unless its owner is a declared type."""
    if annotation is None or not _contains_self(annotation):
        return annotation
    if _declared_outer(node, annotation):
        return annotation
    return _self_annotation(node) or annotation


def _contains_self(annotation: Node) -> bool:
    return any(
        child.type == "type_identifier" and child.text == b"Self" for child in walk(annotation)
    )


def _declared_outer(node: Node, annotation: Node) -> bool:
    """Report whether the annotation's outer type is declared in this file."""
    outer = _annotation_outer(annotation)
    if outer is None:
        return False
    if outer.type == "scoped_type_identifier":
        scope = _type_path_scope(outer)
        return (
            isinstance(scope, ResolvedScope)
            and _type_item_target(outer, scope.container) is not None
        )
    base = field(outer, "type") if outer.type == "generic_type" else None
    return base is not None and _declared_type(_tree_root(node), node_text(base))


def _declared_type(root: Node, name: str) -> bool:
    declared = name.rsplit("::", 1)[-1]
    return any(_type_namespace(child) and _named_item(child, declared) for child in walk(root))


def _scoped_aliases(
    root: Node, entries: tuple[tuple[Node, tuple[UseEntry, ...]], ...]
) -> RustTypeAliases:
    """Collect each scope's type-namespace names and the aliases among them.

    An associated type declared in an ``impl`` or ``trait`` body belongs to that body, so
    it never joins the plain type names of the module around it.
    """
    scopes: dict[int, dict[str, Node]] = {}
    names: dict[int, set[str]] = {}
    for node, scope in _type_declarations(root):
        declared = field(node, "name")
        if declared is None:
            continue
        names.setdefault(scope.id, set()).add(node_text(declared))
        target = field(node, "type") if node.type == "type_item" else None
        if target is not None:
            scopes.setdefault(scope.id, {})[node_text(declared)] = target
    for name, scope, target in _imported_types(entries):
        names.setdefault(scope.id, set()).add(name)
        scopes.setdefault(scope.id, {})[name] = target
    return RustTypeAliases(scopes, {key: frozenset(value) for key, value in names.items()})


def _imported_types(
    entries: tuple[tuple[Node, tuple[UseEntry, ...]], ...],
) -> tuple[tuple[str, Node, Node], ...]:
    """Collect each imported name whose in-file target declares a type.

    A use alias shadows an outer type alias of the same name exactly as a local type
    declaration does, so the annotation around it must follow the imported type.
    """
    imported: list[tuple[str, Node, Node]] = []
    for declaration, expanded in entries:
        if declaration.type != "use_declaration":
            continue
        scope = next(iter(_module_scopes(declaration)), None)
        if scope is None:
            continue
        for entry in expanded:
            target = _imported_type(declaration, entry)
            if target is not None:
                imported.append((entry.name, scope, target))
    return tuple(imported)


def _imported_type(declaration: Node, entry: UseEntry) -> Node | None:
    """Resolve one imported path to the name of an in-file type declaration it reaches."""
    if entry.wildcard:
        return None
    segments = tuple(entry.module.split("::"))
    if not segments or segments[0] not in _MODULES:
        return None
    return next(
        (
            name
            for name in _targets(declaration, segments)
            if name.parent is not None and _type_namespace(name.parent)
        ),
        None,
    )


def _type_declarations(root: Node) -> tuple[tuple[Node, Node], ...]:
    """Collect each type-namespace item with the plain scope that declares it."""
    holders: list[tuple[Node, Node]] = []
    for node in walk(root):
        if not _type_namespace(node):
            continue
        scopes = _module_scopes(node)
        parent = node.parent
        if scopes and parent is not None and parent.id == scopes[0].id:
            holders.append((node, scopes[0]))
    return tuple(holders)


def _initial_step(node: Node, path: Node | None, base: Node) -> _AliasStep:
    """Start a chain at the annotation's own path, or at its bare name and its scopes."""
    if path is not None:
        return _AliasStep(path, None, ())
    return _AliasStep(None, base, _module_scopes(node))


def _alias_step(value: Node | None) -> _AliasStep | None:
    """Read the type one alias names as the cursor that continues the chain."""
    if value is None:
        return None
    path = _annotation_path(value)
    if path is not None:
        return _AliasStep(path, None, ())
    base = _annotation_base(value)
    if base is None:
        return None
    return _AliasStep(None, base, _module_scopes(value))


def _alias_target(aliases: RustTypeAliases, step: _AliasStep) -> Node | StoppedScope | None:
    """Resolve one cursor to the declaration item that owns the type name it spells.

    A qualified cursor whose in-file target scope confirms no declaration stops the chain,
    while one that leaves the file keeps its last segment as the only name it reached.
    """
    if step.path is not None:
        scope = _type_path_scope(step.path)
        base = _annotation_base(step.path)
        if not isinstance(scope, ResolvedScope) or base is None:
            return scope if isinstance(scope, StoppedScope) else None
        item = _type_item_target(step.path, scope.container) or _declaration_item(
            _alias_in_scope(aliases, (scope.container,), node_text(base))
        )
        return item if item is not None else StoppedScope()
    if step.name is None:
        return None
    return _declaration_item(_alias_in_scope(aliases, step.scopes, node_text(step.name)))


def _declaration_item(declared: Node | None) -> Node | None:
    """Return the declaration item one resolved type name belongs to."""
    return declared.parent if declared is not None else None


def _alias_in_scope(aliases: RustTypeAliases, scopes: tuple[Node, ...], name: str) -> Node | None:
    """Return the alias one scope declares, stopping where a scope decides the name.

    A scope that declares the name in any type namespace decides it: only its own alias
    may answer, and an outer alias of the same name stays hidden.
    """
    for scope in scopes:
        declared = aliases.scopes.get(scope.id, {})
        if name in declared:
            return declared[name]
        if name in aliases.declared.get(scope.id, frozenset()):
            return None
    return None


def _own_type_parameter(item: Node, step: _AliasStep) -> bool:
    """Report a right-hand side that only names the alias's own type parameter."""
    return step.name is not None and _declares_type_parameter(item, node_text(step.name))


def _annotation_base(annotation: Node | None) -> Node | None:
    """Return the outer type name of an annotation, looking through references."""
    outer = _annotation_outer(annotation)
    if outer is None:
        return None
    if outer.type == "generic_type":
        return field(outer, "type")
    if outer.type == "scoped_type_identifier":
        return field(outer, "name")
    return outer if outer.type == "type_identifier" else None


def _annotation_outer(annotation: Node | None) -> Node | None:
    """Return the type node an annotation spells, looking through references."""
    outer = annotation
    while outer is not None and outer.type == "reference_type":
        outer = field(outer, "type")
    return outer


def _annotation_path(annotation: Node | None) -> Node | None:
    """Return the qualified type path an annotation spells, looking through references."""
    outer = _annotation_outer(annotation)
    return outer if outer is not None and outer.type == "scoped_type_identifier" else None


def _named_item(item: Node, name: str) -> bool:
    declared = field(item, "name")
    return declared is not None and node_text(declared) == name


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


def _pattern_slot(node: Node) -> bool:
    """Report a node written in the pattern slot of a binding owner."""
    parent = node.parent
    return (
        parent is not None and parent.type in _BINDING_OWNERS and field(parent, "pattern") == node
    )


def _guarded_exterior(node: Node) -> tuple[Node, ...]:
    """Place a guarded clause's own value and else branch outside its bindings."""
    condition = _first_let(field(node, "condition"))
    value = field(condition, "value") if condition is not None else None
    alternative = field(node, "alternative")
    return tuple(part for part in (value, alternative) if part is not None)


def _first_let(condition: Node | None) -> Node | None:
    """Return the first let condition whose value is evaluated outside its bindings."""
    if condition is None:
        return None
    if condition.type == "let_condition":
        return condition
    if condition.type == "let_chain":
        return next(
            (child for child in condition.named_children if child.type == "let_condition"),
            None,
        )
    return None
