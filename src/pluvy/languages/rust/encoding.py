"""Rust serializer identities, macro arguments and terminal output APIs."""

from tree_sitter import Node

from pluvy.languages.encoding_syntax import GrammarEncoding
from pluvy.languages.rust.imports import COMMENTS
from pluvy.languages.rust.paths import TRANSPARENT_CALLS, RustPathNames, _qualified_path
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
_TRANSPARENT_CALLS = TRANSPARENT_CALLS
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
            return field(parent.parent, "macro") if parent.parent is not None else None
        if parent.type == "arguments" and parent.parent is not None:
            return index.syntax.call(parent.parent)
        return None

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
                and _transparent_member(parent)
                and field(parent, "value") == current
            ):
                current = parent
                continue
            if parent.type == "call_expression" and _transparent_callee(field(parent, "function")):
                current = parent
                continue
            return current
        return current

    def _captured_consumer(self, node: Node, index: SemanticIndex) -> Node | None:
        """Treat an encoded value read only by print captures as reaching output."""
        captures = self._reaching_captures(node, index)
        return captures[0][1] if captures else None

    def _captured_value(self, node: Node, index: SemanticIndex) -> bool:
        """Report whether every capture of a bound encoder result reaches a print macro."""
        return bool(self._reaching_captures(node, index))

    def _reaching_captures(self, node: Node, index: SemanticIndex) -> tuple[tuple[str, Node], ...]:
        """Return captures only when the binding has no other read and all reach output."""
        symbol = self._captured_symbol(node, index)
        if symbol is None or symbol.reads:
            return ()
        captures = self._captures(index, symbol)
        return (
            captures
            if captures and all(self._print_macro(name, index) for name, _ in captures)
            else ()
        )

    def _captures(self, index: SemanticIndex, symbol: Symbol) -> tuple[tuple[str, Node], ...]:
        """Return the macro and invocation behind every capture of one binding."""
        scope = _enclosing_function(symbol.node) or index.context.root
        return tuple(
            (node_text(macro), macro)
            for node in _scope_nodes(scope)
            if node.type == "macro_invocation"
            for macro in (field(node, "macro"),)
            if macro is not None and _captures_value(node, symbol.name)
        )

    def _captured_symbol(self, node: Node, index: SemanticIndex) -> Symbol | None:
        current = self._climb(node)
        parent = current.parent
        if parent is None or parent.type != "let_declaration" or field(parent, "value") != current:
            return None
        pattern = field(parent, "pattern")
        symbol = index.resolve(pattern) if pattern is not None else None
        return symbol if symbol is not None and symbol.kind == "variable" else None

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
        format_string = _format_string(tree)
        return any(
            _direct_group(group, value) or _named_group(group, value, format_string)
            for group in self._format_arguments(invocation, tree)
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


def _format_string(tree: Node) -> str:
    literal = next((child for child in tree.named_children if child.type in _FORMATS), None)
    return node_text(literal) if literal is not None else ""


def _captures_value(node: Node, name: str) -> bool:
    """Report an exact inline capture of the binding's own name."""
    tree = next((child for child in node.named_children if child.type == "token_tree"), None)
    return tree is not None and name in _capture_names(_format_string(tree))


def _capture_names(literal: str) -> frozenset[str]:
    """Parse exact inline captures out of one format string, honouring escapes."""
    names: set[str] = set()
    index = 0
    while index < len(literal):
        char = literal[index]
        if literal.startswith("{{", index) or literal.startswith("}}", index):
            index += 2
            continue
        if char != "{":
            index += 1
            continue
        end = literal.find("}", index + 1)
        if end < 0:
            break
        capture = literal[index + 1 : end]
        argument = capture.split(":", 1)[0].split(".", 1)[0].strip()
        if argument.isidentifier():
            names.add(argument)
        index = end + 1
    return frozenset(names)


def _direct_group(group: tuple[Node, ...], value: Node) -> bool:
    """Report a macro argument that carries the value itself through transparent calls."""
    if not group or group[0].id != value.id:
        return False
    return all(
        child.type == "token_tree"
        or (child.type == "identifier" and node_text(child) in _TRANSPARENT_CALLS)
        for child in group[1:]
    )


def _named_group(group: tuple[Node, ...], value: Node, literal: str) -> bool:
    """Accept an explicit named format argument whose value is the payload itself."""
    if len(group) != 2 or group[1].id != value.id:
        return False
    return group[0].type == "identifier" and node_text(group[0]) in _capture_names(literal)


def _transparent_to(node: Node, value: Node) -> bool:
    current: Node | None = node
    while current is not None and current.id != value.id:
        current = _transparent_child(current)
    return current is not None


def _transparent_member(node: Node) -> bool:
    member = field(node, "field")
    return member is not None and node_text(member) in _TRANSPARENT_CALLS


def _transparent_callee(node: Node | None) -> bool:
    return node is not None and node.type == "field_expression" and _transparent_member(node)


def _transparent_child(node: Node) -> Node | None:
    if node.type in _WRAPPERS:
        children = [child for child in node.named_children if child.type not in _COMMENTS]
        return children[0] if len(children) == 1 else None
    if node.type != "call_expression":
        return None
    callee = field(node, "function")
    if callee is None or callee.type != "field_expression":
        return None
    member = field(callee, "field")
    if member is None or node_text(member) not in _TRANSPARENT_CALLS:
        return None
    return field(callee, "value")


def _unwrapped(node: Node) -> Node:
    while node.type == "reference_expression":
        inner = field(node, "value")
        if inner is None:
            break
        node = inner
    return node


def _scope_nodes(scope: Node) -> tuple[Node, ...]:
    """Collect one function's own nodes, excluding nested functions and closures."""
    pending = [scope]
    collected: list[Node] = []
    while pending:
        node = pending.pop()
        collected.append(node)
        if node.id != scope.id and node.type in {"function_item", "closure_expression"}:
            continue
        pending.extend(reversed(node.named_children))
    return tuple(collected)


def _enclosing_function(node: Node) -> Node | None:
    current = node.parent
    while current is not None and current.type not in {"function_item", "closure_expression"}:
        current = current.parent
    return current
