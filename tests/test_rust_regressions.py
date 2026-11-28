"""Rust lexical scoping regressions checked through the public analysis seam."""

import pytest

from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.policy.models import Policy
from pluvy.source import Language, Source

Diagnostic = tuple[str, int, int]

_ENCODER = "let p = serde_json::to_string(&1).unwrap();"


def _diagnostics(source: str) -> list[Diagnostic]:
    findings: tuple[Finding, ...] = check(
        Source("Example.rs", source.encode(), Language.RUST), Policy()
    )
    return sorted((finding.rule, finding.line, finding.column) for finding in findings)


@pytest.mark.parametrize(
    "branch",
    [
        'else { let _ = format!("{p}"); }',
        'else if let Some(p) = None::<i32> { let _ = p; } else { let _ = format!("{p}"); }',
        'else if let Some(q) = None::<i32> { let _ = q; } else { let _ = format!("{p}"); }',
    ],
)
def test_else_branches_see_the_binding_declared_around_the_guard(branch: str) -> None:
    """A let condition binds inside the guarded branches only, never in the else branch."""
    source = (
        "pub fn run() {\n"
        f"    {_ENCODER}\n"
        f"    if let Some(p) = None::<i32> {{ let _ = p; }} {branch}\n"
        '    println!("{}", p);\n'
        "}\n"
    )
    assert _diagnostics(source) == [("type.broad", 2, 13)]


def test_guarded_branch_binding_shadows_the_alias_of_the_else_call() -> None:
    """The then branch calls its pattern binding while the else branch reaches the alias."""
    source = (
        "fn h() -> i32 { 1 }\n"
        "use crate::h as k;\n"
        "pub fn go() {\n"
        "    if let Some(k) = None::<fn()> {\n"
        "        k();\n"
        "    } else {\n"
        "        k();\n"
        "    }\n"
        "}\n"
    )
    assert _diagnostics(source) == [("unused.return", 7, 9)]


def test_guarded_branch_capture_is_not_the_binding_around_the_guard() -> None:
    """A capture inside the then branch belongs to the pattern, so the outer value stays clean."""
    source = (
        "pub fn run() {\n"
        f"    {_ENCODER}\n"
        "    if let Some(p) = None::<i32> {\n"
        '        let _ = format!("{p}");\n'
        "    }\n"
        '    println!("{}", p);\n'
        "}\n"
    )
    assert _diagnostics(source) == []


@pytest.mark.parametrize(
    "guard",
    [
        'if let Some(p) = Some(format!("{p}")) { let _ = p; }',
        'if let Some(x) = None::<i32> && let Some(p) = Some(format!("{p}")) { let _ = p; }',
    ],
)
def test_condition_values_see_the_binding_around_the_guard(guard: str) -> None:
    """A let condition's own value runs before its pattern name exists."""
    source = f"pub fn run() {{\n    {_ENCODER}\n    {guard}\n}}\n"
    assert "type.broad" in {rule for rule, _, _ in _diagnostics(source)}


def test_type_names_do_not_shadow_value_names() -> None:
    """A type alias in the call's block leaves the use alias naming a value in force."""
    source = (
        "fn h() -> i32 { 1 }\nuse crate::h as k;\npub fn f() {\n    type k = i32;\n    k();\n}\n"
    )
    assert _diagnostics(source) == [("unused.return", 5, 5)]


def test_block_use_alias_outranks_the_module_level_function() -> None:
    """A hoisted use alias in the call's block wins over a same-named module function."""
    source = "fn h() -> i32 { 1 }\nfn k() {}\npub fn f() {\n    use crate::h as k;\n    k();\n}\n"
    assert _diagnostics(source) == [("unused.function", 2, 4), ("unused.return", 5, 5)]


def test_block_function_declared_after_the_call_is_hoisted() -> None:
    """A function item in the call's block is visible before its own declaration."""
    source = "fn h() -> i32 { 1 }\nuse crate::h as k;\npub fn f() {\n    k();\n    fn k() {}\n}\n"
    assert _diagnostics(source) == []


