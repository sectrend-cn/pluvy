"""Spelling of Rust paths through import aliases and transparent expressions."""

from typing import Protocol, runtime_checkable

from tree_sitter import Node

from pluvy.languages.alias_syntax import GrammarNames
from pluvy.languages.rust.captures import _token_groups
from pluvy.languages.rust.imports import COMMENTS, PATHS
from pluvy.parsing.treesitter import field, node_text
from pluvy.semantics.aliases import QualifiedNames
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ImportedName

_PATHS = PATHS
_WRAPPERS = frozenset(
    {
        "parenthesized_expression",
        "reference_expression",
        "try_expression",
        "await_expression",
        "type_cast_expression",
    }
)
TRANSPARENT_CALLS = {"unwrap": 0, "expect": 1}
_COMMENTS = COMMENTS
_SPELLING_STEPS = 64


@runtime_checkable
class ImportedEntryOwner(Protocol):
    """Expose the first import binding of one syntax adapter."""

    def imported_entry(
        self, index: SemanticIndex, node_id: int, name: str
    ) -> ImportedName | None: ...


class RustPathNames(GrammarNames):
    """Resolve turbofish callees, crate roots and explicit import bindings."""

    builtins = frozenset[str]()

    def transparent(self, node: Node) -> Node | None:
        if node.type == "generic_function":
            return field(node, "function")
        return super().transparent(node)

    def imported(self, entry: ImportedName) -> str:
        """An imported binding keeps the canonical path of the item it names."""
        return entry.module


def _argument_count(node: Node | None) -> int:
    """Count top-level arguments in a call's argument list or a macro token tree."""
    if node is None:
        return 0
    if node.type == "token_tree":
        return len(_token_groups(node))
    return sum(1 for child in node.named_children if child.type not in _COMMENTS)


def _transparent_call(node: Node) -> bool:
    """Report a call Rust treats as a transparent unwrap or expect wrapper."""
    if node.type != "call_expression":
        return False
    callee = field(node, "function")
    if callee is None or callee.type != "field_expression":
        return False
    member = field(callee, "field")
    if member is None or node_text(member) not in TRANSPARENT_CALLS:
        return False
    return _argument_count(field(node, "arguments")) == TRANSPARENT_CALLS[node_text(member)]


def _qualified_path(node: Node | None, names: QualifiedNames, steps: int = 0) -> str:
    """Spell a callee or type path such as serde_json::to_string from its bindings.

    Each syntax or alias step counts against a fixed budget, so a cycle or an alias chain
    longer than the budget yields no spelling instead of exhausting the interpreter stack.
    """
    if node is None or steps >= _SPELLING_STEPS:
        return ""
    transparent = names.syntax.transparent(node)
    if transparent is not None:
        return _qualified_path(transparent, names, steps + 1)
    if node.type == "call_expression":
        return _callee(node, names, steps + 1)
    if node.type in _WRAPPERS:
        return _qualified_path(_unique(node), names, steps + 1)
    if node.type in _PATHS:
        return _scoped(node, names, steps + 1)
    if node.type == "field_expression":
        return _member(node, names, steps + 1)
    return _root(node, names, steps + 1)


def _scoped(node: Node, names: QualifiedNames, steps: int) -> str:
    prefix = _qualified_path(field(node, "path"), names, steps)
    name = field(node, "name")
    if name is None:
        return prefix
    return f"{prefix}::{node_text(name)}" if prefix else node_text(name)


_IGNORED = _COMMENTS | {"mutable_specifier"}


def _unique(node: Node) -> Node | None:
    """Return the single value a transparent wrapper carries, whatever its field name."""
    children = [child for child in node.named_children if child.type not in _IGNORED]
    return children[0] if len(children) == 1 else None


def _member(node: Node, names: QualifiedNames, steps: int) -> str:
    prefix = _qualified_path(field(node, "value"), names, steps)
    member = field(node, "field")
    return f"{prefix}.{node_text(member)}" if prefix and member is not None else ""


def _callee(call: Node, names: QualifiedNames, steps: int) -> str:
    """Spell a call, keeping a transparent unwrap or expect wrapper out of the identity."""
    callee = field(call, "function")
    if callee is not None and callee.type == "field_expression" and _transparent_call(call):
        return _qualified_path(field(callee, "value"), names, steps + 1)
    path = _qualified_path(callee, names, steps)
    return f"{path}()" if path else ""


def _root(node: Node, names: QualifiedNames, steps: int) -> str:
    """Resolve a root segment, choosing the imported entry that owns this binding."""
    symbol = names.index.resolve(node)
    if symbol is None:
        name = node_text(node)
        if node.type == "type_identifier" or _path_root(node) or names.syntax.builtin(name):
            return name
        return ""
    imported = _imported_entry(names, symbol.node.id, symbol.name)
    if imported is not None:
        return names.syntax.imported(imported)
    value = names.assigned(node)
    return _qualified_path(value, names, steps) if value is not None else ""


def _imported_entry(names: QualifiedNames, node_id: int, name: str) -> ImportedName | None:
    """Select the import binding by node and name; configured roots share one policy node."""
    syntax = names.index.syntax
    if isinstance(syntax, ImportedEntryOwner):
        return syntax.imported_entry(names.index, node_id, name)
    return next(
        (
            entry
            for entry in names.index.import_entries()
            if entry.node.id == node_id and entry.name == name
        ),
        None,
    )


def _path_root(node: Node) -> bool:
    parent = node.parent
    return parent is not None and parent.type in _PATHS and field(parent, "path") == node
