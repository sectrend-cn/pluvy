"""Rust lexical scoping regressions checked through the public analysis seam."""

import pytest

from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.policy.models import Checkers, FunctionSizeOptions, Policy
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


_INTERNAL_USE = "type.broad"


def _encoder_binding(body: str, tail: str) -> str:
    return f"pub fn go() {{\n    {_ENCODER}\n    {body}\n    {tail}\n}}\n"


@pytest.mark.parametrize(
    "argument",
    ['println!("{:?}", p..);', 'println!("{msg:?}", msg=p..);'],
)
def test_range_argument_stays_an_internal_use(argument: str) -> None:
    """A range built from the payload is derived data, not the payload reaching output."""
    source = _encoder_binding(argument, 'println!("{}", p);')
    assert _diagnostics(source) == [(_INTERNAL_USE, 2, 13)]


@pytest.mark.parametrize(
    "argument",
    [
        'println!("{}", p.unwrap());',
        'println!("{msg}", msg=p.unwrap());',
        'println!("{msg}", msg=p.expect("reason"));',
    ],
)
def test_named_and_positional_calls_stay_transparent_arguments(argument: str) -> None:
    """Both argument forms follow a proven unwrap or expect call to the output."""
    source = f"pub fn go() {{\n    let p = serde_json::to_string(&1);\n    {argument}\n}}\n"
    assert _diagnostics(source) == []


@pytest.mark.parametrize(
    "argument",
    ['println!("{}", p.unwrap(1));', 'println!("{msg}", msg=p.expect());'],
)
def test_unapproved_call_shapes_stay_an_internal_use(argument: str) -> None:
    """Only the approved argument counts of unwrap and expect stay transparent."""
    source = f"pub fn go() {{\n    let p = serde_json::to_string(&1);\n    {argument}\n}}\n"
    assert _diagnostics(source) == [(_INTERNAL_USE, 2, 13)]


def test_iterable_capture_is_not_the_loop_pattern() -> None:
    """A for expression evaluates its iterable before the pattern binds, so it reads outward."""
    source = (
        "pub fn go() {\n"
        f"    {_ENCODER}\n"
        '    for p in [format!("{p}")] {\n'
        "        let _ = p;\n"
        "    }\n"
        '    println!("{}", p);\n'
        "}\n"
    )
    assert _diagnostics(source) == [(_INTERNAL_USE, 2, 13)]


def test_named_argument_overrides_the_same_named_placeholder() -> None:
    """An explicit format argument supplies the value, so the placeholder reads nothing."""
    source = _encoder_binding('format!("{p}", p = 1);', 'println!("{}", p);')
    assert _diagnostics(source) == []


def test_placeholder_without_an_override_stays_an_internal_use() -> None:
    """A placeholder left to the binding is still an internal use of the payload."""
    source = _encoder_binding('format!("{p}");', 'println!("{}", p);')
    assert _diagnostics(source) == [(_INTERNAL_USE, 2, 13)]


@pytest.mark.parametrize(
    "body",
    [
        "let _g = |c: bool, d: bool| if c { 1 } else if d { 2 } else { 3 };\n    0",
        "match c { true => if c { 1 } else if d { 2 } else { 3 }, false => 0 }",
    ],
)
def test_value_position_of_a_closure_or_arm_keeps_branches_out_of_statements(body: str) -> None:
    """A closure body and a match arm value inherit the position of their own expression."""
    source = f"pub fn f(c: bool, d: bool) -> i32 {{\n    {body}\n}}\n"
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(statements=1)))
    findings = check(Source("Example.rs", source.encode(), Language.RUST), policy)
    assert [finding.rule for finding in findings if finding.rule.startswith("size.")] == []


@pytest.mark.parametrize(
    "body",
    [
        "if c { 1 } else { 2 };",
        "match c { true => if c { 1 } else if d { 2 } else { 3 }, false => 0 };",
    ],
)
def test_branch_statements_still_count_outside_a_value_position(body: str) -> None:
    """A statement position keeps counting the branches it evaluates as statements."""
    source = f"pub fn f(c: bool, d: bool) -> i32 {{\n    {body}\n    0\n}}\n"
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(statements=1)))
    findings = check(Source("Example.rs", source.encode(), Language.RUST), policy)
    assert "size.statements" in {finding.rule for finding in findings}


