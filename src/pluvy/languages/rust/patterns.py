"""Binding names declared by Rust patterns."""

from tree_sitter import Node

from pluvy.parsing.treesitter import field

_BINDINGS = frozenset({"identifier", "shorthand_field_identifier"})
_CONTAINERS = frozenset(
    {
        "tuple_pattern",
        "slice_pattern",
        "struct_pattern",
        "tuple_struct_pattern",
        "or_pattern",
        "ref_pattern",
        "reference_pattern",
        "mut_pattern",
        "match_pattern",
        "captured_pattern",
        "field_pattern",
    }
)


def _pattern_names(pattern: Node) -> tuple[Node, ...]:
    """Return the identifiers a pattern binds, skipping paths, literals and wildcards."""
    if pattern.type in _BINDINGS:
        return () if pattern.text == b"_" else (pattern,)
    if pattern.type not in _CONTAINERS:
        return ()
    declared = field(pattern, "type")
    return tuple(
        name
        for child in pattern.named_children
        if child != declared
        for name in _pattern_names(child)
    )
