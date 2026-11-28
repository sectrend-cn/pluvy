"""Rust serializer identities, macro arguments and terminal output APIs."""

from collections.abc import Sequence

from tree_sitter import Node

from pluvy.languages.encoding_syntax import GrammarEncoding
from pluvy.languages.rust.captures import (
    _capture_names,
    _enclosing_function,
    _format_string,
    _named_argument,
    _positional_arguments,
    _scope_nodes,
    _token_groups,
)
from pluvy.languages.rust.captures import (
    _captures_name as _captures_value,
)
from pluvy.languages.rust.imports import COMMENTS
from pluvy.languages.rust.paths import (
    TRANSPARENT_CALLS as _TRANSPARENT_CALLS,
)
from pluvy.languages.rust.paths import (
    RustPathNames,
    _argument_count,
    _qualified_path,
    _transparent_call,
)
from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.aliases import QualifiedNames
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ParameterSlot, Symbol

_WRAPPERS = frozenset(
    {
        "parenthesized_expression",
        "reference_expression",
        "try_expression",
        "await_expression",
        "type_cast_expression",
    }
)
_FORMATS = frozenset({"string_literal", "raw_string_literal"})
_COMMENTS = COMMENTS
_MACROS = frozenset({"println", "print", "eprintln", "eprint"})
_WRITE_METHODS = frozenset({"write", "write_all"})
_STREAMS = frozenset(
    {f"std::io::{stream}(){lock}" for stream in ("stdout", "stderr") for lock in ("", ".lock()")}
)
_SLOTS = {
    **{f"{stream}.{method}": 0 for stream in _STREAMS for method in _WRITE_METHODS},
    "std::fs::write": 1,
    "std::fs::File::create().write_all": 0,
    "std::fs::File::create().write": 0,
}
_RECEIVER_WRITES = {f"std::io::Write::{method}": 1 for method in _WRITE_METHODS}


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
            return self._macro_terminal(parent, callee, value, names)
        return self._api_terminal(callee, value, names)

    def _macro_terminal(
        self, invocation: Node, callee: Node, value: Node, names: QualifiedNames
    ) -> bool:
        """Accept a print macro that carries the value itself or captures it inline."""
        if not self._print_macro(node_text(callee), names.index):
            return False
        return self._print_argument(invocation, value) or self._captured_value(value, names.index)

    def _api_terminal(self, callee: Node, value: Node, names: QualifiedNames) -> bool:
        """Accept a proven output API whose payload slot holds this value."""
        slot = self.argument(callee, value)
        if slot is None or slot.kind != "positional":
            return False
        path = self._path(callee, names)
        receiver_position = _RECEIVER_WRITES.get(path)
        if receiver_position is not None:
            return slot.position == receiver_position and self._write_receiver(callee, names)
        return _SLOTS.get(path) == slot.position

    def _path(self, callee: Node, names: QualifiedNames) -> str:
        path = self.qualified(callee, names)
        return path or self._receiver_path(callee, names)

    def _receiver_path(self, callee: Node, names: QualifiedNames) -> str:
        """Rebuild the identity of a member call whose receiver is a local handle."""
        if callee.type != "field_expression":
            return ""
        value, member = field(callee, "value"), field(callee, "field")
        if value is None or member is None:
            return ""
        assigned = names.value(value)
        if assigned is None or assigned.id == value.id:
            return ""
        base = _qualified_path(assigned, names)
        return f"{base}.{node_text(member)}" if base else ""

    def _write_receiver(self, callee: Node, names: QualifiedNames) -> bool:
        """Require the second argument of an explicit write to a proven standard stream."""
        receiver = self._first_argument(callee)
        return receiver is not None and _qualified_path(_unwrapped(receiver), names) in _STREAMS

    def _first_argument(self, callee: Node) -> Node | None:
        call = self.invocation(callee)
        arguments = field(call, "arguments") if call is not None else None
        groups = self._groups(arguments) if arguments is not None else ()
        return groups[0][0] if groups and len(groups[0]) == 1 else None

    def _direct_consumer(self, node: Node, index: SemanticIndex) -> Node | None:
        parent = self._climb(node).parent
        if parent is None:
            return None
        if parent.type == "token_tree":
            return self._nested_macro(parent)
        if parent.type == "arguments" and parent.parent is not None:
            return index.syntax.call(parent.parent)
        return None

    def _nested_macro(self, tree: Node) -> Node | None:
        """Locate the macro that owns a possibly parenthesized token tree."""
        owner = tree.parent
        while owner is not None and owner.type == "token_tree":
            owner = owner.parent
        if owner is None or owner.type != "macro_invocation":
            return None
        return field(owner, "macro")

    def _climb(self, node: Node) -> Node:
        """Climb transparent wrappers, parentheses and unwrap/expect calls."""
        current = node
        while current.parent is not None:
            parent = current.parent
            if parent.type in self.argument_wrappers:
                current = parent
                continue
            if (
                parent.type == "field_expression"
                and field(parent, "value") == current
                and _transparent_receiver(parent)
            ):
                current = parent
                continue
            if parent.type == "call_expression" and _transparent_call(parent):
                current = parent
                continue
            return current
        return current

    def _captured_consumer(self, node: Node, index: SemanticIndex) -> Node | None:
        """Treat an encoded value whose captures all reach print macros as reaching output."""
        captures = self._captures_of(node, index)
        return captures[0][1] if captures else None

    def _captured_value(self, node: Node, index: SemanticIndex) -> bool:
        """Report whether every capture and read of a bound encoder result reaches output."""
        return bool(self._captures_of(node, index))

    def _captures_of(self, node: Node, index: SemanticIndex) -> tuple[tuple[str, Node], ...]:
        """Return the captures of one binding only when every use reaches a print macro."""
        symbol = self._captured_symbol(node, index)
        if symbol is None:
            return ()
        captures = self._captures(index, symbol)
        if not captures or not all(self._print_macro(name, index) for name, _ in captures):
            return ()
        return captures if all(self._print_read(read, index) for read in symbol.reads) else ()

    def _print_read(self, read: Node, index: SemanticIndex) -> bool:
        """Require one read of the binding to be a direct print macro argument."""
        consumer = self.consumer(read, index)
        if consumer is None or consumer.parent is None:
            return False
        if consumer.parent.type != "macro_invocation":
            return False
        return self._print_macro(node_text(consumer), index) and self._print_argument(
            consumer.parent, read
        )

    def _captures(self, index: SemanticIndex, symbol: Symbol) -> tuple[tuple[str, Node], ...]:
        """Return the macro and callee behind every capture of one binding in its function."""
        scope = _enclosing_function(symbol.node) or index.context.root
        return tuple(
            (node_text(macro), macro)
            for node in _scope_nodes(scope)
            if node.type == "macro_invocation"
            for macro in (field(node, "macro"),)
            if macro is not None
            and _captures_value(node, symbol.name)
            and self._captures_binding(index, node, symbol)
        )

    def _captures_binding(self, index: SemanticIndex, node: Node, symbol: Symbol) -> bool:
        """Require the captured name to resolve to this binding at the capture point."""
        resolved = index.lookup(symbol.name, index.locations.get(node.id, 0))
        return resolved is not None and resolved.node.id == symbol.node.id

    def _captured_symbol(self, node: Node, index: SemanticIndex) -> Symbol | None:
        current = self._climb(node)
        parent = current.parent
        if parent is None or parent.type != "let_declaration" or field(parent, "value") != current:
            return None
        pattern = field(parent, "pattern")
        symbol = index.resolve(pattern) if pattern is not None else None
        if symbol is None or symbol.kind != "variable" or len(symbol.writes) != 1:
            return None
        return symbol

    def _print_macro(self, name: str, index: SemanticIndex) -> bool:
        """Require an unshadowed print macro, since a local macro_rules item replaces it."""
        return name in _MACROS and not _redefined(index.context.root, name)

    def _tree(self, invocation: Node | None) -> Node | None:
        if invocation is None or invocation.type != "macro_invocation":
            return None
        return next(
            (child for child in invocation.named_children if child.type == "token_tree"), None
        )

    def _print_argument(self, invocation: Node, value: Node) -> bool:
        """Require a print argument to carry the value itself, never a derived expression."""
        tree = self._tree(invocation)
        if tree is None:
            return False
        format_string = _format_string(invocation)
        return any(
            _direct_group(group, value) or _named_group(group, value, format_string, position)
            for position, group in enumerate(self._format_arguments(invocation, tree))
        )

    def _macro_slot(self, invocation: Node, tree: Node, value: Node) -> ParameterSlot | None:
        """Position macro arguments after the leading format string, by top-level argument."""
        for position, group in enumerate(self._format_arguments(invocation, tree)):
            if any(self._contains(child, value) for child in group):
                return (
                    ParameterSlot("positional", position=position)
                    if _direct_group(group, value)
                    else None
                )
        return None

    def _format_arguments(self, invocation: Node, tree: Node) -> tuple[tuple[Node, ...], ...]:
        """Drop the leading format string a macro accepts ahead of its payloads."""
        groups = self._groups(tree)
        macro = field(invocation, "macro")
        print_macro = macro is not None and node_text(macro) in _MACROS
        if groups and _format_group(groups[0], print_macro):
            return groups[1:]
        return groups

    def _call_slot(self, callee: Node, value: Node) -> ParameterSlot | None:
        call = self.invocation(callee)
        arguments = field(call, "arguments") if call is not None else None
        if arguments is None:
            return None
        for position, group in enumerate(self._groups(arguments)):
            if len(group) == 1 and _transparent_to(group[0], value):
                return ParameterSlot("positional", position=position)
        return None

    def _groups(self, container: Node) -> tuple[tuple[Node, ...], ...]:
        """Group top-level comma separated arguments, keeping operators and turbofish."""
        return _token_groups(container)


