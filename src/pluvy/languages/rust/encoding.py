"""Rust serializer identities, macro arguments and terminal output APIs."""

from tree_sitter import Node

from pluvy.languages.encoding_syntax import GrammarEncoding
from pluvy.languages.rust.paths import RustPathNames, _qualified_path
from pluvy.parsing.treesitter import field, node_text
from pluvy.semantics.aliases import QualifiedNames
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ParameterSlot

_WRAPPERS = frozenset(
    {"reference_expression", "try_expression", "await_expression", "type_cast_expression"}
)
_SKIPPED = frozenset({"string_literal", "raw_string_literal", "line_comment", "block_comment"})
_MACROS = frozenset({"println", "print", "eprintln", "eprint"})
_SLOTS = {
    **{
        f"std::io::{stream}(){lock}.{method}": 0
        for stream in ("stdout", "stderr")
        for lock in ("", ".lock()")
        for method in ("write_all", "write", "writeln")
    },
    **{f"std::io::Write::{method}": 1 for method in ("write_all", "write", "writeln")},
    "std::fs::write": 1,
    "std::fs::File::create().write_all": 0,
    "std::fs::File::create().write": 0,
}


class RustEncodingSyntax(GrammarEncoding):
    """Recognize serde_json paths, standard streams and print macros."""

    names = RustPathNames()
    encoders = frozenset(
        {
            "serde_json::to_string",
            "serde_json::to_string_pretty",
            "serde_json::to_vec",
            "serde_json::to_value",
        }
    )
    decoders = frozenset(
        {
            "serde_json::from_str",
            "serde_json::from_slice",
            "serde_json::from_value",
            "serde_json::from_reader",
        }
    )
    argument_wrappers = GrammarEncoding.argument_wrappers | _WRAPPERS

    def qualified(self, callee: Node, names: QualifiedNames) -> str:
        return _qualified_path(callee, names)

    def consumer(self, node: Node, index: SemanticIndex) -> Node | None:
        parent = node.parent
        while parent is not None and parent.type in self.argument_wrappers:
            parent = parent.parent
        if parent is None:
            return None
        if parent.type == "token_tree":
            return field(parent.parent, "macro") if parent.parent is not None else None
        if parent.type == "arguments" and parent.parent is not None:
            return index.syntax.call(parent.parent)
        return None

    def argument(self, callee: Node, value: Node) -> ParameterSlot | None:
        invocation = self.invocation(callee)
        tree = self._tree(invocation)
        if tree is None:
            return super().argument(callee, value)
        return self._slot(tree, value)

    def terminal(self, callee: Node, value: Node, names: QualifiedNames) -> bool:
        parent = callee.parent
        if parent is not None and parent.type == "macro_invocation":
            return node_text(callee) in _MACROS
        position = _SLOTS.get(self.qualified(callee, names))
        if position is None:
            return False
        slot = self.argument(callee, value)
        return slot is not None and slot.kind == "positional" and slot.position == position

    def _tree(self, invocation: Node | None) -> Node | None:
        if invocation is None or invocation.type != "macro_invocation":
            return None
        return next(
            (child for child in invocation.named_children if child.type == "token_tree"), None
        )

    def _slot(self, tree: Node, value: Node) -> ParameterSlot | None:
        """Position macro arguments after the format string, never guessing through nesting."""
        position = 0
        for child in tree.named_children:
            if child.type in _SKIPPED:
                continue
            if self._contains(child, value):
                return ParameterSlot("positional", position=position)
            position += 1
        return None
