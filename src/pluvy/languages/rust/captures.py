"""Inline format captures of Rust print macros and the macro arguments they name."""

from tree_sitter import Node

from pluvy.languages.rust.attributes import _module_attribute_paths, _never_enabled
from pluvy.languages.rust.bindings import _visible_binding
from pluvy.languages.rust.imports import COMMENTS, PATHS, ImportValues, _path_text
from pluvy.languages.rust.patterns import _CONTAINERS as _PATTERN_CONTAINERS
from pluvy.parsing.treesitter import field, node_text

FORMATS = frozenset({"string_literal", "raw_string_literal"})
PRINT_MACROS = frozenset({"println", "print", "eprintln", "eprint"})
FORMAT_MACROS = PRINT_MACROS | frozenset({"format", "format_args"})
DELIMITERS = frozenset({"(", ")", "[", "]", "{", "}"})
_FUNCTIONS = frozenset({"function_item", "closure_expression"})
_BINDING_OWNERS = frozenset(
    {"let_declaration", "for_expression", "let_condition", "match_arm", "parameter"}
)
_SCOPE_CONTAINERS = frozenset({"source_file", "declaration_list", "block"})
_STANDARD_ROOTS = frozenset({"std", "core", "alloc"})
_MACRO_USE = "macro_use"
_ALIGNMENTS = frozenset({"<", ">", "^"})


def _token_groups(container: Node) -> tuple[tuple[Node, ...], ...]:
    """Group top-level comma separated tokens, keeping operators and turbofish commas."""
    groups: list[list[Node]] = [[]]
    depth = 0
    previous: Node | None = None
    for child in container.children:
        if not child.is_named:
            if child.type == "," and depth == 0:
                groups.append([])
                previous = child
                continue
            depth = _angle_depth(child, previous, depth)
            if child.type not in DELIMITERS:
                groups[-1].append(child)
            previous = child
            continue
        if child.type in COMMENTS:
            continue
        groups[-1].append(child)
        previous = child
    return tuple(tuple(group) for group in groups if group)


def _top_level_operators(tokens: tuple[Node, ...]) -> tuple[Node, ...]:
    """Collect anonymous operators that are not inside turbofish angle brackets."""
    operators: list[Node] = []
    depth = 0
    previous: Node | None = None
    for child in tokens:
        if not child.is_named and depth == 0 and child.type not in DELIMITERS:
            operators.append(child)
        depth = _angle_depth(child, previous, depth)
        previous = child
    return tuple(operators)


def _angle_depth(node: Node, previous: Node | None, depth: int) -> int:
    """Track nested turbofish angle brackets so their commas stay inside one argument."""
    if node.is_named:
        return depth
    if node.type == "<" and (depth > 0 or (previous is not None and previous.type == "::")):
        return depth + 1
    if node.type == ">":
        return max(depth - 1, 0)
    return max(depth - 2, 0) if node.type == ">>" else depth


def _format_string(invocation: Node) -> str:
    """Read the format string only from the macro's first argument position."""
    tree = _token_tree(invocation)
    if tree is None:
        return ""
    children = [child for child in tree.named_children if child.type not in COMMENTS]
    if not children or children[0].type not in FORMATS:
        return ""
    return node_text(children[0])


def _token_tree(invocation: Node) -> Node | None:
    return next((child for child in invocation.named_children if child.type == "token_tree"), None)


def _captures_name(invocation: Node, name: str) -> bool:
    """Report an exact inline capture of the name that no named argument overrides."""
    if name not in _capture_names(_format_string(invocation)):
        return False
    return not _format_macro(invocation) or name not in _named_arguments(invocation)


def _format_macro(invocation: Node) -> bool:
    """Report a standard format macro, since only it reads ``name = value`` labels."""
    return _standard_macro(invocation, FORMAT_MACROS)


def _standard_print(invocation: Node) -> bool:
    """Report a standard print macro at this call site."""
    return _standard_macro(invocation, PRINT_MACROS)