def _try_binding(argument: str) -> str:
    return (
        "pub fn run() -> Result<(), String> {\n"
        "    let p = serde_json::to_string(&1);\n"
        f"    {argument}\n"
        "    Ok(())\n"
        "}\n"
    )


@pytest.mark.parametrize(
    "argument",
    [
        'println!("{}", p.unwrap()?);',
        'println!("{}", p?);',
        'println!("{}", &p?);',
        'println!("{}", (p)?);',
        'println!("{msg}", msg=p.unwrap()?);',
    ],
)
def test_try_suffix_stays_transparent_inside_a_print_argument(argument: str) -> None:
    """A try suffix propagates the error without changing the value it carries."""
    assert _diagnostics(_try_binding(argument)) == []


@pytest.mark.parametrize(
    "argument",
    [
        'println!("{}", p.unwrap()?.as_str());',
        'println!("{:?}", (p,));',
        'println!("{}", [p]);',
        'println!("{}", p.unwrap(1));',
        'println!("{}", p.expect());',
    ],
)
def test_derived_print_arguments_stay_an_internal_use(argument: str) -> None:
    """A derived value or an unapproved call keeps the payload an internal use."""
    assert _diagnostics(_try_binding(argument)) == [("type.broad", 2, 13)]


_CHAIN_ENCODER = "let p = serde_json::to_string(&1).unwrap();"
_ALIAS_HEADER = "fn h() -> i32 { 1 }\nuse crate::h as k;\n"


@pytest.mark.parametrize(
    ("guard", "expected"),
    [
        (
            'if let Some(p) = Some(1) && let Some(q) = Some(format!("{p}")) { let _ = q; }',
            [],
        ),
        (
            'if let Some(x) = None::<i32> && let Some(p) = Some(format!("{p}")) { let _ = p; }',
            [("type.broad", 1, 24)],
        ),
        (
            "if let Some(a) = Some(1) && let Some(p) = Some(2) "
            '&& let Some(r) = Some(format!("{p}")) { let _ = r; }',
            [],
        ),
        (
            'if let Some(q) = Some(format!("{p}")) && let Some(p) = Some(1) '
            "{ let _ = p; let _ = q; }",
            [("type.broad", 1, 24)],
        ),
        (
            'if let Some(p) = Some(format!("{p}")) { let _ = p; }',
            [("type.broad", 1, 24)],
        ),
        (
            'if let Some(a) = Some(1) && let Some(p) = Some(2) { let _ = format!("{p}"); }',
            [],
        ),
        (
            "if true { let _ = 1; } else if let Some(p) = Some(1) "
            '&& let Some(q) = Some(format!("{p}")) { let _ = q; }',
            [],
        ),
    ],
)
def test_chain_condition_sees_the_bindings_written_ahead_of_it(
    guard: str, expected: list[Diagnostic]
) -> None:
    """Each condition of a let chain sees only the conditions that have finished binding."""
    source = f'pub fn run() {{ {_CHAIN_ENCODER} {guard} println!("{{}}", p); }}'
    assert _diagnostics(source) == expected


def test_while_let_chain_capture_is_the_earlier_condition_binding() -> None:
    """A while let chain answers its later condition with the binding written ahead of it."""
    source = (
        "pub fn run(mut it: std::vec::IntoIter<i32>) { "
        f"{_CHAIN_ENCODER} "
        'while let Some(p) = it.next() && let Some(q) = Some(format!("{p}")) '
        "{ let _ = q; } "
        'println!("{}", p); }'
    )
    assert _diagnostics(source) == []


@pytest.mark.parametrize(
    ("guard", "expected"),
    [
        ("if let Some(k) = None::<fn()> && { k(); true } {}", []),
        ("if let Some(k) = { k(); None::<fn()> } {}", [("unused.return", 3, 34)]),
        ("if true && let Some(k) = None::<fn()> && { k(); true } {}", []),
        (
            "if true && let Some(k) = Some(1) && k > 0 { let _ = k; } else { k(); }",
            [("unused.return", 3, 79)],
        ),
    ],
)
def test_chain_operand_sees_only_the_earlier_condition_binding(
    guard: str, expected: list[Diagnostic]
) -> None:
    """A later chain operand keeps the pattern binding while its own value does not."""
    assert _diagnostics(_ALIAS_HEADER + f"pub fn go() {{ {guard} }}") == expected
