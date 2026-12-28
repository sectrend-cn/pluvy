"""Interpret Rust type erasure and unchecked casts with explicit path evidence."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.external_semantics.declarations import ErasedType
from pluvy.external_semantics.selection import IndexedDeclaration
from pluvy.languages.rust.imports import PATHS
from pluvy.languages.rust.paths import RustPathNames, _qualified_path
from pluvy.languages.rust.syntax import _children
from pluvy.parsing.treesitter import field, spelling
from pluvy.policy.type_options import ASSERTION
from pluvy.semantics.aliases import QualifiedNames
from pluvy.semantics.encoding_options import BROAD_TYPE
from pluvy.source import Source

_ANY = frozenset({"Any", "std::any::Any", "core::any::Any", "alloc::any::Any"})
_TRANSMUTE = frozenset(
    {
        "std::mem::transmute",
        "core::mem::transmute",
        "std::mem::transmute_copy",
        "core::mem::transmute_copy",
    }
)
_TYPES = frozenset({"type_identifier", "scoped_type_identifier"})
_PATHS = PATHS
_CALLEE_NAMES = frozenset({"identifier", "scoped_identifier"})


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
        if node.type == "identifier":
            return self._imported_value(node) or self._transmute(node)
        if node.type == "type_cast_expression":
            return self._cast(node, source)
        if node.type in _PATHS:
            return self._path_value(node) or self._transmute(node)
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
        entry = _erased_type_name(node, self.names, self.context)
        if entry is not None:
            return BROAD_TYPE.name, f"Use a concrete contract instead of {entry.declaration.name}"
        return None

    def _path_value(self, node: Node) -> tuple[str, str] | None:
        """Flag qualified expressions and variant constructors that name the erased value."""
        if _import_path(node):
            return None
        entry = _erased_type_name(node, self.names, self.context)
        if entry is not None:
            return BROAD_TYPE.name, f"Use a concrete contract instead of {entry.declaration.name}"
        return None

    def _imported_value(self, node: Node) -> tuple[str, str] | None:
        """Flag an imported alias used as the first segment of a variant path."""
        parent = node.parent
        if parent is None or parent.type != "scoped_identifier":
            return None
        if field(parent, "path") != node:
            return None
        return self._path_value(node)

    def _cast(self, node: Node, source: Source) -> tuple[str, str] | None:
        target = _cast_target(node)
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


def _erased_type_path(path: str, context: TreeContext) -> IndexedDeclaration[ErasedType] | None:
    entry = (
        context.require_external_semantics()
        .for_language(context.source.language)
        .erased_types.get(path)
    )
    if entry is not None and entry.key is not None:
        context.record_external_semantic_match(entry.key)
    return entry


def _erased_type_name(
    node: Node, names: QualifiedNames, context: TreeContext
) -> IndexedDeclaration[ErasedType] | None:
    return _erased_type_path(_qualified_path(node, names), context)


def _erased_type(
    node: Node, context: TreeContext, imported: str = ""
) -> IndexedDeclaration[ErasedType] | None:
    if imported:
        return _erased_type_path(imported, context)
    if node.type in _PATHS:
        names = QualifiedNames(context.require_index(), RustPathNames())
        return _erased_type_path(_qualified_path(node, names), context)
    return None


def _cast_target(node: Node) -> Node | None:
    """Read a cast target through single-element or parenthesized wrappers."""
    current = field(node, "type")
    while current is not None and current.type in {"tuple_type", "parenthesized_type"}:
        if any(child.type == "," for child in current.children):
            return None
        children = _children(current)
        if len(children) != 1:
            return None
        current = children[0]
    return current


def _import_path(node: Node) -> bool:
    """Report whether a path only names the binding a use declaration introduces."""
    current = node.parent
    while current is not None:
        if current.type == "use_declaration":
            return True
        if current.type in {"function_item", "block", "source_file"}:
            return False
        current = current.parent
    return False


def _callee_slot(parent: Node | None) -> Node | None:
    """Return the callee name node only where a call actually invokes it."""
    if parent is None:
        return None
    if parent.type == "call_expression":
        return field(parent, "function")
    if parent.type != "generic_function":
        return None
    call = parent.parent
    if call is None or call.type != "call_expression" or field(call, "function") != parent:
        return None
    return field(parent, "function")