def _standard_macro(invocation: Node, names: frozenset[str]) -> bool:
    """Report a standard macro identity from the path this call site spells.

    A qualified path reaches a standard library macro through one of its roots, while a
    bare name is standard unless a ``macro_rules`` item ahead of this call replaces it.
    """
    segments = _macro_segments(invocation)
    if not segments or segments[-1] not in names:
        return False
    if len(segments) > 1:
        return len(segments) == 2 and segments[0] in _STANDARD_ROOTS
    return not _shadowed(invocation, segments[-1])


def _macro_segments(invocation: Node) -> tuple[str, ...]:
    """Spell the macro path this invocation names segment by segment from its syntax."""
    macro = field(invocation, "macro")
    if macro is None:
        return ()
    if macro.type in PATHS:
        return tuple(_path_text(macro).split("::"))
    return (node_text(macro),) if macro.type == "identifier" else ()


def _shadowed(invocation: Node, name: str) -> bool:
    """Report a ``macro_rules`` item that replaces the bare macro at this point.

    Textual scope runs from the definition to the end of the module or block that
    declares it, and a macro declared in an inner module never reaches the module
    around it, so only the containers around the call can shadow it. A ``macro_use``
    module exports the macros it declares only once the module ends, so a call inside it
    keeps the order of its own item list.
    """
    point = invocation.start_byte
    current = invocation.parent
    while current is not None:
        if current.type in _SCOPE_CONTAINERS and any(
            _shadows(child, point, name) for child in current.named_children
        ):
            return True
        current = current.parent
    return False


def _shadows(node: Node, point: int, name: str) -> bool:
    """Report an item of this container that replaces the bare macro at the call point.

    A ``macro_rules`` item reaches every later node of the container it is written in. A
    ``macro_use`` module exports its macros once it ends, so a call inside it keeps the
    order its own item list has. An item a ``cfg(any())`` attribute removes binds no
    macro name at all.
    """
    if node.type == "macro_definition":
        return not _never_enabled(node) and node.start_byte < point and _defined_name(node) == name
    return node.type == "mod_item" and node.end_byte <= point and _exports_macro(node, name)


def _exports_macro(node: Node, name: str) -> bool:
    """Report a ``macro_use`` module that puts one macro into the enclosing text scope.

    A ``macro_use`` module exports the macros it declares directly, and the macros of
    each nested module that carries the attribute as well. The nested modules are
    visited with an explicit stack, so deep nesting cannot exhaust the interpreter stack.
    A module or macro the preprocessor removes exports nothing.
    """
    pending: list[Node] = [node]
    while pending:
        current = pending.pop()
        if _never_enabled(current):
            continue
        if current.type == "macro_definition":
            if _defined_name(current) == name:
                return True
            continue
        if current.type != "mod_item" or _MACRO_USE not in _module_attribute_paths(current):
            continue
        body = field(current, "body")
        if body is not None:
            pending.extend(body.named_children)
    return False


def _defined_name(node: Node) -> str:
    declared = field(node, "name")
    return node_text(declared) if declared is not None else ""


def _named_arguments(invocation: Node) -> frozenset[str]:
    """Collect the format names one invocation passes as explicit named arguments."""
    tree = _token_tree(invocation)
    if tree is None:
        return frozenset()
    return frozenset(
        _format_name(name)
        for group in _token_groups(tree)
        for name, _ in (_named_argument(group),)
        if name is not None
    )


def _format_name(node: Node) -> str:
    """Read a format argument name without the raw-identifier prefix Rust allows."""
    return node_text(node).removeprefix("r#")


def _named_argument(group: tuple[Node, ...]) -> tuple[Node | None, tuple[Node, ...]]:
    """Split one macro argument group into its explicit format name and payload tokens."""
    for index, child in enumerate(group):
        if child.is_named or child.type != "=":
            continue
        names = [token for token in group[:index] if token.type not in COMMENTS]
        if len(names) == 1 and names[0].is_named:
            return names[0], group[index + 1 :]
        return None, ()
    return None, ()