def _format_group(group: tuple[Node, ...], print_macro: bool) -> bool:
    """Report a leading argument that is the macro's format string."""
    if not all(child.type in _FORMATS for child in group):
        return False
    return print_macro or any("{" in node_text(child) for child in group)


def _redefined(root: Node, name: str) -> bool:
    """Report a local macro_rules item that replaces a standard print macro."""
    return any(
        node.type == "macro_definition" and _defined_name(node) == name for node in walk(root)
    )


def _defined_name(node: Node) -> str:
    declared = field(node, "name")
    return node_text(declared) if declared is not None else ""


_IGNORED_TOKENS = _COMMENTS | {"mutable_specifier"}
_BORROWS = frozenset({"&", "&&"})


def _argument_tokens(group: tuple[Node, ...]) -> tuple[Node, ...]:
    """Strip comments, markers, borrows and complete parentheses that wrap a value."""
    tokens = _bare_tokens(group)
    while True:
        if _strippable(tokens):
            tokens = (*_bare_tokens(tokens[0].children[1:-1]), *tokens[1:])
            continue
        borrowed = _borrow_end(tokens)
        if not borrowed:
            return tokens
        tokens = tokens[borrowed:]


def _bare_tokens(tokens: Sequence[Node]) -> tuple[Node, ...]:
    """Drop comments and placement markers the argument's payload does not depend on."""
    return tuple(child for child in tokens if child.type not in _IGNORED_TOKENS)


