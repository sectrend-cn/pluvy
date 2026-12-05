"""Inline format captures of Rust print macros and the macro arguments they name."""

from tree_sitter import Node

from pluvy.languages.rust.bindings import _visible_binding
from pluvy.languages.rust.imports import COMMENTS, PATHS, ImportValues, _path_text
from pluvy.languages.rust.patterns import _CONTAINERS as _PATTERN_CONTAINERS
from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.semantics.index import SemanticIndex

FORMATS = frozenset({"string_literal", "raw_string_literal"})
PRINT_MACROS = frozenset({"println", "print", "eprintln", "eprint"})
FORMAT_MACROS = PRINT_MACROS | frozenset({"format", "format_args"})
DELIMITERS = frozenset({"(", ")", "[", "]", "{", "}"})
_FUNCTIONS = frozenset({"function_item", "closure_expression"})
_BINDING_OWNERS = frozenset(
    {"let_declaration", "for_expression", "let_condition", "match_arm", "parameter"}
)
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
    """Report a macro whose path ends in a format name, since it reads ``name = value``."""
    return _macro_name(invocation) in FORMAT_MACROS


def _standard_print(invocation: Node) -> bool:
    """Report a macro whose path ends in a print name."""
    return _macro_name(invocation) in PRINT_MACROS


def _macro_name(invocation: Node) -> str:
    """Read the last segment of the macro path one invocation spells."""
    macro = field(invocation, "macro")
    if macro is None:
        return ""
    if macro.type in PATHS:
        return _path_text(macro).rsplit("::", 1)[-1]
    return node_text(macro)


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


def _captured_bindings(index: SemanticIndex) -> frozenset[int]:
    """Collect the bindings an inline capture names at its own macro call site.

    Every string literal inside a macro token tree contributes the ``{name}`` captures it
    spells. A name a standard format macro also passes as an explicit named argument still
    counts, because the macro the analysis cannot see may read the name token. The macro
    name is never inspected, so treating a non-format macro's literal as captures can only
    make the analysis report less.
    """
    targets: set[int] = set()
    for node in walk(index.context.root):
        if node.type == "macro_invocation":
            targets.update(_invocation_captures(index, node))
    return frozenset(targets)


def _invocation_captures(index: SemanticIndex, node: Node) -> frozenset[int]:
    """Collect the bindings one macro call's own inline captures name."""
    tree = _token_tree(node)
    if tree is None:
        return frozenset()
    scope = index.locations.get(node.id, 0)
    return frozenset(
        symbol.node.id
        for literal in _literals(tree)
        for name in _read_names(literal)
        for symbol in (index.lookup(name, scope, value=True),)
        if symbol is not None
    )


def _literals(tree: Node) -> tuple[str, ...]:
    """Collect the text of every string literal inside one token tree."""
    return tuple(node_text(node) for node in walk(tree) if node.type in FORMATS)


def _capture_names(literal: str) -> frozenset[str]:
    """Parse exact inline captures out of one format string, honouring escapes."""
    return frozenset(argument for argument, _ in _format_fields(literal) if argument.isidentifier())


def _read_names(literal: str) -> frozenset[str]:
    """Combine inline captures with the named width and precision a placeholder reads."""
    return _capture_names(literal) | frozenset(
        name
        for _, spec in _format_fields(literal, brace_fill=True)
        for name in _parameter_names(spec)
    )


def _parameter_names(spec: str) -> tuple[str, ...]:
    """Read the named width and precision one format spec applies to its value."""
    width, dot, precision = _spec_body(spec).partition(".")
    names = (_parameter_name(width), _parameter_name(precision if dot else ""))
    return tuple(name for name in names if name)


def _parameter_name(text: str) -> str:
    """Read the name a width or precision spells as ``name$`` instead of a count."""
    name, marker, _ = text.partition("$")
    return name if marker and name.isidentifier() else ""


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


def _format_fields(literal: str, *, brace_fill: bool = False) -> tuple[tuple[str, str], ...]:
    """Read the argument field and format spec of every placeholder, honouring escapes.

    ``brace_fill`` additionally skips a right brace used as the fill character of a
    placeholder whose format spec continues with an alignment.
    """
    fields: list[tuple[str, str]] = []
    index = 0
    while index < len(literal):
        if literal.startswith("{{", index) or literal.startswith("}}", index):
            index += 2
            continue
        if literal[index] != "{":
            index += 1
            continue
        end = _field_end(literal, index + 1, brace_fill)
        if end < 0:
            break
        argument, _, spec = literal[index + 1 : end].partition(":")
        fields.append((argument.strip(), spec))
        index = end + 1
    return tuple(fields)


def _field_end(literal: str, start: int, brace_fill: bool) -> int:
    """Find the closing brace of one placeholder, skipping a right brace fill character."""
    end = literal.find("}", start)
    while (
        brace_fill
        and end > start
        and literal[end - 1] == ":"
        and literal[end + 1 : end + 2] in _ALIGNMENTS
    ):
        end = literal.find("}", end + 1)
    return end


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