def _argument_name_token(node: Node) -> bool:
    """Report a macro token that spells the explicit name of one format argument."""
    tree = node.parent
    if tree is None or tree.type != "token_tree" or tree.parent is None:
        return False
    if tree.parent.type != "macro_invocation":
        return False
    if not any(
        name is not None and name.id == node.id
        for group in _token_groups(tree)
        for name, _ in (_named_argument(group),)
    ):
        return False
    return _format_macro(tree.parent)


def _capture_names(literal: str) -> frozenset[str]:
    """Parse exact inline captures out of one format string, honouring escapes."""
    return frozenset(argument for argument, _ in _format_fields(literal) if argument.isidentifier())


def _positional_arguments(literal: str) -> frozenset[int]:
    """Collect the argument indices one format string reads by position.

    A precision written ``*`` reads the next positional argument ahead of the
    placeholder's own value, so the value that follows takes the position after it.
    A width only accepts a count, which reads no positional argument.
    """
    used: set[int] = set()
    implied = 0
    for argument, spec in _format_fields(literal):
        if _star_precision(spec):
            used.add(implied)
            implied += 1
        if argument.isdigit():
            used.add(int(argument))
        elif not argument:
            used.add(implied)
            implied += 1
    return frozenset(used)


def _star_precision(spec: str) -> bool:
    """Report whether one format spec reads its precision from the next positional argument."""
    _, dot, precision = _spec_body(spec).partition(".")
    return dot == "." and precision.startswith("*")


def _spec_body(spec: str) -> str:
    """Drop the fill, alignment, sign, alternate and zero-pad markers of one format spec."""
    body = spec
    if len(body) > 1 and body[1] in _ALIGNMENTS:
        body = body[2:]
    elif body[:1] in _ALIGNMENTS:
        body = body[1:]
    return body.lstrip("+-#0")


def _format_fields(literal: str) -> tuple[tuple[str, str], ...]:
    """Read the argument field and format spec of every placeholder, honouring escapes."""
    fields: list[tuple[str, str]] = []
    index = 0
    while index < len(literal):
        if literal.startswith("{{", index) or literal.startswith("}}", index):
            index += 2
            continue
        if literal[index] != "{":
            index += 1
            continue
        end = literal.find("}", index + 1)
        if end < 0:
            break
        argument, _, spec = literal[index + 1 : end].partition(":")
        fields.append((argument.strip(), spec))
        index = end + 1
    return tuple(fields)


def _internal_capture(owner: Node, name: str, values: ImportValues) -> bool:
    """Report a capture of this binding whose macro is not a standard print macro."""
    declaration = _binding_declaration(owner)
    scope = _enclosing_function(owner) or _tree_root(owner)
    return any(
        node.type == "macro_invocation"
        and not _standard_print(node)
        and _captures_name(node, name)
        and _declared_at(node, name, declaration, values)
        for node in _scope_nodes(scope)
    )


def _declared_at(node: Node, name: str, declaration: Node | None, values: ImportValues) -> bool:
    """Require a capture to resolve to this binding at the capture point."""
    resolved = _visible_binding(node, name, values)
    return resolved is not None and declaration is not None and resolved.id == declaration.id


def _binding_declaration(pattern: Node) -> Node | None:
    """Return the declaration that owns one bound identifier of a pattern."""
    current = pattern
    while current.parent is not None and current.parent.type in _PATTERN_CONTAINERS:
        current = current.parent
    parent = current.parent
    return parent if parent is not None and parent.type in _BINDING_OWNERS else None


def _enclosing_function(node: Node) -> Node | None:
    current = node.parent
    while current is not None and current.type not in _FUNCTIONS:
        current = current.parent
    return current


def _scope_nodes(scope: Node) -> tuple[Node, ...]:
    """Collect one function's own nodes, excluding nested functions and closures."""
    pending = [scope]
    collected: list[Node] = []
    while pending:
        node = pending.pop()
        collected.append(node)
        if node.id != scope.id and node.type in _FUNCTIONS:
            continue
        pending.extend(reversed(node.named_children))
    return tuple(collected)


def _tree_root(node: Node) -> Node:
    root = node
    while root.parent is not None:
        root = root.parent
    return root
