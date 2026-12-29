"""Rust lexical scopes, bindings, parameters, receivers and assignment targets."""

from typing import TYPE_CHECKING

from tree_sitter import Node

from pluvy.languages.rust.consumed_fields import RustConsumedFields
from pluvy.languages.rust.patterns import _pattern_names
from pluvy.languages.rust.session_evidence import _tree_root
from pluvy.languages.semantic_nodes import SemanticNodes
from pluvy.parsing.treesitter import field, node_text
from pluvy.semantics.index import SemanticIndex

if TYPE_CHECKING:
    from collections.abc import Callable

    from pluvy.languages.rust.bindings import RustScopeNames
    from pluvy.languages.rust.captures import RustCaptureEvidence
    from pluvy.languages.rust.imports import ImportEvidence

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


class RustBindingSyntax(SemanticNodes):
    """Resolve Rust lexical scopes, bindings, parameters and assignment targets."""

    if TYPE_CHECKING:
        _evidence_for: Callable[[Node], ImportEvidence | None]
        capture_evidence: Callable[[Node], RustCaptureEvidence]
        scope_names: Callable[[Node], RustScopeNames]

    def consumed_fields(self, index: SemanticIndex) -> frozenset[int]:
        """Count derived, destructured and inline-captured reads of this snapshot."""
        consumed = RustConsumedFields(index).used_declarations()
        return consumed | self.capture_evidence(index.context.root).captured_bindings(index)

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

    def iteration(self, node: Node) -> tuple[tuple[Node, ...], Node | None]:
        if node.type != "for_expression":
            return (), None
        pattern = field(node, "pattern")
        if pattern is None:
            return (), None
        return _pattern_names(pattern) or (pattern,), field(node, "value")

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
        return evidence is not None and self.capture_evidence(_tree_root(pattern)).internal_capture(
            pattern, node_text(pattern), evidence.values, self.scope_names(_tree_root(pattern))
        )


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
