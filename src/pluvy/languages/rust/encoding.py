"""Rust serializer identities, macro arguments and terminal output APIs."""

import re

from tree_sitter import Node

from pluvy.languages.encoding_syntax import GrammarEncoding
from pluvy.languages.rust.paths import RustPathNames, _qualified_path
from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.aliases import QualifiedNames
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ParameterSlot, Symbol

_WRAPPERS = frozenset(
    {"reference_expression", "try_expression", "await_expression", "type_cast_expression"}
)
_FORMATS = frozenset({"string_literal", "raw_string_literal"})
_COMMENTS = frozenset({"line_comment", "block_comment"})
_MACROS = frozenset({"println", "print", "eprintln", "eprint"})
_SLOTS = {
    **{
        f"std::io::{stream}(){lock}.{method}": 0
        for stream in ("stdout", "stderr")
        for lock in ("", ".lock()")
        for method in ("write_all", "write", "writeln")
    },
    "std::fs::write": 1,
    "std::fs::File::create().write_all": 0,
    "std::fs::File::create().write": 0,
}


class RustEncodingSyntax(GrammarEncoding):
    """Recognize serde_json paths, proven standard streams and print macros."""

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
        """Locate the call, macro or print capture that receives an encoded value."""
        direct = self._direct_consumer(node, index)
        return direct if direct is not None else self._captured_consumer(node, index)

    def argument(self, callee: Node, value: Node) -> ParameterSlot | None:
        invocation = self.invocation(callee)
        tree = self._tree(invocation)
        if tree is not None and invocation is not None:
            return self._macro_slot(invocation, tree, value)
        return self._call_slot(callee, value)

    def terminal(self, callee: Node, value: Node, names: QualifiedNames) -> bool:
        parent = callee.parent
        if parent is not None and parent.type == "macro_invocation":
            if not self._print_macro(node_text(callee), names.index):
                return False
            return self._print_argument(parent, value) or self._captured_value(value, names.index)
        position = _SLOTS.get(self.qualified(callee, names))
        if position is None:
            return False
        slot = self.argument(callee, value)
        return slot is not None and slot.kind == "positional" and slot.position == position

    def _direct_consumer(self, node: Node, index: SemanticIndex) -> Node | None:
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

    def _captured_consumer(self, node: Node, index: SemanticIndex) -> Node | None:
        """Treat an encoded value read only by an inline print capture as reaching output."""
        symbol = self._captured_symbol(node, index)
        if symbol is None or symbol.reads:
            return None
        return self._print_capture(index, symbol.name)

    def _captured_value(self, node: Node, index: SemanticIndex) -> bool:
        """Report whether a bound encoder result is only read by an inline format capture."""
        symbol = self._captured_symbol(node, index)
        return (
            symbol is not None
            and not symbol.reads
            and self._print_capture(index, symbol.name) is not None
        )

    def _captured_symbol(self, node: Node, index: SemanticIndex) -> Symbol | None:
        current = node
        parent = current.parent
        while parent is not None and parent.type in self.argument_wrappers:
            current = parent
            parent = current.parent
        if parent is None or parent.type != "let_declaration" or field(parent, "value") != current:
            return None
        pattern = field(parent, "pattern")
        symbol = index.resolve(pattern) if pattern is not None else None
        return symbol if symbol is not None and symbol.kind == "variable" else None

    def _print_macro(self, name: str, index: SemanticIndex) -> bool:
        """Require an unshadowed print macro, since a local macro_rules item replaces it."""
        return name in _MACROS and not _redefined(index.context.root, name)

    def _print_capture(self, index: SemanticIndex, name: str) -> Node | None:
        for node in walk(index.context.root):
            if not name or node.type != "macro_invocation" or not _captures_value(node, name):
                continue
            macro = field(node, "macro")
            if macro is not None and self._print_macro(node_text(macro), index):
                return macro
        return None

    def _tree(self, invocation: Node | None) -> Node | None:
        if invocation is None or invocation.type != "macro_invocation":
            return None
        return next(
            (child for child in invocation.named_children if child.type == "token_tree"), None
        )

    def _print_argument(self, invocation: Node, value: Node) -> bool:
        """Require a print argument to be the value itself, never a derived expression."""
        tree = self._tree(invocation)
        if tree is None:
            return False
        return any(
            len(group) == 1 and group[0].id == value.id
            for group in self._format_arguments(invocation, tree)
        )

    def _macro_slot(self, invocation: Node, tree: Node, value: Node) -> ParameterSlot | None:
        """Position macro arguments after the leading format string, by top-level argument."""
        return self._slot(self._format_arguments(invocation, tree), value)

    def _format_arguments(self, invocation: Node, tree: Node) -> tuple[tuple[Node, ...], ...]:
        """Drop the leading format string of a print macro and keep every other argument."""
        groups = self._groups(tree)
        macro = field(invocation, "macro")
        if (
            macro is not None
            and node_text(macro) in _MACROS
            and groups
            and all(child.type in _FORMATS for child in groups[0])
        ):
            return groups[1:]
        return groups

    def _call_slot(self, callee: Node, value: Node) -> ParameterSlot | None:
        call = self.invocation(callee)
        arguments = field(call, "arguments") if call is not None else None
        return self._slot(self._groups(arguments), value) if arguments is not None else None

    def _slot(self, groups: tuple[tuple[Node, ...], ...], value: Node) -> ParameterSlot | None:
        for position, group in enumerate(groups):
            if any(self._contains(child, value) for child in group):
                return ParameterSlot("positional", position=position)
        return None

    def _groups(self, container: Node) -> tuple[tuple[Node, ...], ...]:
        """Group top-level comma separated arguments, skipping comments."""
        groups: list[list[Node]] = [[]]
        for child in container.children:
            if not child.is_named:
                if child.type == ",":
                    groups.append([])
                continue
            if child.type not in _COMMENTS:
                groups[-1].append(child)
        return tuple(tuple(group) for group in groups if group)


def _redefined(root: Node, name: str) -> bool:
    """Report a local macro_rules item that replaces a standard print macro."""
    return any(
        node.type == "macro_definition" and _defined_name(node) == name for node in walk(root)
    )


def _defined_name(node: Node) -> str:
    declared = field(node, "name")
    return node_text(declared) if declared is not None else ""


def _captures_value(node: Node, name: str) -> bool:
    tree = next((child for child in node.named_children if child.type == "token_tree"), None)
    if tree is None:
        return False
    literal = next((child for child in tree.named_children if child.type in _FORMATS), None)
    if literal is None:
        return False
    return re.search(r"\{" + re.escape(name) + r"[^}]*\}", node_text(literal)) is not None
