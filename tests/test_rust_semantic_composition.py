"""Composition contracts for the split Rust semantic syntax capabilities."""

import ast
from abc import ABC
from pathlib import Path

from pluvy.languages.rust.binding_syntax import RustBindingSyntax
from pluvy.languages.rust.flow_syntax import RustFlowSyntax
from pluvy.languages.rust.project_evidence import RustProjectEvidence
from pluvy.languages.rust.reference_syntax import RustReferenceSyntax
from pluvy.languages.rust.semantic_syntax import RustSemanticSyntax
from pluvy.languages.rust.session_evidence import RustSessionEvidence
from pluvy.languages.rust.type_evidence import RustTypeEvidence
from pluvy.languages.semantic_nodes import SemanticNodes
from pluvy.languages.semantic_signatures import SemanticSignatures
from pluvy.semantics.model import BindingSyntax, BoundarySyntax, SemanticSyntax, UsageSyntax

_SYNTAX: SemanticSyntax = RustSemanticSyntax()
_RUST_DIR = Path(__file__).resolve().parent.parent / "src" / "pluvy" / "languages" / "rust"

_MIXINS: tuple[type[SemanticNodes], ...] = (
    RustBindingSyntax,
    RustReferenceSyntax,
    RustTypeEvidence,
    RustFlowSyntax,
    RustProjectEvidence,
    RustSessionEvidence,
)

_SUPER_CALLERS: tuple[tuple[str, str], ...] = (
    ("block_scope", "block_scope"),
    ("implicit_use", "implicit_use"),
    ("single_value", "single_value"),
    ("_named_value", "wrapped_value"),
    ("constructor", "constructor"),
    ("member_expression", "member_expression"),
    ("member_parts", "member_parts"),
    ("call", "call"),
    ("result_annotation", "result_annotation"),
    ("parameter_annotation", "parameter_annotation"),
    ("read", "read"),
    ("has_result", "has_result"),
    ("result_consumed", "result_consumed"),
)


def _assert_empty_caches(syntax: RustSemanticSyntax) -> None:
    assert syntax._module_evidence == {}
    assert syntax._imports == {}
    assert syntax._renamed == {}
    assert syntax._expanded == {}
    assert syntax._captures == {}
    assert syntax._names == {}


def _assert_distinct_caches(first: RustSemanticSyntax, second: RustSemanticSyntax) -> None:
    assert first._module_evidence is not second._module_evidence
    assert first._imports is not second._imports
    assert first._renamed is not second._renamed
    assert first._expanded is not second._expanded
    assert first._captures is not second._captures
    assert first._names is not second._names


def _super_attribute(node: ast.AST) -> str | None:
    if not isinstance(node, ast.Call):
        return None
    callee = node.func
    if not isinstance(callee, ast.Attribute):
        return None
    base = callee.value
    if (
        isinstance(base, ast.Call)
        and isinstance(base.func, ast.Name)
        and base.func.id == "super"
        and not base.args
        and not base.keywords
    ):
        return callee.attr
    return None


def _super_targets(path: Path) -> set[tuple[str, str]]:
    module = ast.parse(path.read_text())
    targets: set[tuple[str, str]] = set()
    for node in ast.walk(module):
        if not isinstance(node, ast.FunctionDef):
            continue
        for child in ast.walk(node):
            attribute = _super_attribute(child)
            if attribute is not None:
                targets.add((node.name, attribute))
    return targets


def test_rust_semantic_syntax_mro_composes_six_mixins_before_semantic_nodes() -> None:
    expected = (
        RustSemanticSyntax,
        RustBindingSyntax,
        RustReferenceSyntax,
        RustTypeEvidence,
        RustFlowSyntax,
        RustProjectEvidence,
        RustSessionEvidence,
        SemanticNodes,
        SemanticSignatures,
        ABC,
        object,
    )
    assert RustSemanticSyntax.__mro__ == expected
    for mixin in _MIXINS:
        assert issubclass(mixin, SemanticNodes)
        assert mixin.__bases__ == (SemanticNodes,)


def test_rust_semantic_syntax_members_have_a_single_owner() -> None:
    components = (RustSemanticSyntax, *_MIXINS)
    owners: dict[str, int] = {}
    for component in components:
        for name in component.__dict__:
            if name == "_abc_impl" or (name.startswith("__") and name.endswith("__")):
                continue
            owners[name] = owners.get(name, 0) + 1
    duplicates = {name: count for name, count in owners.items() if count != 1}
    assert duplicates == {}


def test_rust_semantic_syntax_super_calls_reach_base_without_intermediate_overrides() -> None:
    found: set[tuple[str, str]] = set()
    for mixin in _MIXINS:
        module = mixin.__module__.rsplit(".", 1)[-1]
        found.update(_super_targets(_RUST_DIR / f"{module}.py"))
    assert found == set(_SUPER_CALLERS)
    mro = RustSemanticSyntax.__mro__
    base_mro = SemanticNodes.__mro__
    for caller, target in _SUPER_CALLERS:
        owner_index = next(
            index for index, component in enumerate(mro) if caller in component.__dict__
        )
        assert mro[owner_index] in _MIXINS
        target_index = next(
            index for index in range(owner_index + 1, len(mro)) if target in mro[index].__dict__
        )
        assert mro[target_index] in base_mro


def test_rust_semantic_syntax_for_session_isolates_all_six_caches() -> None:
    composed = RustSemanticSyntax()
    first = composed.for_session()
    second = composed.for_session()
    assert first is not composed and second is not composed
    assert first is not second
    assert isinstance(first, RustSemanticSyntax)
    assert isinstance(second, RustSemanticSyntax)
    for syntax in (composed, first, second):
        _assert_empty_caches(syntax)
    _assert_distinct_caches(composed, first)
    _assert_distinct_caches(composed, second)
    _assert_distinct_caches(first, second)


def test_rust_semantic_syntax_resolves_every_protocol_member() -> None:
    protocol_classes = (SemanticSyntax, BindingSyntax, UsageSyntax, BoundarySyntax)
    members: set[str] = set()
    for protocol in protocol_classes:
        members.update(name for name in protocol.__dict__ if not name.startswith("_"))
    assert members
    missing = sorted(name for name in members if not hasattr(RustSemanticSyntax, name))
    assert missing == []
    assert isinstance(_SYNTAX, RustSemanticSyntax)
    unresolved = sorted(name for name in members if not hasattr(_SYNTAX, name))
    assert unresolved == []