def test_module_body_ignores_the_alias_of_the_module_around_it() -> None:
    """An inline module does not inherit the use aliases of the module that declares it."""
    source = (
        "fn h() -> i32 { 1 }\n"
        "use crate::h as k;\n"
        "mod m {\n"
        "    pub fn f() {\n"
        "        k();\n"
        "        fn k() {}\n"
        "    }\n"
        "}\n"
    )
    assert _diagnostics(source) == []


def test_parameter_binding_outranks_the_module_level_alias() -> None:
    """A parameter of the calling function still shadows a use alias of the module."""
    source = "fn h() -> i32 { 1 }\nuse crate::h as k;\npub fn f(k: fn() -> i32) {\n    k();\n}\n"
    assert _diagnostics(source) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("fn h() -> ((),) { ((),) }\npub fn go() { h(); }\n", [("unused.return", 2, 15)]),
        (
            "fn h() -> ((),) { ((),) }\npub fn go() { let g = || h(); g(); }\n",
            [("unused.return", 2, 31)],
        ),
    ],
)
def test_one_element_tuple_result_is_a_value(source: str, expected: list[Diagnostic]) -> None:
    """A type tuple keeps a top-level comma, so it returns a value that a call may discard."""
    assert _diagnostics(source) == expected


@pytest.mark.parametrize("result", ["()", "!", "/* unit */ ()", "(())", "(/* unit */ ())"])
def test_unit_result_shapes_discard_no_value(result: str) -> None:
    """Unit and never results stay without a discarded-value warning."""
    source = f"fn u() -> {result} {{\n    ()\n}}\npub fn go() {{ u(); }}\n"
    assert _diagnostics(source) == []


def test_turbofish_call_follows_the_alias_visible_at_the_call_site() -> None:
    """A specialized call resolves the alias binding instead of the turbofish token."""
    source = "fn h<T>() -> i32 { 1 }\nuse crate::h as k;\npub fn go() { k::<i32>(); }\n"
    assert _diagnostics(source) == [("unused.return", 3, 15)]


def test_direct_turbofish_call_keeps_its_result_evidence() -> None:
    """A directly specialized local call still reports its discarded result."""
    source = "fn h<T>() -> i32 { 1 }\npub fn go() { h::<i32>(); }\n"
    assert _diagnostics(source) == [("unused.return", 2, 15)]


def test_method_turbofish_call_stays_a_method_call() -> None:
    """A receiver member call keeps method resolution, so its result is still reported."""
    source = (
        "struct S;\n"
        "impl S { fn m<T>(&self) -> i32 { 1 } }\n"
        "pub fn go() { let s = S; s.m::<i32>(); }\n"
    )
    assert _diagnostics(source) == [("unused.return", 3, 26)]


def test_alias_chain_resolves_in_the_scope_that_declares_each_alias() -> None:
    """Each alias hop reads the right-hand name where that alias is declared."""
    source = (
        "struct A { n: i32 }\n"
        "struct B { n: i32 }\n"
        "type Target = A;\n"
        "type Chain = Target;\n"
        "pub fn run() {\n"
        "    type Target = B;\n"
        "    fn f(x: &Chain) -> i32 { x.n }\n"
        "    let _ = f(&B { n: 1 });\n"
        "}\n"
    )
    assert _diagnostics(source) == [("unused.field", 2, 12), ("unused.return", 8, 13)]


def test_block_scoped_alias_still_applies_to_its_own_annotation() -> None:
    """A block-scoped alias keeps naming the type its annotation reads."""
    source = (
        "struct B { n: i32 }\n"
        "pub fn f() {\n"
        "    type Target = B;\n"
        "    fn g(x: &Target) -> i32 { x.n }\n"
        "    let _ = g(&B { n: 1 });\n"
        "}\n"
    )
    assert _diagnostics(source) == [("unused.return", 5, 13)]


def test_associated_type_does_not_enter_the_module_type_names() -> None:
    """An associated type in an impl body never answers a plain type name of the module."""
    source = (
        "struct A { n: i32 }\n"
        "struct B { n: i32 }\n"
        "trait T { type A; }\n"
        "impl T for B { type A = B; }\n"
        "pub fn f(x: &A, y: &B) -> i32 { x.n + y.n }\n"
    )
    assert _diagnostics(source) == []
