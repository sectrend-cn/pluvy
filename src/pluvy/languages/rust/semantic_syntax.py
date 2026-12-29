"""Rust grammar interpretation for shared lexical and project usage evidence."""

from pluvy.languages.rust.binding_syntax import (
    _ASSIGNMENTS,
    _BLOCK_SCOPES,
    _CLASSES,
    _FUNCTIONS,
    _SUBSCRIPTS,
    _WRAPPERS,
    RustBindingSyntax,
)
from pluvy.languages.rust.flow_syntax import _CONVERTERS, RustFlowSyntax
from pluvy.languages.rust.imports import (
    COMMENTS as _COMMENTS,
)
from pluvy.languages.rust.imports import (
    PATHS as _PATHS,
)
from pluvy.languages.rust.project_evidence import RustProjectEvidence
from pluvy.languages.rust.reference_syntax import RustReferenceSyntax
from pluvy.languages.rust.session_evidence import RustSessionEvidence
from pluvy.languages.rust.type_evidence import _TYPE_NODES, RustTypeEvidence


class RustSemanticSyntax(
    RustBindingSyntax,
    RustReferenceSyntax,
    RustTypeEvidence,
    RustFlowSyntax,
    RustProjectEvidence,
    RustSessionEvidence,
):
    """Resolve explicit Rust bindings without claiming trait or borrow resolution."""

    identifiers = frozenset({"identifier", "shorthand_field_identifier"})
    references = frozenset({"self", "type_identifier"})
    members = _PATHS | frozenset({"field_expression"})
    assignments = _ASSIGNMENTS
    functions = _FUNCTIONS
    classes = _CLASSES
    fields = frozenset({"field_declaration"})
    declarations = frozenset({"let_declaration", "const_item", "static_item"})
    wrappers = _WRAPPERS | {"parenthesized_expression"}
    subscripts = _SUBSCRIPTS
    constructors = frozenset({"call_expression", "struct_expression"})
    annotations = _TYPE_NODES
    blocks = frozenset({"block"})
    calls = frozenset({"call_expression", "macro_invocation"})
    receiver_names = ("self",)
    no_results = frozenset({"()", "!"})
    outgoing_wrappers = _WRAPPERS | {"parenthesized_expression"}
    builtin_converters = _CONVERTERS
    nonvalue_children = _COMMENTS
    block_scopes = _BLOCK_SCOPES
