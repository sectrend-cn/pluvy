"""Rust pattern binding regions recorded by the shared semantic index."""

import pytest

from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.languages.rust.plugin import RustLanguage
from pluvy.languages.rust.semantic_syntax import RustSemanticSyntax
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.source import Language, Source


def _semantic_index(source: str) -> SemanticIndex:
    snapshot = Source("Example.rs", source.encode(), Language.RUST)
    binding = SemanticBinding(RustLanguage().parser, RustSemanticSyntax())
    session = AnalysisSession(Policy())
    session.prepare((snapshot,), {Language.RUST: binding})
    return session.context(snapshot, binding.parser).require_index()


def _regions_of(source: str) -> list[tuple[str, tuple[str, ...]]]:
    return [
        (scope.node.type, tuple(sorted(scope.symbols))) for scope in _semantic_index(source).scopes
    ]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("pub fn run() { let _ = 1; }", [("source_file", ("run",)), ("function_item", ())]),
        (
            "pub fn run(q: i32) { let _ = q; }",
            [("source_file", ("run",)), ("function_item", ("q",))],
        ),
        (
            "pub fn run() { if let 1 = 1 {} }",
            [
                ("source_file", ("run",)),
                ("function_item", ()),
                ("if_expression", ()),
                ("block", ()),
            ],
        ),
    ],
)
def test_non_binding_patterns_open_no_region(
    source: str, expected: list[tuple[str, tuple[str, ...]]]
) -> None:
    """A wildcard or literal pattern binds no name, so it opens no scope region."""
    assert _regions_of(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "pub fn run() { let _x = 1; }",
            [
                ("source_file", ("run",)),
                ("function_item", ()),
                ("let_declaration", ("_x",)),
            ],
        ),
        (
            "pub fn run() { let (a, _) = (1, 2); }",
            [
                ("source_file", ("run",)),
                ("function_item", ()),
                ("let_declaration", ("a",)),
            ],
        ),
    ],
)
def test_binding_patterns_keep_their_region(
    source: str, expected: list[tuple[str, tuple[str, ...]]]
) -> None:
    """Named binding leaves still open exactly one region for the names they declare."""
    assert _regions_of(source) == expected


def test_assignment_targets_keep_their_write_evidence() -> None:
    """Assignment expressions still record writes and open no scope of their own."""
    source = (
        "struct S { f: i32 }\npub fn run(mut s: S, x: i32) { s.f = x; let mut v = x; v = 2; v; }\n"
    )
    index = _semantic_index(source)
    writes = {symbol.name: len(symbol.writes) for symbol in index.symbols()}
    reads = {symbol.name: len(symbol.reads) for symbol in index.symbols()}
    assert writes["f"] == 1
    assert reads["f"] == 0
    assert writes["v"] == 2
    assert [scope.node.type for scope in index.scopes if scope.node.type == "let_declaration"] == [
        "let_declaration"
    ]
