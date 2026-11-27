"""Interpret Rust type erasure and unchecked casts with explicit path evidence."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.languages.rust.paths import _qualified_path
from pluvy.parsing.treesitter import field, spelling
from pluvy.policy.type_options import ASSERTION
from pluvy.semantics.aliases import QualifiedNames
from pluvy.semantics.encoding_options import BROAD_TYPE
from pluvy.source import Source

_ANY = frozenset({"Any", "std::any::Any", "core::any::Any", "alloc::any::Any"})
_JSON_VALUE = frozenset({"serde_json::Value", "serde_json::value::Value"})
_TRANSMUTE = frozenset(
    {
        "std::mem::transmute",
        "core::mem::transmute",
        "std::mem::transmute_copy",
        "core::mem::transmute_copy",
    }
)
_TYPES = frozenset({"type_identifier", "scoped_type_identifier"})
_CALLEE_NAMES = frozenset({"identifier", "scoped_identifier"})
_CALLEES = frozenset({"call_expression", "generic_function"})


@dataclass(frozen=True)
class RustTypeChecks:
    """Keep type-name resolution at the Rust grammar boundary."""

    context: TreeContext
    names: QualifiedNames

    def issue(self, node: Node, source: Source) -> tuple[str, str] | None:
        if node.type == "dynamic_type":
            return self._dynamic(node)
        if node.type in _TYPES:
            return self._value(node)
        if node.type == "type_cast_expression":
            return self._cast(node, source)
        return self._transmute(node)

    def _dynamic(self, node: Node) -> tuple[str, str] | None:
        trait = field(node, "trait")
        if trait is not None and _qualified_path(trait, self.names) in _ANY:
            return BROAD_TYPE.name, "Use a concrete contract instead of dyn Any"
        return None

    def _value(self, node: Node) -> tuple[str, str] | None:
        parent = node.parent
        if parent is not None and parent.type == "scoped_type_identifier":
            return None
        if _qualified_path(node, self.names) in _JSON_VALUE or self._variant(node) in _JSON_VALUE:
            return BROAD_TYPE.name, "Use a concrete contract instead of serde_json::Value"
        return None

    def _variant(self, node: Node) -> str:
        """Spell the path of a variant constructor such as serde_json::Value::Null."""
        parent = node.parent
        if parent is None or parent.type != "scoped_identifier":
            return ""
        return _qualified_path(parent, self.names)

    def _cast(self, node: Node, source: Source) -> tuple[str, str] | None:
        target = field(node, "type")
        if target is None or target.type != "pointer_type":
            return None
        message = (
            f"Preserve or validate the contract instead of casting to {spelling(target, source)}"
        )
        return ASSERTION.name, message

    def _transmute(self, node: Node) -> tuple[str, str] | None:
        """Flag transmute at its call sites, never the import that names it."""
        parent = node.parent
        if node.type not in _CALLEE_NAMES or _callee_slot(parent) != node:
            return None
        if _qualified_path(node, self.names) in _TRANSMUTE:
            return ASSERTION.name, "Preserve or validate the contract instead of transmuting it"
        return None


def _callee_slot(parent: Node | None) -> Node | None:
    """Return the callee node when the parent is a call or turbofish wrapper."""
    if parent is None or parent.type not in _CALLEES:
        return None
    return field(parent, "function")
