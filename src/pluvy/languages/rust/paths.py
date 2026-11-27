"""Spelling of Rust paths through import aliases and transparent expressions."""

from tree_sitter import Node

from pluvy.languages.alias_syntax import GrammarNames
from pluvy.parsing.treesitter import field, node_text
from pluvy.semantics.aliases import QualifiedNames

_PATHS = frozenset({"scoped_identifier", "scoped_type_identifier"})
_WRAPPERS = frozenset({"reference_expression", "try_expression", "await_expression"})


class RustPathNames(GrammarNames):
    """Resolve turbofish callees, crate roots and explicit import bindings."""

    builtins = frozenset[str]()

    def transparent(self, node: Node) -> Node | None:
        if node.type == "generic_function":
            return field(node, "function")
        return super().transparent(node)


def _qualified_path(
    node: Node | None, names: QualifiedNames, seen: frozenset[int] = frozenset()
) -> str:
    """Spell a callee or type path such as serde_json::to_string from its bindings."""
    if node is None or node.id in seen:
        return ""
    transparent = names.syntax.transparent(node)
    if transparent is not None:
        return _qualified_path(transparent, names, seen | {node.id})
    if node.type == "call_expression":
        return _callee(node, names, seen | {node.id})
    if node.type in _WRAPPERS:
        return _qualified_path(field(node, "value"), names, seen | {node.id})
    if node.type in _PATHS:
        return _scoped(node, names, seen | {node.id})
    if node.type == "field_expression":
        return _member(node, names, seen | {node.id})
    return _root(node, names, seen | {node.id})


def _scoped(node: Node, names: QualifiedNames, seen: frozenset[int]) -> str:
    prefix = _qualified_path(field(node, "path"), names, seen)
    name = field(node, "name")
    return f"{prefix}::{node_text(name)}" if prefix and name is not None else ""


def _member(node: Node, names: QualifiedNames, seen: frozenset[int]) -> str:
    prefix = _qualified_path(field(node, "value"), names, seen)
    member = field(node, "field")
    return f"{prefix}.{node_text(member)}" if prefix and member is not None else ""


def _callee(call: Node, names: QualifiedNames, seen: frozenset[int]) -> str:
    path = _qualified_path(field(call, "function"), names, seen)
    return f"{path}()" if path else ""


def _root(node: Node, names: QualifiedNames, seen: frozenset[int]) -> str:
    symbol = names.index.resolve(node)
    if symbol is None:
        name = node_text(node)
        if node.type == "type_identifier" or _path_root(node) or names.syntax.builtin(name):
            return name
        return ""
    imported = names.imports.get(symbol.node.id)
    if imported is not None:
        return names.syntax.imported(imported)
    value = names.assigned(node)
    return _qualified_path(value, names, seen) if value is not None else ""


def _path_root(node: Node) -> bool:
    parent = node.parent
    return parent is not None and parent.type in _PATHS and field(parent, "path") == node