def _strippable(tokens: tuple[Node, ...]) -> bool:
    """Report a leading complete parenthesized value, which a tuple keeps by its comma."""
    return bool(tokens) and _parenthesized(tokens[0]) and not _holds_comma(tokens[0])


def _holds_comma(node: Node) -> bool:
    """Report a parenthesized token tree holding a top-level comma, i.e. a tuple."""
    return any(child.type == "," for child in node.children)


def _parenthesized(node: Node) -> bool:
    """Report a token tree wrapped in parentheses rather than brackets or braces."""
    return node.type == "token_tree" and bool(node.children) and node.children[0].type == "("


def _direct_group(group: tuple[Node, ...], value: Node) -> bool:
    """Report a macro argument that carries the value itself, never a derived value."""
    tokens = _argument_tokens(group)
    if not tokens or tokens[0].id != value.id:
        return False
    return _transparent_chain(tokens[1:])


def _borrow_end(tokens: tuple[Node, ...]) -> int:
    """Count the leading borrow markers that wrap one macro argument's value."""
    index = 0
    while index < len(tokens) and tokens[index].type in _BORROWS:
        index += 1
    return index


def _transparent_chain(tokens: tuple[Node, ...]) -> bool:
    """Require every trailing token to be a try suffix or a proven unwrap or expect call."""
    index = 0
    while index < len(tokens):
        if tokens[index].type == "?":
            index += 1
            continue
        if index + 2 >= len(tokens):
            return False
        member, arguments = tokens[index + 1], tokens[index + 2]
        if tokens[index].type != "." or member.type != "identifier":
            return False
        if arguments.type != "token_tree":
            return False
        if not _transparent_member(member, arguments):
            return False
        index += 3
    return True


def _transparent_member(member: Node, arguments: Node) -> bool:
    """Report a member call whose name and argument count are approved as transparent."""
    expected = _TRANSPARENT_CALLS.get(node_text(member))
    return expected is not None and _argument_count(arguments) == expected


def _named_group(group: tuple[Node, ...], value: Node, literal: str, position: int) -> bool:
    """Accept a named format argument that the format reads by name or by position."""
    name, payload = _named_argument(group)
    if name is None:
        return False
    used = node_text(name) in _capture_names(literal) or position in _positional_arguments(literal)
    return used and _direct_group(payload, value)


def _transparent_to(node: Node, value: Node) -> bool:
    current: Node | None = node
    while current is not None and current.id != value.id:
        current = _transparent_child(current)
    return current is not None


def _transparent_receiver(node: Node) -> bool:
    """Report the receiver slot of a proven unwrap or expect call."""
    call = node.parent
    return call is not None and call.type == "call_expression" and _transparent_call(call)


def _transparent_child(node: Node) -> Node | None:
    if node.type in _WRAPPERS:
        children = [child for child in node.named_children if child.type not in _COMMENTS]
        return children[0] if len(children) == 1 else None
    if not _transparent_call(node):
        return None
    callee = field(node, "function")
    return field(callee, "value") if callee is not None else None


def _unwrapped(node: Node) -> Node:
    while node.type == "reference_expression":
        inner = field(node, "value")
        if inner is None:
            break
        node = inner
    return node
