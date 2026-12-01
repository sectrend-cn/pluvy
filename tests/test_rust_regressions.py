"""Rust lexical scoping regressions checked through the public analysis seam."""

import pytest

from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.languages.rust.plugin import RustLanguage
from pluvy.policy.models import Checkers, FunctionSizeOptions, Policy
from pluvy.source import Language, Source

Diagnostic = tuple[str, int, int]
_PARSER = RustLanguage().parser

_ENCODER = "let p = serde_json::to_string(&1).unwrap();"
_SERIALIZER_RESULT = "let p = serde_json::to_string(&1);"


def _findings(source: str, policy: Policy | None = None) -> tuple[Finding, ...]:
    """Run the public seam on a fixture the grammar must parse without recovery."""
    snapshot = Source("Example.rs", source.encode(), Language.RUST)
    assert not _PARSER.tree(snapshot).root_node.has_error, source
    return check(snapshot, policy or Policy())


def _diagnostics(source: str) -> list[Diagnostic]:
    findings = _findings(source)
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


@pytest.mark.parametrize(
    ("annotation", "body"),
    [
        ("()", "()"),
        ("!", "panic!()"),
        ("/* unit */ ()", "()"),
        ("(())", "(())"),
        ("(/* unit */ ())", "(())"),
    ],
)
def test_unit_result_shapes_discard_no_value(annotation: str, body: str) -> None:
    """Unit and never results stay without a discarded-value warning."""
    source = f"fn u() -> {annotation} {{\n    {body}\n}}\npub fn go() {{ u(); }}\n"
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
        "    let _ = f(&A { n: 1 });\n"
        "}\n"
    )
    assert _diagnostics(source) == [("unused.field", 2, 12), ("unused.return", 8, 13)]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "struct B { n: i32 }\ntype Key = B;\n"
            "mod m { pub struct Key { n: i32 } pub fn f(x: &Key) -> i32 { x.n } }\n",
            [("unused.field", 1, 12)],
        ),
        (
            "struct B { n: i32 }\nstruct C { n: i32 }\ntype Key = B;\npub fn f() { "
            "struct Key { n: i32 } fn g(x: &Key) -> i32 { x.n } "
            "let _ = g(&Key { n: 1 }); }\n",
            [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.return", 4, 73)],
        ),
    ],
)
def test_type_namespace_item_hides_an_outer_alias(source: str, expected: list[Diagnostic]) -> None:
    """A scope that declares the name as a type decides it, so no outer alias answers."""
    assert _diagnostics(source) == expected


def test_module_body_ignores_the_type_alias_of_the_module_around_it() -> None:
    """An inline module does not inherit the type aliases of its declaring module."""
    source = (
        "struct B { n: i32 }\nstruct C { n: i32 }\ntype Key = B;\n"
        "mod m { type Key = crate::C; pub fn f(x: &Key) -> i32 { x.n } }\n"
    )
    assert _diagnostics(source) == [("unused.field", 1, 12)]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "struct S { n: i32 }\nstruct T { n: i32 }\ntype X = S;\ntype Y = X;\n"
            "pub fn f() { type X = Y; fn g(v: &X) -> i32 { v.n } "
            "let _ = g(&S { n: 1 }); }\n",
            [("unused.field", 2, 12), ("unused.return", 5, 61)],
        ),
        (
            "struct S { n: i32 }\nstruct T { n: i32 }\ntype X = S;\ntype Y = X;\n"
            "pub fn f() { type Z = Y; fn g(v: &Z) -> i32 { v.n } "
            "let _ = g(&S { n: 1 }); }\n",
            [("unused.field", 2, 12), ("unused.return", 5, 61)],
        ),
        (
            "struct S { n: i32 }\ntype X = S;\ntype Y = X;\n"
            "pub fn f() { type X = Y; fn g(v: &X) -> i32 { v.n } "
            "let _ = g(&S { n: 1 }); }\n",
            [("unused.return", 4, 61)],
        ),
        (
            "type X = Y;\ntype Y = X;\npub fn f(v: &X) -> i32 { 1 }\n",
            [("unused.parameter", 3, 10)],
        ),
    ],
)
def test_alias_chain_stops_by_declaration_identity(source: str, expected: list[Diagnostic]) -> None:
    """A chain that leaves a block and returns to a root alias still reaches its type."""
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "struct B { n: i32 }\ntype Key = B;\nmod m { pub struct Key { n: i32 } }\n"
            "fn g(x: &Key) -> i32 { x.n }\npub fn f() { let _ = g(&B { n: 1 }); }\n",
            [("unused.field", 3, 26), ("unused.return", 5, 22)],
        ),
        (
            "struct B { n: i32 }\ntype Key = B;\npub fn f() { "
            "struct Key { n: i32 } let v: Key = Key { n: 1 }; let _ = v.n; }\n",
            [("unused.field", 1, 12)],
        ),
    ],
)
def test_type_item_shadowing_keeps_its_own_member(source: str, expected: list[Diagnostic]) -> None:
    """A struct of the scope around the annotation keeps owning the member read."""
    assert _diagnostics(source) == expected


def test_type_alias_lookup_stops_at_an_inline_module_boundary() -> None:
    """A module body is the last scope a type alias lookup inspects; a block looks outward."""
    from pluvy.languages.rust.modules import _module_scopes
    from pluvy.languages.rust.plugin import RustLanguage
    from pluvy.parsing.treesitter import node_text, walk

    content = (
        "type Key = B;\n"
        "mod m { pub fn f(x: &Key) -> i32 { x.n } }\n"
        "pub fn g() { let _v: Key = 1; }\n"
    )
    snapshot = Source("Example.rs", content.encode(), Language.RUST)
    root = RustLanguage().parser.parse(snapshot, Policy()).root
    annotations = [
        node
        for node in walk(root)
        if node.type == "type_identifier"
        and node_text(node) == "Key"
        and node.parent is not None
        and node.parent.type != "type_item"
    ]
    assert [[scope.type for scope in _module_scopes(node)] for node in annotations] == [
        ["declaration_list"],
        ["block", "source_file"],
    ]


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


_UNWRAPPED_ENCODER = "let p = serde_json::to_string(&1).unwrap();"
_RESULT_HEADER = "pub fn go() -> Result<(), serde_json::Error> {"
_LABELLED_MACRO = "macro_rules! take { ($v:ident = $e:expr) => { drop(&$v) }; }\n"
_SHADOWED_PRINT_MACRO = "macro_rules! print { ($v:ident = $e:expr) => { drop(&$v) }; }\n"
_PAYLOAD_MACROS = (
    _LABELLED_MACRO
    + 'macro_rules! wrap { ($a:expr) => { println!("{}", $a) }; }\n'
    + "macro_rules! m { ($($t:tt)*) => { println!($($t)*) }; }\n"
)


@pytest.mark.parametrize(
    "argument",
    [
        'println!("{}", &(p));',
        'println!("{}", &&p);',
        'println!("{}", (&(p)));',
        'println!("{}", (&&p));',
        'println!("{}", /*c*/&(p));',
        'println!("{}", &(/*c*/p));',
        'println!("{}", & &p);',
        'println!("{}", (&p));',
        'println!("{msg}", msg=&&(p));',
        'println!("{msg}", msg=&(p));',
    ],
)
def test_borrow_and_parenthesis_wrappers_stay_transparent_arguments(argument: str) -> None:
    """A borrow or complete parentheses around the payload never make it a derived value."""
    source = f"pub fn go() {{ {_UNWRAPPED_ENCODER} {argument} }}"
    assert _diagnostics(source) == []


_MUTABLE_ENCODER = "let mut p = serde_json::to_string(&1).unwrap();"


@pytest.mark.parametrize(
    "argument",
    [
        'println!("{}", &mut (p));',
        'println!("{}", (&mut p));',
    ],
)
def test_mutable_borrow_wrappers_stay_transparent_arguments(argument: str) -> None:
    """A mutable borrow around a mutable binding never makes the payload a derived value."""
    source = f"pub fn go() {{ {_MUTABLE_ENCODER} {argument} }}"
    assert _diagnostics(source) == []


def test_borrowed_unwrap_result_stays_a_transparent_argument() -> None:
    """A borrow around the unwrapped serializer result is still the payload itself."""
    source = f'pub fn go() {{ {_SERIALIZER_RESULT} println!("{{}}", &(p.unwrap())); }}'
    assert _diagnostics(source) == []


@pytest.mark.parametrize(
    "argument",
    [
        'println!("{}", &(p?));',
        'println!("{}", &((p)?));',
        'println!("{msg}", msg=&(p)?);',
        'println!("{}", ((p)?));',
        'println!("{}", &(&(p)?));',
        'println!("{msg}", msg=((p)?));',
    ],
)
def test_try_suffix_keeps_wrapped_arguments_transparent(argument: str) -> None:
    """A try suffix keeps the wrapped payload transparent at a result-carrying call."""
    source = f"{_RESULT_HEADER} {_SERIALIZER_RESULT} {argument} Ok(()) }}"
    assert _diagnostics(source) == []


@pytest.mark.parametrize(
    "argument",
    [
        'println!("{}", (p,).0);',
        'println!("{}", &(p,).0);',
        'println!("{}", p..);',
        'println!("{}", &(p..));',
        'println!("{}", &(p.n));',
    ],
)
def test_tuple_range_and_derived_wrappers_stay_an_internal_use(argument: str) -> None:
    """Tuple indexing, ranges and derived members stay derived values."""
    source = f"pub fn go() {{ {_UNWRAPPED_ENCODER} {argument} }}"
    assert _diagnostics(source) == [(_INTERNAL_USE, 1, 23)]


@pytest.mark.parametrize(
    "argument",
    [
        'println!("{}", msg=p.unwrap());',
        'println!("{}", msg=p.expect("reason"));',
        'println!("{0}", msg=p.unwrap());',
        'println!("{}", msg=(p.unwrap()));',
        'println!("{}", msg=&p.unwrap());',
        'println!("{}", msg = p.unwrap());',
        'println!("{:?}", msg=p.unwrap());',
    ],
)
def test_named_argument_read_positionally_is_still_the_payload(argument: str) -> None:
    """Rust only warns when a positional placeholder reads a named argument."""
    source = f"pub fn go() {{ {_SERIALIZER_RESULT} {argument} }}"
    assert _diagnostics(source) == []


@pytest.mark.parametrize(
    "argument",
    [
        'println!("{} {}", x, msg=p.unwrap());',
        'println!("{x} {}", msg=p.unwrap());',
    ],
)
def test_named_argument_among_local_arguments_stays_the_payload(argument: str) -> None:
    """A named argument read by position stays transparent beside a local argument."""
    source = f"pub fn go() {{ {_SERIALIZER_RESULT} let x = 1; {argument} }}"
    assert _diagnostics(source) == []


@pytest.mark.parametrize("argument", ["msg=p?", "msg=&(p)?"])
def test_named_try_argument_read_positionally_stays_transparent(argument: str) -> None:
    """A positional placeholder keeps a named argument whose payload carries a try suffix."""
    source = f'{_RESULT_HEADER} {_SERIALIZER_RESULT} println!("{{}}", {argument}); Ok(()) }}'
    assert _diagnostics(source) == []


@pytest.mark.parametrize("body", ["take!(p = 1);", "take!(p = 1); let _ = p;"])
def test_custom_macro_equality_reads_the_bound_name(body: str) -> None:
    """Only a standard format macro reads ``name = value`` as a format label."""
    assert _diagnostics(f"{_LABELLED_MACRO}pub fn f(p: String) {{ {body} }}") == []


@pytest.mark.parametrize(
    "source",
    [
        "pub const F: fn(bool, bool) -> i32 = |c, d| if c { 1 } else if d { 2 } else { 3 };",
        "pub static F: fn(bool, bool) -> i32 = |c, d| if c { 1 } else if d { 2 } else { 3 };",
        "pub fn f() { const F: fn(bool, bool) -> i32 = "
        "|c, d| if c { 1 } else if d { 2 } else { 3 }; }",
    ],
)
def test_item_initializer_is_a_value_position(source: str) -> None:
    """A const or static initializer holds a value, so a closure's branches stay out."""
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(statements=1)))
    findings = _findings(source, policy)
    assert [finding.rule for finding in findings if finding.rule.startswith("size.")] == []


@pytest.mark.parametrize(
    "body",
    [
        f'{_ENCODER} take!(p = 1); println!("{{}}", p);',
        f"{_ENCODER} take!(p = 1);",
        f"{_ENCODER} wrap!(p);",
        f'{_ENCODER} m!("{{}}", p);',
    ],
)
def test_custom_macro_payload_stays_an_internal_use(body: str) -> None:
    """A payload handed to a non-format macro remains an internal use of the encoder."""
    source = f"{_PAYLOAD_MACROS}pub fn f() {{ {body} }}"
    assert _diagnostics(source) == [(_INTERNAL_USE, 4, 22)]


def test_redefined_print_macro_reads_its_equality_as_a_plain_name() -> None:
    """A local macro_rules item replacing a print macro drops the format-label reading."""
    source = (
        f'{_SHADOWED_PRINT_MACRO}pub fn f() {{ {_ENCODER} print!(p = 1); println!("{{}}", p); }}'
    )
    assert _diagnostics(source) == [(_INTERNAL_USE, 2, 22)]


def test_parameter_named_like_a_format_label_stays_unread() -> None:
    """A format label is not a read, so a same-named parameter stays unused."""
    source = (
        'pub fn go(msg: i32) { let p = serde_json::to_string(&1); println!("{}", msg=p.unwrap()); }'
    )
    assert _diagnostics(source) == [("unused.parameter", 1, 11)]


def test_raw_identifier_name_matches_the_plain_capture() -> None:
    """A named argument written as a raw identifier still fills its capture."""
    source = (
        'pub fn go() { let p = serde_json::to_string(&1); println!("{msg}", r#msg=p.unwrap()); }'
    )
    assert _diagnostics(source) == []


def test_raw_identifier_named_argument_overrides_the_capture() -> None:
    """A raw-identifier label supplies the placeholder, so the binding stays unused there."""
    source = (
        f'pub fn f() {{ {_UNWRAPPED_ENCODER} let _ = format!("{{p}}", r#p=1); '
        'println!("{}", p); }'
    )
    assert _diagnostics(source) == []


def test_raw_identifier_placeholder_fills_no_position() -> None:
    """A placeholder field that names no argument leaves its named argument unread."""
    source = (
        'pub fn go() { let p = serde_json::to_string(&1); println!("{r#msg}", r#msg=p.unwrap()); }'
    )
    assert _diagnostics(source) == [(_INTERNAL_USE, 1, 23)]


def test_raw_identifier_label_leaves_a_single_capture_unread() -> None:
    """Without another read the encoder result stays an internal use."""
    source = f'pub fn f() {{ {_UNWRAPPED_ENCODER} let _ = format!("{{p}}", r#p=1); }}'
    assert _diagnostics(source) == [(_INTERNAL_USE, 1, 22)]


def test_visible_let_outranks_a_hoisted_item_of_the_same_name() -> None:
    """A let in effect at the call site answers before a hoisted use alias."""
    source = "fn h() -> i32 { 1 }\npub fn f() { let k = || (); use crate::h as k; k(); }\n"
    assert _diagnostics(source) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            f"fn p() {{}}\npub fn f() {{ {_UNWRAPPED_ENCODER} "
            'let _ = format!("{p}"); println!("{}", p); }',
            [(_INTERNAL_USE, 2, 22), ("unused.function", 1, 4)],
        ),
        (
            "fn h() -> i32 { 1 }\npub fn f() { " + _UNWRAPPED_ENCODER + " "
            'use crate::h as p; let _ = format!("{p}"); }',
            [(_INTERNAL_USE, 2, 22)],
        ),
        (
            "fn h() -> i32 { 1 }\npub fn f() { " + _UNWRAPPED_ENCODER + " "
            'use crate::h as p; let _ = format!("{p}"); println!("{}", p); }',
            [(_INTERNAL_USE, 2, 22)],
        ),
    ],
)
def test_visible_let_answers_a_capture_before_a_hoisted_item(
    source: str, expected: list[Diagnostic]
) -> None:
    """A capture at the call site still reads the let that is already in effect."""
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            f'fn p() {{}}\npub fn f() {{ {_UNWRAPPED_ENCODER} println!("{{}}", p); }}',
            [("unused.function", 1, 4)],
        ),
        (
            "fn h() -> i32 { 1 }\npub fn f() { " + _UNWRAPPED_ENCODER + " "
            'use crate::h as p; println!("{}", p); }',
            [],
        ),
    ],
)
def test_positional_print_reads_the_let_that_shadows_the_hoisted_item(
    source: str, expected: list[Diagnostic]
) -> None:
    """The let outranks the file-level function and the block use alias of its name."""
    assert _diagnostics(source) == expected


def test_extern_crate_never_shadows_the_use_alias_of_its_block() -> None:
    """An extern crate alias names a module, so the value stays with the use alias."""
    source = (
        "fn h() -> i32 { 1 }\nuse crate::h as k;\npub fn f() { extern crate core as k; k(); }\n"
    )
    assert _diagnostics(source) == [("unused.return", 3, 38)]


@pytest.mark.parametrize(
    "source",
    [
        "pub fn f() { extern crate core as k; k(); }\n",
        "extern crate h as k;\npub fn f() { k(); }\n",
    ],
)
def test_extern_crate_alias_is_not_a_value_binding(source: str) -> None:
    """A module alias does not answer a bare value reference."""
    assert _diagnostics(source) == []


@pytest.mark.parametrize(
    "body",
    [
        "struct K(i32); K(1);",
        "struct K(i32); let _ = K(1);",
        "struct K(i32); let _v: K = K(1);",
        "struct K; let _ = K;",
    ],
)
def test_tuple_and_unit_struct_constructors_shadow_a_value_alias(body: str) -> None:
    """A tuple or unit struct binds a value constructor beside the type its name names."""
    source = f"fn h() -> i32 {{ 1 }}\nuse crate::h as K;\npub fn f() {{ {body} }}\n"
    assert _diagnostics(source) == []


def test_tuple_struct_constructor_does_not_use_a_free_function() -> None:
    """The constructor call resolves to the type, so the same-named free function stays unused."""
    source = "fn K() -> i32 { 1 }\npub fn f() { struct K(i32); K(1); }\n"
    assert _diagnostics(source) == [("unused.function", 1, 4)]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "struct K(i32);\nfn h() -> i32 { 1 }\npub fn f() { use crate::h as K; let _ = K(); }\n",
            [("unused.return", 3, 41)],
        ),
        ("struct K(i32);\npub fn f() { let _ = K(1); }\n", []),
    ],
)
def test_block_value_alias_shadows_the_root_constructor(
    source: str, expected: list[Diagnostic]
) -> None:
    """A block use alias answers the call, while the untouched root constructor calls itself."""
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (
            "trait Ty {}\nuse crate::Ty as k;\nfn k() -> i32 { 1 }\n"
            "pub fn f() { use crate::Ty as k; k(); }\n",
            [("unused.return", 4, 34)],
        ),
        (
            "trait Ty {}\nfn k() -> i32 { 1 }\npub fn f() { use crate::Ty as k; k(); }\n",
            [("unused.return", 3, 34)],
        ),
    ],
)
def test_type_only_import_does_not_shadow_a_value_name(
    header: str, expected: list[Diagnostic]
) -> None:
    """An imported name whose target is type-only stays in the type namespace."""
    assert _diagnostics(header) == expected


def test_function_import_still_shadows_a_value_name() -> None:
    """An import of a function keeps answering the bare value reference of its block."""
    source = "fn k() -> i32 { 1 }\nfn h() -> i32 { 2 }\npub fn f() { use crate::h as k; k(); }\n"
    assert _diagnostics(source) == [("unused.function", 1, 4), ("unused.return", 3, 33)]


@pytest.mark.parametrize(
    "source",
    [
        "fn k() -> i32 { 1 }\npub fn f() { if if let Some(k) = None::<fn()> { true } "
        "else { false } { k(); } }\n",
        "fn k() -> i32 { 1 }\npub fn f() { while if let Some(k) = None::<fn()> { true } "
        "else { false } { k(); } }\n",
        "fn h() -> i32 { 1 }\nuse crate::h as k;\npub fn f() {\n"
        "    if if let Some(k) = None::<fn()> { true } else { false } { k(); }\n}\n",
    ],
)
def test_nested_condition_does_not_export_its_let_binding(source: str) -> None:
    """Only the condition itself contributes bindings, not an if expression inside it."""
    assert [rule for rule, _, _ in _diagnostics(source)] == ["unused.return"]


_NESTED_CONDITION = "    if if let Some(p) = None::<i32> { true } else { false } { %s }\n"


@pytest.mark.parametrize(
    ("branch", "after", "expected"),
    [
        ('let _ = format!("{p}");', "", [("type.broad", 2, 13)]),
        ('let _ = format!("{p}");', '    println!("{}", p);\n', [("type.broad", 2, 13)]),
        ('println!("{}", p);', "", []),
    ],
)
def test_nested_condition_keeps_its_capture_an_internal_use(
    branch: str, after: str, expected: list[Diagnostic]
) -> None:
    """A capture in the guarded branch still resolves past the nested condition binding."""
    source = f"pub fn f() {{\n    {_ENCODER}\n" + (_NESTED_CONDITION % branch) + after + "}\n"
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    "body",
    [
        "if let Some(k) = x { } else if let Some(k) = x { k(); } else { k(); }",
        "if let Some(k) = x { k(); } else if let Some(k) = x { } else { k(); }",
    ],
)
def test_nested_guarded_else_keeps_the_outer_value_name(body: str) -> None:
    """A let binding of a nested guard never reaches the else branch of its parent."""
    source = f"fn k() -> i32 {{ 1 }}\npub fn f(x: Option<fn()>) {{ {body} }}\n"
    assert _diagnostics(source) == [("unused.return", 2, 92)]


_GUARD_ARM = "match x {{ Some(t) if let Some(k) = t => {{ {body} }} _ => {{}} }}"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "fn k() -> i32 { 1 }\npub fn f(x: Option<Option<fn()>>) { "
            + _GUARD_ARM.format(body="k();")
            + " }\n",
            [("unused.function", 1, 4)],
        ),
        (
            "pub fn f(k: fn(), x: Option<Option<fn()>>) { "
            + _GUARD_ARM.format(body="k();")
            + " }\n",
            [("unused.parameter", 1, 10)],
        ),
        (
            "fn h() -> i32 { 1 }\nuse crate::h as k;\npub fn f(x: Option<Option<fn()>>) { "
            + _GUARD_ARM.format(body="k();")
            + " }\n",
            [],
        ),
        (
            "pub fn f(k: fn(), x: Option<Option<fn()>>) { "
            + _GUARD_ARM.format(body="let _ = k;")
            + " }\n",
            [("unused.parameter", 1, 10)],
        ),
        (
            "fn k() -> i32 { 1 }\npub fn f(x: Option<Option<fn()>>) { "
            + _GUARD_ARM.format(body="{ { k(); } }")
            + " }\n",
            [("unused.function", 1, 4)],
        ),
        (
            "fn k() -> i32 { 1 }\npub fn f(x: Option<Option<fn()>>) { "
            + _GUARD_ARM.format(body="let _ = || k();")
            + " }\n",
            [("unused.function", 1, 4)],
        ),
        (
            "pub fn f(x: Option<Option<fn()>>) { "
            + _GUARD_ARM.format(body="k(); let _ = t.is_some();")
            + " }\n",
            [],
        ),
    ],
)
def test_match_guard_binding_stays_visible_in_its_arm(
    source: str, expected: list[Diagnostic]
) -> None:
    """A let binding of a match guard is in scope for the arm body, even nested there."""
    assert _diagnostics(source) == expected


def test_guard_binding_shadows_a_free_function_in_the_same_arm() -> None:
    """Two arms keep their own guard binding, so the free function stays unused."""
    source = (
        "fn k() -> i32 { 1 }\npub fn f(x: Option<Option<fn()>>) { match x { "
        "Some(t) if let Some(k) = t => { k(); } Some(Some(k)) => { k(); } _ => {} } }\n"
    )
    assert _diagnostics(source) == [("unused.function", 1, 4)]


def test_guard_operand_sees_the_binding_written_ahead_of_it() -> None:
    """A later guard operand reads the guard binding, so the alias stays unused."""
    source = (
        "fn h() -> i32 { 1 }\nuse crate::h as k;\n"
        "pub fn f(x: Option<Option<fn()>>) { match x { "
        "Some(t) if let Some(k) = t && { k(); true } => { } _ => {} } }\n"
    )
    assert _diagnostics(source) == []


_GUARD_CAPTURE = (
    "pub fn f(x: Option<Option<i32>>) { "
    + _ENCODER
    + ' match x { Some(t) if let Some(p) = t => { let _ = format!("{p}"); } _ => {} }'
)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (_GUARD_CAPTURE + " }\n", [("type.broad", 1, 44)]),
        (_GUARD_CAPTURE + ' println!("{}", p); }\n', []),
        (
            _GUARD_CAPTURE + ' println!("{}", p); let _ = format!("{p}"); }\n',
            [("type.broad", 1, 44)],
        ),
    ],
)
def test_guard_capture_is_the_binding_of_the_guard(source: str, expected: list[Diagnostic]) -> None:
    """A capture inside the arm reads the guard binding, not the encoder around it."""
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("guard", "expected"),
    [
        (
            "Some(t) if let Some(k) = t && { k(); true } => { }",
            [("unused.function", 1, 4)],
        ),
        (
            "Some(t) if let Some(k) = { k(); None::<fn()> } && true => { }",
            [("unused.return", 2, 74)],
        ),
        (
            "Some(t) if { let k = || (); k(); true } => { k(); }",
            [("unused.return", 2, 92)],
        ),
    ],
)
def test_guard_value_and_plain_block_keep_the_outer_name(
    guard: str, expected: list[Diagnostic]
) -> None:
    """A guard initializer and a plain block run before, and outside, the binding."""
    source = (
        f"fn k() -> i32 {{ 1 }}\npub fn f(x: Option<Option<fn()>>) {{ "
        f"match x {{ {guard} _ => {{}} }} }}\n"
    )
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "fn k() -> i32 { 1 }\npub fn f(x: Option<fn()>) { "
            "let Some(k) = x else { return; }; k(); }\n",
            [("unused.function", 1, 4)],
        ),
        (
            "fn k() -> i32 { 1 }\npub fn f(x: Option<fn()>) { "
            "let Some(k) = x else { k(); return; }; }\n",
            [("unused.return", 2, 52)],
        ),
    ],
)
def test_let_else_keeps_its_own_regions(source: str, expected: list[Diagnostic]) -> None:
    """A let-else binding stays out of its own else block and covers the code after it."""
    assert _diagnostics(source) == expected


_INHERENT_K = "struct S;\nimpl S { fn k() {} fn m(&self) { k(); } }\n"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "fn k() -> i32 { 1 }\n" + _INHERENT_K,
            [
                ("unused.function", 3, 13),
                ("unused.function", 3, 23),
                ("unused.return", 3, 34),
            ],
        ),
        (
            "fn h() -> i32 { 1 }\nuse crate::h as k;\n" + _INHERENT_K,
            [
                ("unused.function", 4, 13),
                ("unused.function", 4, 23),
                ("unused.return", 4, 34),
            ],
        ),
    ],
)
def test_associated_function_never_answers_a_bare_call(
    source: str, expected: list[Diagnostic]
) -> None:
    """A method body's bare call reaches the module value, never its type's member."""
    assert _diagnostics(source) == expected


def test_trait_impl_method_never_answers_a_bare_call() -> None:
    """A bare call in a trait impl method reaches the module function, not the member."""
    source = (
        "fn k() -> i32 { 1 }\ntrait T { fn k(); fn m(&self); }\nstruct S;\n"
        "impl T for S { fn k() {} fn m(&self) { k(); } }\n"
    )
    assert _diagnostics(source) == [("unused.return", 4, 40)]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "fn k() -> i32 { 1 }\nstruct S;\nimpl S { fn m(&self) { k(); } }\n",
            [("unused.function", 3, 13), ("unused.return", 3, 24)],
        ),
        (
            "fn k() -> i32 { 1 }\nstruct S;\n"
            "impl S { fn k() -> i32 { 2 } fn m(&self) { Self::k(); } }\n",
            [
                ("unused.function", 1, 4),
                ("unused.function", 3, 33),
                ("unused.return", 3, 44),
            ],
        ),
        (
            "fn k() -> i32 { 1 }\nstruct S;\nimpl S { fn k() {} }\npub fn n() { k(); }\n",
            [("unused.function", 3, 13), ("unused.return", 4, 14)],
        ),
    ],
)
def test_associated_function_keeps_its_own_call_paths(
    source: str, expected: list[Diagnostic]
) -> None:
    """An absent member keeps the module value, and a qualified path keeps the member."""
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    "argument",
    [
        'println!("{}", msg=p.unwrap(1));',
        'println!("{msg}", msg=p..);',
    ],
)
def test_named_derived_arguments_stay_an_internal_use(argument: str) -> None:
    """A derived named payload keeps the encoder result an internal use."""
    source = f"pub fn go() {{ {_SERIALIZER_RESULT} {argument} }}"
    assert _diagnostics(source) == [(_INTERNAL_USE, 1, 23)]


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
    findings = _findings(source, policy)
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
    findings = _findings(source, policy)
    assert "size.statements" in {finding.rule for finding in findings}


def _try_binding(argument: str) -> str:
    return (
        "pub fn run() -> Result<(), serde_json::Error> {\n"
        "    let p = serde_json::to_string(&1);\n"
        f"    {argument}\n"
        "    Ok(())\n"
        "}\n"
    )


@pytest.mark.parametrize(
    "argument",
    [
        'println!("{}", p?);',
        'println!("{}", &p?);',
        'println!("{}", (p)?);',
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


_GUARD_FREE_K = "fn k() -> i32 { 1 }\n"

_GUARD_ARM_SEQUENCE = [
    (
        "pub fn f(t: Option<i32>, x: Option<Option<i32>>) -> i32 { "
        "match x { Some(t) if let Some(k) = t => k, _ => 0 } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        "pub fn f(t: Option<i32>, x: Option<Option<i32>>) -> i32 { "
        "match x { Some(t) if true && let Some(k) = t => k, _ => 0 } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        _GUARD_FREE_K + "pub fn f(x: Option<Option<i32>>) -> i32 { "
        "match x { Some(k) if let Some(j) = k => j, _ => 0 } }",
        [("unused.function", 1, 4)],
    ),
    (
        _GUARD_FREE_K + "pub fn f(x: Option<Option<fn() -> Option<i32>>>) -> i32 { "
        "match x { Some(k) if let Some(j) = k() => j, _ => 0 } }",
        [("unused.function", 1, 4)],
    ),
    (
        _GUARD_FREE_K + "pub fn f(x: Option<fn() -> Option<i32>>) -> i32 { "
        "match x { Some(k) if let Some(j) = k() => j, _ => 0 } }",
        [("unused.function", 1, 4)],
    ),
    (
        "pub fn f(k: bool, x: Option<bool>) { match x { Some(k) if let true = k => {} _ => {} } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        "pub fn f(t: Option<fn() -> i32>, x: Option<Option<fn() -> i32>>) -> i32 { "
        "match x { Some(t) if let Some(k) = "
        "(match t { Some(v) => Some(v), None => None }) => k(), _ => 0 } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        "pub fn f(t: i32, x: Option<i32>) -> i32 { "
        "match x { Some(t) if let k = t.max(1) => k, _ => 0 } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        "pub fn f(t: Option<fn() -> i32>, x: Option<Option<fn() -> i32>>) -> i32 { "
        "match x { Some(t) if t.is_some() && let Some(k) = t => k(), _ => 0 } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        "pub fn f(t: Option<fn() -> i32>, x: Option<Option<fn() -> i32>>) -> i32 { "
        "match x { Some(t @ Some(_)) if let Some(k) = t => k(), _ => 0 } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        "pub fn f(t: fn() -> i32, x: Option<fn() -> i32>) -> i32 { "
        "match x { Some(t) if let Some(k) = Some(t) => k(), _ => 0 } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        _GUARD_FREE_K + "pub fn f(x: Option<Option<Option<fn() -> i32>>>) -> i32 { "
        "match x { Some(t) => match t { Some(k) if let Some(j) = k => j(), "
        "Some(_) => 0, None => 0 } _ => 0 } }",
        [("unused.function", 1, 4)],
    ),
    (
        _GUARD_FREE_K + "pub fn f(x: Option<Option<Option<fn()>>>) -> i32 { "
        "match x { Some(t) if let Some(a) = t && { k(); true } && let Some(k) = a "
        "=> { k(); 0 } _ => 0 } }",
        [("unused.return", 2, 94)],
    ),
    (
        _GUARD_FREE_K + "pub fn f(x: Option<Option<fn()>>) { "
        "match x { Some(t) if { k(); true } && let Some(k) = t => {} _ => {} } }",
        [("unused.return", 2, 60)],
    ),
    (
        _GUARD_FREE_K + "pub fn f(x: Option<Option<fn()>>) -> i32 { "
        "match x { Some(t) if { k(); true } && let Some(k) = t && { k(); true } "
        "=> { k(); 0 } _ => 0 } }",
        [("unused.return", 2, 67)],
    ),
    (
        "fn k() -> bool { true }\n"
        "pub fn f(x: Option<Option<i32>>) -> i32 { "
        "match x { Some(t) if let Some(a) = t && let Some(k) = k().then_some(a) => k, "
        "_ => 0 } }",
        [],
    ),
    (
        "pub fn f(k: i32, x: Option<Option<Option<i32>>>) -> i32 { "
        "match x { Some(t) if let Some(a) = t && let Some(k) = Some(k) => k, _ => 0 } }",
        [],
    ),
    (
        "pub fn f(k: i32, x: Option<Option<Option<i32>>>) -> i32 { "
        "match x { Some(t) if let Some(a) = t && { let _ = k; true } "
        "&& let Some(k) = Some(k) => k, _ => 0 } }",
        [],
    ),
    (
        "pub fn f(k: Option<i32>, x: Option<Option<i32>>) -> i32 { "
        "match x { Some(k) if let Some(k) = k => k, _ => 0 } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        "pub fn f(t: Option<fn() -> i32>, x: Option<Option<fn() -> i32>>) -> i32 { "
        "match x { Some(t) if let Some(k) = t.clone() => k(), _ => 0 } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        "pub fn f(t: Option<i32>, x: Option<Option<i32>>) -> i32 { "
        "match x { Some(t) if let Some(k) = { t } => k, _ => 0 } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        "pub fn f(t: i32, x: Option<i32>) { "
        "match x { Some(t) if let k = t => { let _ = k; } _ => {} } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        "pub fn f(t: Option<i32>, x: Option<Option<i32>>) -> i32 { "
        "match x { Some(ref t) if let Some(k) = t.as_ref() => *k, _ => 0 } }",
        [("unused.parameter", 1, 10)],
    ),
]


@pytest.mark.parametrize(("source", "expected"), _GUARD_ARM_SEQUENCE)
def test_match_arm_guard_sequence_binds_pattern_then_operands(
    source: str, expected: list[Diagnostic]
) -> None:
    """An arm pattern binds before its guard, and each operand sees the lets ahead of it.

    Two rows pin the same shape: the first is a syntax-only reproduction whose call goes
    through an unwrapped ``Option`` (no such Rust type), the second is its type-correct
    counterpart, and both must report the shadowed free function.
    """
    assert _diagnostics(source) == expected


_GUARD_ARM_NEIGHBOURS = [
    (
        "pub fn f(t: Option<i32>, x: Option<Option<i32>>) -> i32 { "
        "match x { Some(t) if t.is_some() => 1, _ => 0 } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        _GUARD_FREE_K + "struct S { t: Option<fn() -> i32> }\npub fn f(s: S) -> i32 { "
        "match s { S { t } if let Some(k) = t => k(), _ => 0 } }",
        [("unused.function", 1, 4)],
    ),
    (
        _GUARD_FREE_K + "pub fn f(x: Option<(Option<fn() -> i32>, i32)>) -> i32 { "
        "match x { Some((t, _)) if let Some(k) = t => k(), _ => 0 } }",
        [("unused.function", 1, 4)],
    ),
    (
        _GUARD_FREE_K + "pub fn f(x: Option<Option<fn()>>) { "
        "match x { Some(t) if let Some(k) = t => { { k(); } } _ => {} } }",
        [("unused.function", 1, 4)],
    ),
    (
        "pub fn f(x: Option<Option<i32>>) -> i32 { "
        "match x { Some(_) | None if let Some(k) = None::<i32> => k, _ => 0 } }",
        [],
    ),
    (
        "pub fn f(k: bool, x: bool) { "
        "match x { _ if k && let Some(k) = None::<bool> => { let _ = k; } _ => {} } }",
        [],
    ),
    (
        _GUARD_FREE_K + "pub fn f(x: Option<Option<fn()>>) -> i32 { "
        "match x { Some(t) if let Some(a) = t && { k(); true } && { k(); true } "
        "=> { a(); 0 } _ => 0 } }",
        [("unused.return", 2, 86), ("unused.return", 2, 103)],
    ),
    (
        "pub fn f(x: Option<Option<Option<fn()>>>) { "
        "match x { Some(t) if let Some(a) = t && let Some(k) = a => { k(); } _ => {} } }",
        [],
    ),
    (
        _GUARD_FREE_K + "pub fn f(a: i32, x: Option<Option<Option<fn()>>>) { "
        "match x { Some(t) if let Some(a) = t && let Some(k) = a => { k(); } _ => {} } }",
        [("unused.function", 1, 4), ("unused.parameter", 2, 10)],
    ),
    (
        "pub fn f(t: bool, x: Option<bool>) { "
        "match x { Some(t) if t && let Some(t) = Some(true) => { let _ = t; } _ => {} } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        _GUARD_FREE_K + "pub fn f(x: Option<Option<fn()>>) { "
        "match x { Some(t) if let Some(k) = t && { k(); true } => {} _ => {} } }",
        [("unused.function", 1, 4)],
    ),
    (
        _GUARD_FREE_K + "pub fn f(x: Option<Option<fn()>>) { "
        "match x { Some(t) if let Some(k) = t && { let _ = || k(); true } => {} _ => {} } }",
        [("unused.function", 1, 4)],
    ),
    (
        _GUARD_FREE_K + "pub fn f(x: Option<Option<fn()>>) { "
        "match x { Some(t) if let Some(k) = t && { k(); true } => { let _ = || k(); } "
        "_ => {} } }",
        [("unused.function", 1, 4)],
    ),
    (
        "pub fn f(t: Option<i32>, x: Option<Option<i32>>) -> i32 { "
        "match x { Some(t) => match Some(1) { _ if let Some(k) = t => k, _ => 0 } _ => 0 } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        _GUARD_FREE_K + "pub fn f(t: Option<fn()>, x: bool) { "
        "if let Some(k) = None::<fn()> && x { k(); } }",
        [("unused.function", 1, 4), ("unused.parameter", 2, 10)],
    ),
]


@pytest.mark.parametrize(("source", "expected"), _GUARD_ARM_NEIGHBOURS)
def test_match_arm_guard_neighbours_keep_their_own_regions(
    source: str, expected: list[Diagnostic]
) -> None:
    """Operands before a let, plain blocks and if-let chains stay outside the new region."""
    assert _diagnostics(source) == expected


_USE_OUTER_K = "fn k() -> i32 { 17 }\n"

_USE_NAMESPACE_TARGETS = [
    (
        "mod a { pub type Both = u16; pub fn Both() {} }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::Both as k; k(); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub trait Both {} pub fn Both() {} }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::Both as k; k(); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub mod Both {} pub fn Both() {} }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::Both as k; k(); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub struct Both { f: u16 } pub fn Both() {} }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::Both as k; k(); }",
        [("unused.field", 1, 27), ("unused.function", 2, 4)],
    ),
    (
        "mod a { pub union Both { a: u16 } pub fn Both() {} }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::Both as k; k(); }",
        [("unused.field", 1, 26), ("unused.function", 2, 4)],
    ),
    (
        "mod a { pub type Both = fn(); pub fn Both() {} }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::Both as k; k(); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub type Both = u16; pub const C: u8 = 1; pub fn Both() {} }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::Both as k; k(); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub type Both = u16; pub fn Both() {} }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::Both as k; let _w: k = 5; k(); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub mod b { pub type Both = u16; pub fn Both() {} } }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::b::Both as k; k(); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub type Both = u16; pub fn Both() {} pub struct C; }\n"
        + _USE_OUTER_K
        + "pub fn g() { use crate::a::{Both as k, C}; k(); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub type Both = u16; pub fn Both() {} pub fn f() { "
        "use self::Both as k; k(); } }\n" + _USE_OUTER_K,
        [("unused.function", 2, 4)],
    ),
]


@pytest.mark.parametrize(("source", "expected"), _USE_NAMESPACE_TARGETS)
def test_use_value_target_is_chosen_by_namespace(source: str, expected: list[Diagnostic]) -> None:
    """An imported name binds a value whenever one same-named target does."""
    assert _diagnostics(source) == expected


_USE_NAMESPACE_NEIGHBOURS = [
    (
        "mod a { pub fn Both() {} pub type Both = u16; }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::Both as k; k(); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub enum Both { A } pub fn Both() {} }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::Both as k; k(); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub type Both = u16; pub fn Both() {} }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::*; Both(); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub struct Both(pub u16); }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::Both as k; let _both: k = k(1); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub type Only = u16; }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::Only as k; k(); }",
        [("unused.return", 3, 39)],
    ),
    (
        "mod a { pub fn Both() {} pub const C: u8 = 1; pub type Both = u16; }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::Both as k; k(); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub type Both = u16; pub fn Both() {} }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::Both as k; let _w: k = 5; }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub struct Pair { pub f: i32 } pub fn Pair() {} }\n"
        + _USE_OUTER_K
        + "use crate::a::Pair as m;\npub fn g(x: &m) -> i32 { x.f }\npub fn h() { m(); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub fn Pair() {} pub struct Pair { pub f: i32 } }\n"
        + _USE_OUTER_K
        + "use crate::a::Pair as m;\npub fn g(x: &m) -> i32 { x.f }\npub fn h() { m(); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub type Both = u16; pub fn Both() {} }\n"
        + _USE_OUTER_K
        + "use crate::a::Both as m;\npub fn f() { m(); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub const V: fn() = || {}; }\n"
        + _USE_OUTER_K
        + "pub fn f() { use crate::a::V as k; k(); }",
        [("unused.function", 2, 4)],
    ),
    (
        "mod a { pub enum Both { A } pub fn Both() {} pub fn f() { use self::Both as k; k(); } }\n"
        + _USE_OUTER_K,
        [("unused.function", 2, 4)],
    ),
]


@pytest.mark.parametrize(("source", "expected"), _USE_NAMESPACE_NEIGHBOURS)
def test_use_namespace_neighbours_keep_their_targets(
    source: str, expected: list[Diagnostic]
) -> None:
    """Value targets, globs, constructors and pure type aliases stay as they were."""
    assert _diagnostics(source) == expected


def _macro_rules(name: str) -> str:
    """Spell the two-armed replacement the probe corpus writes for a standard macro.

    The first arm reads the labelled invocation and the second swallows every other one,
    so ``println!("{p}", p = 1)`` and ``println!("{}", p)`` both stay valid Rust.
    """
    arms = "($s:literal, $v:ident = $e:expr) => { let _ = &$v; }; ($($t:tt)*) => { let _ = 0; };"
    return f"macro_rules! {name} {{ {arms} }}\n"


_LABEL_CALL = 'println!("{p}", p = 1);'
_FN_LABEL = "pub fn f(p: i32) { " + _LABEL_CALL + " }"

_MACRO_CALL_SITE_IDENTITY = [
    ('pub fn f(p: i32) { std::println!("{p}", p = 1); }', [("unused.parameter", 1, 10)]),
    ('pub fn f(p: i32) { ::std::println!("{p}", p = 1); }', [("unused.parameter", 1, 10)]),
    ('pub fn f(p: i32) { std :: println!("{p}", p = 1); }', [("unused.parameter", 1, 10)]),
    ('pub fn f(p: i32) { let _ = std::format!("{p}", p = 1); }', [("unused.parameter", 1, 10)]),
    (
        'pub fn f(p: i32) { let _ = std::format_args!("{p}", p = 1); }',
        [("unused.parameter", 1, 10)],
    ),
    (
        'pub fn f(p: i32) { let _ = core::format_args!("{p}", p = 1); }',
        [("unused.parameter", 1, 10)],
    ),
    (
        'extern crate alloc; pub fn f(p: i32) { let _ = alloc::format!("{p}", p = 1); }',
        [("unused.parameter", 1, 30)],
    ),
    ('pub fn f(p: i32) { let _ = ::std::format!("{p}", p = 1); }', [("unused.parameter", 1, 10)]),
    ('pub fn f(p: i32) { std::print!("{p}", p = 1); }', [("unused.parameter", 1, 10)]),
    ('pub fn f(p: i32) { std::eprintln!("{p}", p = 1); }', [("unused.parameter", 1, 10)]),
    ('pub fn f(p: i32) { std::eprint!("{p}", p = 1); }', [("unused.parameter", 1, 10)]),
    (
        'pub fn f(p: i32) { let _ = ::std::format_args!("{p}", p = 1); }',
        [("unused.parameter", 1, 10)],
    ),
    (_FN_LABEL + "\n" + _macro_rules("println"), [("unused.parameter", 1, 10)]),
    (
        'mod m { pub fn f(p: i32) { println!("{p}", p = 1); } }\nmod n { '
        + _macro_rules("println")
        + " }",
        [("unused.parameter", 1, 18)],
    ),
    (
        "pub fn f(p: i32) { " + _LABEL_CALL + _macro_rules("println") + " }",
        [("unused.parameter", 1, 10)],
    ),
    (
        "mod inner { " + _macro_rules("println") + " }\n" + _FN_LABEL,
        [("unused.parameter", 3, 10)],
    ),
    (
        'mod m { pub fn f(p: i32) { println!("{p}", p = 1); } ' + _macro_rules("println") + " }",
        [("unused.parameter", 1, 18)],
    ),
    (
        _macro_rules("format") + 'pub fn f(p: i32, q: i32) { format!("{p}", p = 1); '
        'let _ = std::format!("{q}", q = 1); }',
        [("unused.parameter", 2, 18)],
    ),
    (
        _macro_rules("println") + 'pub fn f(p: i32) { std::println!("{p}", p = 1); }',
        [("unused.parameter", 2, 10)],
    ),
    (
        "pub fn f(p: i32) { { " + _LABEL_CALL + " } { " + _macro_rules("println") + " } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        "pub fn f(p: i32) { { " + _macro_rules("println") + " } { " + _LABEL_CALL + " } }",
        [("unused.parameter", 1, 10)],
    ),
    (
        "mod m { mod inner { " + _macro_rules("println") + " } "
        'pub fn f(p: i32) { println!("{p}", p = 1); } }',
        [("unused.parameter", 2, 13)],
    ),
]


@pytest.mark.parametrize(("source", "expected"), _MACRO_CALL_SITE_IDENTITY)
def test_standard_macro_identity_follows_the_call_site(
    source: str, expected: list[Diagnostic]
) -> None:
    """A qualified path always reaches a standard root, and a later or inner macro never shadows."""
    assert _diagnostics(source) == expected


_MACRO_USE_ROWS = [
    ("#[macro_use] mod m { " + _macro_rules("println") + " }\n" + _FN_LABEL, []),
    ("#[macro_use]\nmod m { " + _macro_rules("println") + " }\n" + _FN_LABEL, []),
    (
        "#[macro_use]\nmod m { #[macro_use] mod n { "
        + _macro_rules("println")
        + " } }\n"
        + _FN_LABEL,
        [],
    ),
    (
        "#[macro_use] mod m { "
        + _macro_rules("println")
        + ' }\nmod n { pub fn f(p: i32) { println!("{p}", p = 1); } }',
        [],
    ),
    (
        "pub fn f(p: i32) { "
        + _LABEL_CALL
        + " }\n#[macro_use] mod m { "
        + _macro_rules("println")
        + " }",
        [("unused.parameter", 1, 10)],
    ),
]


@pytest.mark.parametrize(("source", "expected"), _MACRO_USE_ROWS)
def test_macro_use_module_exports_its_macros(source: str, expected: list[Diagnostic]) -> None:
    """A ``macro_use`` module exports its macros from its own item to the module's end."""
    assert _diagnostics(source) == expected


_STRING_ENCODER = "let p = serde_json::to_string(&1).unwrap();"

_PAYLOAD_MACRO_RULES = (
    "macro_rules! println { ($s:literal, $v:ident = $e:expr) => { let _ = &$e; }; "
    "($($t:tt)*) => { let _ = 0; }; }\n"
)

_MACRO_CALL_SITE_NEIGHBOURS = [
    (_macro_rules("println") + _FN_LABEL, []),
    ("pub fn f(p: i32) { " + _macro_rules("println") + _LABEL_CALL + " }", []),
    (
        _macro_rules("println")
        + 'pub fn f(p: i32) { fn g(p: i32) { println!("{p}", p = 1); } g(p); }',
        [],
    ),
    (
        _macro_rules("println") + 'mod inner { pub fn f(p: i32) { println!("{p}", p = 1); } }',
        [],
    ),
    (
        "mod m { " + _macro_rules("println") + ' pub fn f(p: i32) { println!("{p}", p = 1); } }',
        [],
    ),
    (
        _macro_rules("my_print") + _FN_LABEL,
        [("unused.parameter", 2, 10)],
    ),
    ('pub fn f(p: i32) { let _ = p; std::println!("{p}", p = 1); }', []),
    (_macro_rules("println") + 'pub fn f(p: i32) { println!("{}", p); }', []),
    (
        "mod m { " + _macro_rules("println") + " mod inner { pub fn f(p: i32) { "
        'println!("{p}", p = 1); } } }',
        [],
    ),
    (
        "mod m { "
        + _macro_rules("println")
        + " }\n"
        + f'pub fn go() {{ {_STRING_ENCODER} println!("{{}}", p); }}',
        [],
    ),
    (
        f'pub fn go() {{ {_STRING_ENCODER} std::println!("{{p}}"); }}',
        [],
    ),
    (
        f'pub fn go() {{ {_STRING_ENCODER} println!("{{p}}"); }}\n' + _macro_rules("println"),
        [],
    ),
    (
        _macro_rules("println")
        + 'pub fn go() { let p = serde_json::to_string(&1); println!("{p}"); }',
        [("type.broad", 2, 23)],
    ),
    (
        _macro_rules("println") + "pub fn go() { let p = serde_json::to_string(&1).unwrap(); "
        'println!(p = 1); println!("{}", p); }',
        [("type.broad", 2, 23)],
    ),
    (
        _macro_rules("take")
        + 'pub fn go() { let p = serde_json::to_string(&1).unwrap(); take!("{p}"); }',
        [("type.broad", 2, 23)],
    ),
    (
        _macro_rules("println")
        + 'pub fn go() { let p = serde_json::to_string(&1).unwrap(); println!("{p}", p = 1); }',
        [("type.broad", 2, 23)],
    ),
    (
        _PAYLOAD_MACRO_RULES
        + 'pub fn go() { let p = serde_json::to_string(&1); println!("{}", msg=p.unwrap()); }',
        [("type.broad", 2, 23)],
    ),
]


@pytest.mark.parametrize(("source", "expected"), _MACRO_CALL_SITE_NEIGHBOURS)
def test_macro_call_site_neighbours_keep_their_identity(
    source: str, expected: list[Diagnostic]
) -> None:
    """Textual scope, unrelated macro names and output recognition stay as they were."""
    assert _diagnostics(source) == expected


_ENUM_TY = "pub enum Ty { A }\n"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            _ENUM_TY + "fn k() -> i32 { 17 }\npub fn f() { use crate::Ty as k; k(); }",
            [("unused.return", 3, 34)],
        ),
        (
            _ENUM_TY + "use crate::Ty as k;\nfn k() -> i32 { 17 }\n"
            "pub fn f() { use crate::Ty as k; k(); }",
            [("unused.return", 4, 34)],
        ),
        (
            "mod m { pub enum Ty { A } }\npub trait Ty {}\nfn k() -> i32 { 17 }\n"
            "pub fn f() { use crate::m::Ty as k; k(); }",
            [("unused.return", 4, 37)],
        ),
    ],
)
def test_enumeration_name_stays_in_the_type_namespace(
    source: str, expected: list[Diagnostic]
) -> None:
    """An imported enumeration names a type, so a same-named function stays the value."""
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            _ENUM_TY
            + "fn k() -> i32 { 17 }\npub fn f() { use crate::Ty as k; let _x: k = Ty::A; }",
            [("unused.function", 2, 4)],
        ),
        (
            _ENUM_TY + "pub fn f() { use crate::Ty::A as k; let _x = k; }",
            [],
        ),
    ],
)
def test_enumeration_neighbours_keep_their_namespace(
    source: str, expected: list[Diagnostic]
) -> None:
    """Type-only enumeration imports and value enumeration variants keep their namespace."""
    assert _diagnostics(source) == expected


_CAPTURE_ENCODER = "let p = serde_json::to_string(&1).unwrap();"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "trait Ty {}\npub fn f() { "
            + _CAPTURE_ENCODER
            + ' { use crate::Ty as p; let _ = println!("{p}"); } }',
            [],
        ),
        (
            "trait Ty {}\npub fn f() { "
            + _CAPTURE_ENCODER
            + ' { use crate::Ty as p; let _ = println!("{p}"); } println!("{}", p); }',
            [],
        ),
        (
            "trait Ty {}\nuse crate::Ty as p;\npub fn f() { "
            + _CAPTURE_ENCODER
            + ' let _ = println!("{p}"); }',
            [],
        ),
    ],
)
def test_capture_lookup_asks_the_value_namespace(source: str, expected: list[Diagnostic]) -> None:
    """A capture skips a same-named type-only import, so the encoded value reaches output."""
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "trait Ty {}\npub fn f() { "
            + _CAPTURE_ENCODER
            + ' { use crate::Ty as p; let _ = format!("{p}"); } }',
            [("type.broad", 2, 22)],
        ),
        (
            "trait Ty {}\npub fn f() { "
            + _CAPTURE_ENCODER
            + ' { use crate::Ty as p; let _ = format!("{p}"); } println!("{}", p); }',
            [("type.broad", 2, 22)],
        ),
        (
            "trait Ty {}\npub fn f() { "
            + _CAPTURE_ENCODER
            + ' { use crate::Ty as p; let _ = println!("{p}", p = 1); } }',
            [("type.broad", 2, 22)],
        ),
        (
            "trait Ty {}\npub fn f() { "
            + _CAPTURE_ENCODER
            + ' { use crate::Ty as p; let _ = println!("{p}", p = 1); } println!("{}", p); }',
            [],
        ),
    ],
)
def test_capture_namespace_neighbours_keep_their_internal_use(
    source: str, expected: list[Diagnostic]
) -> None:
    """A format macro's named argument is a label, so the placeholder is not a capture.

    The fourth row is the label control: ``p = 1`` names the argument explicitly, so
    ``{p}`` reads that label instead of capturing the outer binding, and the encoding
    stays unconsumed either way. Only losing the label recognition would report it; the
    third row is the neighbour that keeps the capture an internal use.
    """
    assert _diagnostics(source) == expected


_EXTERN_OUTER_K = "fn k() -> i32 { 17 }\n"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            _EXTERN_OUTER_K + "pub fn f() { extern crate core as k; k(); }",
            [("unused.return", 2, 38)],
        ),
        (
            _EXTERN_OUTER_K + "pub fn f() { extern crate core as k; let _ = k; }",
            [],
        ),
        (
            _EXTERN_OUTER_K + "pub fn f() { extern crate core as k; { k(); } }",
            [("unused.return", 2, 40)],
        ),
        (
            _EXTERN_OUTER_K + "pub fn f() { extern crate core as k; let _ = || k(); }",
            [],
        ),
    ],
)
def test_extern_crate_module_name_never_binds_a_value(
    source: str, expected: list[Diagnostic]
) -> None:
    """A crate alias names a module, so a bare value reference reaches the outer function."""
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "fn h() -> i32 { 1 }\nuse crate::h as k;\npub fn f() { extern crate core as k; k(); }",
            [("unused.return", 3, 38)],
        ),
        (
            _EXTERN_OUTER_K
            + "pub fn f() { extern crate core as k; let _ = k::ptr::null::<i32>(); }",
            [("unused.function", 1, 4)],
        ),
        (
            "pub fn f() { extern crate serde_json as sj; let _ = sj::to_string(&1); }",
            [("type.broad", 1, 53)],
        ),
        (
            "extern crate h as k;\n" + _EXTERN_OUTER_K + "pub fn f() { k(); }",
            [("unused.return", 3, 14)],
        ),
        (
            "fn h() -> i32 { 1 }\n"
            + _EXTERN_OUTER_K
            + "pub fn f() { extern crate core as k; use crate::h as k; k(); }",
            [("unused.function", 2, 4), ("unused.return", 3, 57)],
        ),
    ],
)
def test_extern_crate_neighbours_keep_their_path_root(
    source: str, expected: list[Diagnostic]
) -> None:
    """A qualified path root still reaches the crate, and an inner alias still wins."""
    assert _diagnostics(source) == expected


_PRECISION_ENCODER = "let p = serde_json::to_string(&1);"


def _print_go(arguments: str) -> str:
    """Spell the encoder fixture whose print macro reads one argument list."""
    return f"pub fn go() {{ {_PRECISION_ENCODER} println!({arguments}); }}"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (_print_go('"{:.*}", 2, msg=p.unwrap()'), []),
        (_print_go('"{:.*} {}", 2, "abc", msg=p.unwrap()'), []),
        (_print_go('"{:.*?}", 2, msg=p.unwrap()'), []),
        (_print_go('"{:0.*}", 2, msg=p.unwrap()'), []),
        (
            "pub fn go() { " + _PRECISION_ENCODER + ' eprintln!("{:.*}", 2, msg=p.unwrap()); }',
            [],
        ),
        (_print_go('"{:*>6.*}", 2, msg=p.unwrap()'), []),
        (_print_go('"{:*<6}", msg=p.unwrap()'), []),
        (
            "pub fn go() { " + _PRECISION_ENCODER + ' { println!("{:.*}", 2, msg=p.unwrap()); } }',
            [],
        ),
        (
            "pub fn go() { let msg_width: usize = 2; "
            + _PRECISION_ENCODER
            + ' println!("{:.*}", msg_width, msg=p.unwrap()); }',
            [],
        ),
    ],
)
def test_precision_and_width_star_consume_a_position(
    source: str, expected: list[Diagnostic]
) -> None:
    """A ``.*`` precision reads the next positional argument before the value; a width
    only accepts a count, while a ``*`` fill needs its own alignment."""
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (_print_go('"{:.*}", 2, p.unwrap()'), []),
        (_print_go('"{0:.1$}", p.unwrap(), 2'), []),
        (_print_go('"{:.1}", msg=p.unwrap()'), []),
        (_print_go('"{:width$}", msg=p.unwrap(), width = 2'), []),
        (_print_go('"{:.width$}", msg=p.unwrap(), width = 2'), []),
        (_print_go('"{1:.*}", 2, msg=p.unwrap()'), []),
        (
            "pub fn go() { let msg_width = 2; "
            + _PRECISION_ENCODER
            + ' println!("{:.*}", msg_width, p.unwrap()); }',
            [],
        ),
        (
            f"pub fn go() {{ {_PRECISION_ENCODER} let x = 1; "
            'println!("{} {:.1}", x, msg=p.unwrap()); }',
            [],
        ),
        (
            f"pub fn go() {{ {_PRECISION_ENCODER} let x = 1; "
            'println!("{:.*} {}", 2, x, msg=p.unwrap().len()); }',
            [("type.broad", 1, 23)],
        ),
    ],
)
def test_fixed_precision_and_explicit_position_consume_nothing(
    source: str, expected: list[Diagnostic]
) -> None:
    """Fixed widths, explicit ``N$`` positions and a derived payload stay internal uses."""
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "struct B { n: i32 }\nstruct C { n: i32 }\ntype Key = B;\n"
            "pub fn f() { use crate::C as Key; fn g(x: &Key) -> i32 { x.n } "
            "let _ = g(&C { n: 1 }); }",
            [("unused.field", 1, 12), ("unused.return", 4, 72)],
        ),
        (
            "struct B { n: i32 }\nstruct C { n: i32 }\ntype Key = B;\n"
            "pub fn f() { type Key = C; fn g(x: &Key) -> i32 { x.n } "
            "let _ = g(&C { n: 1 }); }",
            [("unused.field", 1, 12), ("unused.return", 4, 65)],
        ),
    ],
)
def test_imported_type_name_shadows_the_outer_alias(
    source: str, expected: list[Diagnostic]
) -> None:
    """A use alias names its target type, so the annotation reads that type's fields."""
    assert _diagnostics(source) == expected


_INHERENT_ALIAS = "fn h() -> i32 { 1 }\nuse crate::h as k;\nstruct S;\n"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            _INHERENT_ALIAS + "impl S { const k: i32 = 1; fn m(&self) { k(); } }",
            [("unused.function", 4, 31), ("unused.return", 4, 42)],
        ),
        (
            _INHERENT_ALIAS + "trait T { type K; fn m(&self); }\n"
            "impl T for S { type K = i32; fn m(&self) { k(); } }",
            [("unused.return", 5, 44)],
        ),
        (
            _INHERENT_ALIAS + "trait T { const k: i32; fn m(&self) { k(); } }\n"
            "impl T for S { const k: i32 = 1; }",
            [("unused.return", 4, 39)],
        ),
    ],
)
def test_associated_item_never_answers_a_bare_value_name(
    source: str, expected: list[Diagnostic]
) -> None:
    """An impl's associated items are reached through their type, not by their bare name."""
    assert _diagnostics(source) == expected


def test_guard_operand_between_two_lets_reproduces_the_original_shape() -> None:
    """Only the operand order is reproduced: the reported fixture bound a callable where it
    declared an ``Option``, so the type-correct control lives in the sequence test above."""
    source = (
        _GUARD_FREE_K + "pub fn f(x: Option<Option<fn()>>) -> i32 { "
        "match x { Some(t) if let Some(a) = t && { k(); true } && let Some(k) = a "
        "=> { k(); 0 } _ => 0 } }"
    )
    assert _diagnostics(source) == [("unused.return", 2, 86)]


_MOD_X_ITEMS = "mod a { pub mod X {} pub fn X() {} }\n"
_OUTER_U8 = "fn k() -> u8 { 1 }\n"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            _MOD_X_ITEMS + _OUTER_U8 + "pub fn f() { use crate::a::X::{self as k}; k(); }",
            [("unused.return", 3, 44)],
        ),
        (
            "mod a { pub fn X() {} pub mod X { pub fn y() {} } }\n"
            + _OUTER_U8
            + "pub fn f() { use crate::a::X::y as k; k(); }",
            [("unused.function", 2, 4)],
        ),
        (
            "pub trait Ty {}\n" + _OUTER_U8 + "pub fn f() { use crate::Ty::{self as k}; k(); }",
            [("unused.return", 3, 42)],
        ),
    ],
)
def test_self_import_names_the_parent_item_in_the_type_namespace(
    source: str, expected: list[Diagnostic]
) -> None:
    """A ``self`` import names the parent module or type, never a same-named value."""
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "mod a { pub fn Both() {} pub mod Both { pub fn g() -> i32 { 1 } } }\n"
            "pub fn f() { use crate::a::Both::g as k; k(); }",
            [("unused.return", 2, 42)],
        ),
        (
            "mod a { pub mod Both { pub fn g() -> i32 { 1 } } pub fn Both() {} }\n"
            "pub fn f() { use crate::a::Both::g as k; k(); }",
            [("unused.return", 2, 42)],
        ),
    ],
)
def test_path_segment_only_descends_into_a_module(source: str, expected: list[Diagnostic]) -> None:
    """A middle path segment continues through the module, whatever order declares it."""
    assert _diagnostics(source) == expected


_TRAIT_MEMBER_ALIAS = "fn h() -> i32 { 1 }\nuse crate::h as k;\nstruct S;\n"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            _TRAIT_MEMBER_ALIAS + "trait T { const k: i32; fn m(&self) { k(); } }\n"
            "impl T for S { const k: i32 = 1; }",
            [("unused.return", 4, 39)],
        ),
        (
            _TRAIT_MEMBER_ALIAS
            + "impl S { const k: i32 = 1; fn m(&self) -> i32 { k(); Self::k } }",
            [("unused.function", 4, 31), ("unused.return", 4, 49)],
        ),
        (
            _TRAIT_MEMBER_ALIAS + "impl S { fn m(&self) { k(); } const k: i32 = 1; }",
            [("unused.function", 4, 13), ("unused.return", 4, 24)],
        ),
        (
            _TRAIT_MEMBER_ALIAS + "impl S { const k: i32 = 1; fn m(&self) { k(); } }",
            [("unused.function", 4, 31), ("unused.return", 4, 42)],
        ),
        (
            _TRAIT_MEMBER_ALIAS + "impl S { const k: i32 = 1; fn m(&self) { let _ = Self::k; } }",
            [("unused.function", 4, 31)],
        ),
        (
            _TRAIT_MEMBER_ALIAS + "impl S { const k: i32 = 1; fn m(&self) { let _ = || k(); } }",
            [("unused.function", 4, 31)],
        ),
    ],
)
def test_type_member_list_binds_no_bare_name(source: str, expected: list[Diagnostic]) -> None:
    """An associated item beside a provided trait method is reached through its type only."""
    assert _diagnostics(source) == expected


_QUALIFIED_TYPES = "struct B { n: i32 }\nstruct C { n: i32 }\n"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "struct B { n: i32 }\nstruct C { n: i32 }\n"
            "mod m { type B = crate::C; pub fn f(x: &crate::B) -> i32 { x.n } }",
            [("unused.field", 2, 12)],
        ),
        (
            _QUALIFIED_TYPES + "pub fn f() { use crate::C as B; fn g(x: &crate::B) -> i32 { x.n } "
            "let _ = g(&crate::B { n: 1 }); }",
            [("unused.field", 2, 12), ("unused.return", 3, 75)],
        ),
        (
            _QUALIFIED_TYPES + "pub fn f() { type B = crate::C; fn g(x: &crate::B) -> i32 { x.n } "
            "let _ = g(&crate::B { n: 1 }); }",
            [("unused.field", 2, 12), ("unused.return", 3, 75)],
        ),
        (
            _QUALIFIED_TYPES + "mod m { use crate::C as B; pub fn f(x: &crate::B) -> i32 { x.n } }",
            [("unused.field", 2, 12)],
        ),
        (
            _QUALIFIED_TYPES + "mod m { type B = crate::C; pub fn f(x: &super::B) -> i32 { x.n } }",
            [("unused.field", 2, 12)],
        ),
        (
            _QUALIFIED_TYPES + "mod m { type B = crate::C; type A = crate::B; "
            "pub fn f(x: &A) -> i32 { x.n } }",
            [("unused.field", 2, 12)],
        ),
        (
            _QUALIFIED_TYPES + "mod o { pub struct B { pub n: i32 } }\n"
            "mod m { type B = crate::C; pub fn f(x: &crate::o::B) -> i32 { x.n } }",
            [("unused.field", 1, 12), ("unused.field", 2, 12)],
        ),
        (
            _QUALIFIED_TYPES + "mod a { pub mod b { type B = crate::C; "
            "pub fn f(x: &super::super::B) -> i32 { x.n } } }",
            [("unused.field", 2, 12)],
        ),
        (
            _QUALIFIED_TYPES
            + "mod m { use crate::C as B; pub fn f() { fn g(x: &super::B) -> i32 { x.n } "
            "let _ = g(&super::B { n: 1 }); } }",
            [("unused.field", 2, 12), ("unused.return", 3, 83)],
        ),
        (
            _QUALIFIED_TYPES
            + "mod m { use crate::C as B; pub fn f() { fn g(x: &crate::B) -> i32 { x.n } "
            "let _ = g(&crate::B { n: 1 }); } }",
            [("unused.field", 2, 12), ("unused.return", 3, 83)],
        ),
        (
            _QUALIFIED_TYPES
            + "mod m { type B = crate::C; pub mod inner { pub struct B { pub n: i32 } } "
            "pub fn f(x: &inner::B) -> i32 { x.n } }",
            [("unused.field", 1, 12), ("unused.field", 2, 12)],
        ),
        (
            _QUALIFIED_TYPES
            + "mod m { type B = crate::C; pub fn f(x: &crate::B) -> i32 { x.n } }\n"
            "pub fn g() -> i32 { m::f(&crate::B { n: 1 }) }",
            [("unused.field", 2, 12)],
        ),
        (
            _QUALIFIED_TYPES + "mod m { pub type B = crate::C; }\n"
            "mod n { use crate::m::B; pub fn f(x: &crate::B) -> i32 { x.n } }",
            [("unused.field", 2, 12)],
        ),
    ],
)
def test_qualified_type_path_resolves_from_the_module_it_names(
    source: str, expected: list[Diagnostic]
) -> None:
    """A qualified path resolves from its own module root, never from a same-named alias."""
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            _QUALIFIED_TYPES + "mod m { type B = crate::C; pub fn f(x: &self::B) -> i32 { x.n } }",
            [("unused.field", 1, 12)],
        ),
        (
            _QUALIFIED_TYPES + "mod m { use crate::C as B; pub fn f(x: &self::B) -> i32 { x.n } }",
            [("unused.field", 1, 12)],
        ),
        (
            _QUALIFIED_TYPES + "mod m { type B = crate::C; pub fn f(x: &crate::C) -> i32 { x.n } }",
            [("unused.field", 1, 12)],
        ),
        (
            _QUALIFIED_TYPES + "mod m { type B = crate::C; pub fn f(x: &B) -> i32 { x.n } }",
            [("unused.field", 1, 12)],
        ),
        (
            _QUALIFIED_TYPES
            + "mod m { type B = crate::C; type A = self::B; pub fn f(x: &A) -> i32 { x.n } }",
            [("unused.field", 1, 12)],
        ),
        (
            _QUALIFIED_TYPES
            + "mod m { type B = crate::C; pub fn f() -> crate::B { crate::B { n: 1 } } }\n"
            "pub fn g() -> i32 { m::f().n }",
            [("unused.field", 2, 12)],
        ),
        (
            _QUALIFIED_TYPES
            + "mod m { type B = crate::C; pub fn f(x: &Vec<crate::B>) -> usize { x.len() } }",
            [("unused.field", 1, 12), ("unused.field", 2, 12)],
        ),
    ],
)
def test_qualified_type_path_keeps_self_bare_and_generic_ownership(
    source: str, expected: list[Diagnostic]
) -> None:
    """A ``self`` path, a bare name, a generic argument and a call result keep their owner."""
    assert _diagnostics(source) == expected


_MACRO_USE_PRINT = (
    "macro_rules! println { ($s:literal, $v:ident = $e:expr) => {{ let _ = &$v; }}; "
    "($($t:tt)*) => {{ let _ = 0; }}; }"
)
_ENCODED_PARAMETER = "let p = serde_json::to_string(&1).unwrap();"
_LABEL = 'println!("{p}", p = 1);'


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "mod m {\n#![macro_use]\n" + _MACRO_USE_PRINT + "\n}\n"
            "pub fn f(p: i32) { " + _LABEL + " }\n",
            [],
        ),
        (
            "mod m {\n#![macro_use]\n" + _MACRO_USE_PRINT + "\n}\n"
            "pub fn f(p: i32) { { " + _LABEL + " } }\n",
            [],
        ),
        (
            "mod m {\n//! doc\n#![macro_use]\n" + _MACRO_USE_PRINT + "\n}\n"
            "pub fn f(p: i32) { " + _LABEL + " }\n",
            [],
        ),
        (
            "mod m {\n#![macro_use]\n// comment\n" + _MACRO_USE_PRINT + "\n}\n"
            "pub fn f(p: i32) { " + _LABEL + " }\n",
            [],
        ),
        (
            "mod m {\n#![macro_use]\n" + _MACRO_USE_PRINT + "\n}\n"
            "pub fn f() { " + _ENCODED_PARAMETER + ' println!("{}", p); }\n',
            [("type.broad", 5, 22)],
        ),
    ],
)
def test_inner_macro_use_attribute_exports_the_module(
    source: str, expected: list[Diagnostic]
) -> None:
    """An inner ``#![macro_use]`` attribute exports a module exactly like the outer form."""
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "mod m {\n#![allow(dead_code)]\n" + _MACRO_USE_PRINT + "\n}\n"
            "pub fn f(p: i32) { " + _LABEL + " }\n",
            [("type.suppression", 2, 1), ("unused.parameter", 5, 10)],
        ),
        (
            "pub fn g() { mod m {\n#![macro_use]\n" + _MACRO_USE_PRINT + "\n} }\n"
            "pub fn f(p: i32) { " + _LABEL + " }\n",
            [("unused.parameter", 5, 10)],
        ),
        (
            "pub fn f(p: i32) { " + _LABEL + " }\n"
            "mod m {\n#![macro_use]\n" + _MACRO_USE_PRINT + "\n}\n",
            [("unused.parameter", 1, 10)],
        ),
        (
            "mod m {\n#![macro_use]\n" + _MACRO_USE_PRINT + "\n}\n"
            'pub fn f(p: i32) { let _ = format!("{p}", p = 1); }\n',
            [("unused.parameter", 5, 10)],
        ),
        (
            "mod m {\n#![macro_use]\n" + _MACRO_USE_PRINT + "\n"
            "pub fn f(p: i32) { " + _LABEL + " }\n}\n",
            [],
        ),
    ],
)
def test_inner_macro_use_attribute_keeps_its_textual_boundary(
    source: str, expected: list[Diagnostic]
) -> None:
    """Only an exporting module of the same text scope and macro name hides the call."""
    assert _diagnostics(source) == expected


_MACRO_USE_MODULE = (
    "#[macro_use]\nmod m { pub fn f(p: i32) { " + _LABEL + " } " + _MACRO_USE_PRINT + " }\n"
)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "#[macro_use]\nmod m { pub fn f(p: i32) { "
            + _LABEL
            + " } "
            + _MACRO_USE_PRINT
            + " }\n",
            [("unused.parameter", 2, 18)],
        ),
        (
            "#[macro_use]\nmod m { pub fn f() { "
            + _ENCODED_PARAMETER
            + ' println!("{}", p); } '
            + _MACRO_USE_PRINT
            + " }\n",
            [],
        ),
        (
            _MACRO_USE_MODULE + "pub fn g(p: i32) { " + _LABEL + " }\n",
            [("unused.parameter", 2, 18)],
        ),
        (
            "#[macro_use]\nmod m { pub fn f(p: i32) { { "
            + _LABEL
            + " } } "
            + _MACRO_USE_PRINT
            + " }\n",
            [("unused.parameter", 2, 18)],
        ),
        (
            "#[macro_use]\nmod m { pub fn f(p: i32) { "
            + _LABEL
            + " } "
            + _MACRO_USE_PRINT
            + " pub fn g(p: i32) { "
            + _LABEL
            + " } }\n",
            [("unused.parameter", 2, 18)],
        ),
        (
            "#[macro_use]\nmod m { pub fn f() { "
            + _ENCODED_PARAMETER
            + ' println!("{}", p); } '
            + _MACRO_USE_PRINT
            + " }\n"
            'pub fn g() { let q = serde_json::to_string(&1).unwrap(); println!("{}", q); }\n',
            [("type.broad", 3, 22)],
        ),
        (
            "#[macro_use]\nmod outer { mod m { pub fn f(p: i32) { "
            + _LABEL
            + " } } "
            + _MACRO_USE_PRINT
            + " }\n",
            [("unused.parameter", 2, 30)],
        ),
        (
            "#[macro_use]\nmod m { mod inner { pub fn f(p: i32) { "
            + _LABEL
            + " } } "
            + _MACRO_USE_PRINT
            + " }\n",
            [("unused.parameter", 2, 30)],
        ),
    ],
)
def test_macro_use_module_exports_only_after_it_ends(
    source: str, expected: list[Diagnostic]
) -> None:
    """A call inside an exporting module keeps the definition order of its own item list."""
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "#[macro_use]\nmod m { "
            + _MACRO_USE_PRINT
            + " pub fn f(p: i32) { "
            + _LABEL
            + " } }\n",
            [],
        ),
        (
            "#[macro_use]\nmod m { pub fn f(p: i32) { " + _LABEL + " } "
            "mod inner { " + _MACRO_USE_PRINT + " } }\n",
            [("unused.parameter", 2, 18)],
        ),
        (
            "mod n { pub fn f(p: i32) { "
            + _LABEL
            + " } }\n#[macro_use]\nmod m { "
            + _MACRO_USE_PRINT
            + " }\n",
            [("unused.parameter", 1, 18)],
        ),
        (
            "#[macro_use]\nmod m { " + _MACRO_USE_PRINT + " }\n"
            "mod n { pub fn f(p: i32) { " + _LABEL + " } }\n",
            [],
        ),
        (
            "mod m { " + _MACRO_USE_PRINT + " pub fn f(p: i32) { " + _LABEL + " } }\n",
            [],
        ),
        (
            "mod m { pub fn f(p: i32) { " + _LABEL + " } " + _MACRO_USE_PRINT + " }\n",
            [("unused.parameter", 1, 18)],
        ),
        (
            "#[macro_use]\nmod m { "
            + _MACRO_USE_PRINT
            + " mod inner { pub fn f(p: i32) { "
            + _LABEL
            + " } } }\n",
            [],
        ),
        (
            _MACRO_USE_PRINT + "#[macro_use]\nmod m { pub fn f(p: i32) { " + _LABEL + " } }\n",
            [],
        ),
        (
            _MACRO_USE_MODULE + 'pub fn g(p: i32) { let _ = format!("{p}", p = 1); }\n',
            [("unused.parameter", 2, 18), ("unused.parameter", 3, 10)],
        ),
        (
            _MACRO_USE_MODULE + 'pub fn g(p: i32) { ::std::println!("{p}", p = 1); }\n',
            [("unused.parameter", 2, 18), ("unused.parameter", 3, 10)],
        ),
    ],
)
def test_macro_use_export_keeps_sibling_order_and_macro_identity(
    source: str, expected: list[Diagnostic]
) -> None:
    """A sibling module, a nested definition and a qualified call keep their own scope."""
    assert _diagnostics(source) == expected


def test_inner_macro_use_exports_into_its_own_module_only() -> None:
    """The export of a nested ``#![macro_use]`` module stops at the plain module around it."""
    source = (
        "mod outer {\n    mod m {\n#![macro_use]\n"
        + _MACRO_USE_PRINT
        + "\n    }\n}\n"
        + "pub fn f(p: i32) { "
        + _LABEL
        + " }\n"
    )
    assert _diagnostics(source) == [("unused.parameter", 7, 10)]


def test_outer_and_inner_macro_use_attributes_together_still_shadow_the_call() -> None:
    """An outer and an inner ``#![macro_use]`` attribute on one module export it once."""
    source = (
        "#[macro_use]\nmod m {\n#![macro_use]\n"
        + _MACRO_USE_PRINT
        + "\n}\npub fn f(p: i32) { "
        + _LABEL
        + " }\n"
    )
    assert _diagnostics(source) == []


def _nested_macro_use(depth: int, inner: str, tail: str) -> str:
    """Wrap one inline body in ``depth`` nested ``#[macro_use]`` modules."""
    text = inner
    for level in range(depth):
        text = f"#[macro_use] mod m{level} {{ {text} }}"
    return text + "\n" + tail + "\n"


@pytest.mark.parametrize("depth", [335])
def test_deeply_nested_macro_use_modules_do_not_exhaust_the_stack(depth: int) -> None:
    """A deep chain of exporting modules is walked without consuming Python stack frames.

    The walk spends three frames per level, so 335 levels already cross the interpreter
    limit while 100 levels never could.
    """
    source = _nested_macro_use(depth, _MACRO_USE_PRINT, "pub fn f(p: i32) { " + _LABEL + " }")
    assert _diagnostics(source) == []


def test_deeply_nested_macro_use_modules_keep_the_inner_definition_order() -> None:
    """A call inside the innermost module stays ahead of the macro written after it."""
    source = _nested_macro_use(335, "pub fn f(p: i32) { " + _LABEL + " } " + _MACRO_USE_PRINT, "")
    assert _diagnostics(source) == [("unused.parameter", 1, 7940)]


def test_deeply_nested_macro_use_modules_without_a_macro_stay_standard() -> None:
    """A deep chain that declares no macro leaves the call resolving to the standard macro."""
    source = _nested_macro_use(335, "pub fn g() {}", "pub fn f(p: i32) { " + _LABEL + " }")
    assert _diagnostics(source) == [("unused.parameter", 2, 10)]


@pytest.mark.parametrize(
    ("declaration", "argument"),
    [("struct C;", "&C"), ("struct C(u8);", "&C(1)"), ("struct C {}", "&C {}")],
)
def test_imported_type_alias_reaches_every_struct_shape(declaration: str, argument: str) -> None:
    """A unit, tuple and braced struct all answer a type alias the block import rebinds."""
    source = (
        "struct B {}\n"
        + declaration
        + "\nimpl B { fn val(&self) {} }\n"
        + "impl C { fn val(&self) -> u8 { 1 } }\n"
        + "type Key = B;\n"
        + "pub fn f() { use crate::C as Key; fn g(x: &Key) { x.val(); } let _ = g("
        + argument
        + "); }"
    )
    assert _diagnostics(source) == [("unused.function", 3, 13), ("unused.return", 6, 51)]


def test_tuple_struct_import_keeps_its_value_constructor() -> None:
    """A tuple struct still binds a value, so the call reads the imported constructor."""
    source = (
        "mod a { pub struct X(pub u8); }\nfn k() -> u8 { 1 }\n"
        "pub fn f() { use crate::a::X as k; let x: k = k(1); let _ = x.0; }"
    )
    assert _diagnostics(source) == [("unused.function", 2, 4)]


_CFG_ATTR_MODULE = (
    "#[cfg_attr(any(), macro_use)]\nmod m { " + _MACRO_USE_PRINT + " }\npub fn f(p: i32) { "
)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (_CFG_ATTR_MODULE + _LABEL + " }\n", [("unused.parameter", 3, 10)]),
        (_CFG_ATTR_MODULE + _LABEL + " }\n", [("unused.parameter", 3, 10)]),
        (
            "#[cfg(any())]\nmod m { "
            + _MACRO_USE_PRINT
            + " }\npub fn f(p: i32) { "
            + _LABEL
            + " }\n",
            [("unused.parameter", 3, 10)],
        ),
        (
            "#[cfg_attr(any(), allow(dead_code))]\nmod m { " + _MACRO_USE_PRINT + " }\n"
            "pub fn f(p: i32) { " + _LABEL + " }\n",
            [("type.suppression", 1, 1), ("unused.parameter", 3, 10)],
        ),
    ],
    ids=["Z-D2", "Y-E01", "Y-E04", "Y-E03"],
)
def test_never_active_cfg_attr_keeps_the_module_from_exporting(
    source: str, expected: list[Diagnostic]
) -> None:
    """``any()`` with no predicate is false, so its ``cfg_attr`` applies no attribute.

    Z-D2 and Y-E01 spell the same fixture: both keep the ``macro_use`` inactive.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "#[cfg_attr(all(), macro_use)]\nmod m { " + _MACRO_USE_PRINT + " }\n"
            "pub fn f(p: i32) { " + _LABEL + " }\n",
            [],
        ),
        (
            "#[allow(dead_code)]\nmod m { " + _MACRO_USE_PRINT + " }\n"
            "pub fn f(p: i32) { " + _LABEL + " }\n",
            [("type.suppression", 1, 1), ("unused.parameter", 3, 10)],
        ),
        (
            "#[macro_use]\n#[cfg_attr(any(), macro_use)]\nmod m { " + _MACRO_USE_PRINT + " }\n"
            "pub fn f(p: i32) { " + _LABEL + " }\n",
            [],
        ),
        (
            "mod m {\n#![cfg_attr(not(test), macro_use)]\n" + _MACRO_USE_PRINT + "\n}\n"
            "pub fn f(p: i32) { " + _LABEL + " }\n",
            [],
        ),
    ],
    ids=["Y-E02", "Y-E05", "Y-E06", "W-B06"],
)
def test_cfg_attr_predicates_keep_the_attributes_they_apply(
    source: str, expected: list[Diagnostic]
) -> None:
    """An unchanged predicate keeps today's reading, and a live neighbour still exports."""
    assert _diagnostics(source) == expected


_LEFT_RIGHT = "struct Left { n: i32 }\nstruct Right { n: i32 }\n"


def _hop_target(index: int, kind: str) -> str:
    """Spell one generated alias hop as a bare or a qualified reference to the next name."""
    if kind == "bare" or (kind == "alternating" and index % 2):
        return f"T{index + 1}"
    return f"crate::T{index + 1}"


def _alias_chain_source(hops: int, kind: str, target: str) -> str:
    """Spell a generated alias chain of bare, qualified or alternating hops."""
    chain = "".join(f"type T{index}={_hop_target(index, kind)};" for index in range(hops))
    return f"{chain}type T{hops}={target};"


@pytest.mark.parametrize(
    ("prefix", "hops", "kind", "target", "line"),
    [
        ("", 1040, "alternating", "crate::Left", 2),
        ('#![recursion_limit="4096"]\n', 1040, "alternating", "crate::Left", 3),
        ("", 1000, "alternating", "crate::Left", 2),
        ("", 520, "alternating", "&'static Left", 2),
        ("", 520, "qualified", "Left", 2),
        ("", 520, "bare", "Left", 2),
        ("", 150, "alternating", "Left", 2),
    ],
    ids=["A18", "S05", "UD06", "UD07", "UD08", "UD05", "UD09"],
)
def test_alias_chain_of_thousands_of_hops_ends_at_its_concrete_type(
    prefix: str, hops: int, kind: str, target: str, line: int
) -> None:
    """A mixed alias chain is walked iteratively, so neither its length nor its shape fails.

    A18 and S05 are the E2 reviewer's 1040-hop fixtures; UD06 is the 1000-hop form of
    this round, and the shorter chains keep their evidence.
    """
    source = (
        prefix
        + _LEFT_RIGHT
        + _alias_chain_source(hops, kind, target)
        + "\npub fn read(x: &T0) -> i32 { x.n }\n"
    )
    assert _diagnostics(source) == [("unused.field", line, 16)]


@pytest.mark.parametrize(
    "source",
    [
        (
            "pub struct S { pub n: i32 }\npub type Id<T = S> = T;\n"
            "pub type T = crate::Id;\npub fn f(x: &T) -> i32 { x.n }\n"
        ),
        (
            "pub struct S { pub n: i32 }\npub mod m { pub type Id<T = crate::S> = T; }\n"
            "pub type T = m::Id;\npub fn f(x: &T) -> i32 { x.n }\n"
        ),
        (
            "pub struct S { pub n: i32 }\npub type Id<T = S> = T;\n"
            "pub type T = crate::Id;\npub fn f(x: &crate::T) -> i32 { x.n }\n"
        ),
    ],
    ids=["V1", "V2", "V3"],
)
def test_defaulted_generic_alias_parameter_does_not_recurse(source: str) -> None:
    """`type Id<T = S> = T` reuses the name of the alias `T`, so the walk must terminate."""
    assert _diagnostics(source) == []


@pytest.mark.parametrize(
    "source",
    [
        (
            "pub struct C { n: i32 }\ntype A = m::B;\n"
            "mod m { pub type B = C2; type C2 = super::A; }\npub fn f(x: &A) -> i32 { x.n }\n"
        ),
        (
            "pub struct C { n: i32 }\ntype A = m::B;\n"
            "mod m { pub type B = C2; type C2 = super::A; }\n"
            "pub fn f(x: &crate::A) -> i32 { x.n }\n"
        ),
        (
            "struct Left { n: i32 }\nstruct Right { n: i32 }\ntype Pick = crate::Again;\n"
            "type Again = Pick;\npub fn read(x: &Pick) -> i32 { x.n }\n"
        ),
        (
            "struct S { n: i32 }\ntype A = crate::m::B;\n"
            "mod m { pub(crate) use crate::A as B; }\npub fn f(x: &A) -> i32 { x.n }\n"
        ),
        (
            "struct S { n: i32 }\ntype A = crate::m::B;\n"
            "mod m { pub(crate) use crate::A as B; }\n"
            "pub fn f() { use crate::A as C; let _ = |x: &C| x.n; }\n"
        ),
    ],
    ids=["K1", "K4", "A17", "UD01", "UD02"],
)
def test_type_alias_cycle_terminates_without_recursing(source: str) -> None:
    """Rust rejects an alias cycle (E0391), so the walk keeps the annotation and stops.

    syntax-only reproduction: rustc rejects these declarations, so only the parsed syntax
    is meaningful; the analysis must terminate rather than exhaust the interpreter stack.
    """
    assert _diagnostics(source) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "pub struct C { n: i32 }\ntype A = m::B;\nmod m { pub type B = super::A; }\n"
            "pub fn f(x: &A) -> i32 { x.n }\n",
            [],
        ),
        (
            "pub struct C { n: i32 }\ntype A = B;\ntype B = A;\npub fn f(x: &A) -> i32 { x.n }\n",
            [],
        ),
        (
            "pub struct C { n: i32 }\ntype A = m::B;\n"
            "mod m { pub type B = C2; type C2 = crate::C; }\npub fn f(x: &A) -> i32 { x.n }\n",
            [],
        ),
        (
            "struct S { n: i32 }\ntype A = crate::p::B;\n"
            "mod p { pub(crate) type B = crate::q::C; }\n"
            "mod q { pub(crate) type C = crate::A; }\npub fn f(x: &A) -> i32 { x.n }\n",
            [],
        ),
        (
            "pub struct Left { pub n: i32 }\npub struct Right { pub n: i32 }\n"
            "mod m { pub(crate) use crate::Right as B; }\ntype A = crate::m::B;\n"
            "pub fn f(x: &A) -> i32 { x.n }\n",
            [("unused.field", 1, 23)],
        ),
    ],
    ids=["K2", "K3", "K5", "UD03", "UD04"],
)
def test_alias_cycle_controls_keep_the_evidence_they_reach(
    source: str, expected: list[Diagnostic]
) -> None:
    """A path-only, a bare-only and an acyclic chain keep answering, and a re-export resolves.

    syntax-only reproduction: K2, K3 and UD03 are rejected by rustc as alias cycles.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (_LEFT_RIGHT + "type Pick=Left;\npub fn read(x:&crate::Pick)->i32 {x.n}", 2),
        (
            _LEFT_RIGHT + "type Pick=Left; type Via=crate::Pick;\npub fn read(x:&Via)->i32 {x.n}",
            2,
        ),
        (
            _LEFT_RIGHT + "type Pick=Left;\npub fn f(){let _=|x:&crate::Pick| x.n;}",
            2,
        ),
        (
            _LEFT_RIGHT + "type Pick=&'static crate::Left;\npub fn read(x:&crate::Pick)->i32 {x.n}",
            2,
        ),
        (
            _LEFT_RIGHT + "type Pick=&'static crate::Left; type Via=crate::Pick;\n"
            "pub fn read(x:&Via)->i32 {x.n}",
            2,
        ),
        (
            _LEFT_RIGHT
            + "type Pick=Left; type Alias=crate::Pick;\npub fn read(x:&crate::Alias)->i32 {x.n}",
            2,
        ),
        (
            _LEFT_RIGHT + "type Pick=&'static Left;\npub fn read(x:&crate::Pick)->i32 {x.n}",
            2,
        ),
        (_LEFT_RIGHT + "type Pick=&'static crate::Left;\npub fn read(x:&Pick)->i32 {x.n}", 2),
        (
            _LEFT_RIGHT + "type Pick=crate::Left; type Ref=&'static self::Pick;\n"
            "pub fn read(x:&crate::Ref)->i32 {x.n}",
            2,
        ),
        (
            "struct Left<T> { n:T }\nstruct Right { n:i32 }\ntype Pick=Left<i32>;\n"
            "pub fn f(x:&crate::Pick)->i32{x.n}",
            2,
        ),
        (
            "struct Left<T> { n:T }\nstruct Right { n:i32 }\ntype Pick=crate::Left<i32>;\n"
            "pub fn f(x:&crate::Pick)->i32{x.n}",
            2,
        ),
        (
            _LEFT_RIGHT + "pub fn read(x:&crate::Pick)->i32 {x.n}\ntype Pick=Left;",
            2,
        ),
        (
            _LEFT_RIGHT + "type Pick=Left; type Via=crate::Pick; type End=crate::Via;\n"
            "pub fn read(x:&crate::End)->i32 {x.n}",
            2,
        ),
        (_LEFT_RIGHT + "type Pick=Left;\npub fn f(){let _=move |x:&crate::Pick| x.n;}", 2),
        (
            _LEFT_RIGHT + "type Pick=Left;\npub fn f(){let _=||{let _=|x:&crate::Pick| x.n;};}",
            2,
        ),
        (
            _LEFT_RIGHT + "type Pick=Left;\npub fn f(){fn g(x:&crate::Pick)->i32 {x.n} let _=g;}",
            2,
        ),
        (
            _LEFT_RIGHT + "type Pick=Left;\nstruct H;\n"
            "impl H { fn read(&self, x:&crate::Pick)->i32 {x.n} }\n"
            "pub fn go(h:&H)->i32 {h.read(&Left{n:1})}",
            2,
        ),
        (
            "struct Left<T> { n:T }\nstruct Right { n:i32 }\n"
            "type Pick=Left<i32>; type Via=crate::Pick;\npub fn f(x:&Via)->i32{x.n}",
            2,
        ),
        (
            "struct Left<T> { n:T }\nstruct Right { n:i32 }\ntype Pick=&'static Left<i32>;\n"
            "pub fn f(x:&crate::Pick)->i32{x.n}",
            2,
        ),
        (
            _LEFT_RIGHT
            + "type PickA=Left; type PickB=Right;\npub fn read(x:&crate::PickA)->i32 {x.n}",
            2,
        ),
    ],
    ids=[
        "A01",
        "A02",
        "A07",
        "A08",
        "A09",
        "X01",
        "X02",
        "X03",
        "X10",
        "H01",
        "H02",
        "UA01",
        "UA06",
        "UA07",
        "UA08",
        "UA09",
        "UA10",
        "UA11",
        "UA12",
        "UA17",
    ],
)
def test_qualified_alias_chain_keeps_the_concrete_type_it_ends_at(
    source: str, expected: int
) -> None:
    """`type Pick = Left` makes `&crate::Pick` name `Left`, so the unread field stays visible.

    A bare right-hand name, a reference to it and a generic concrete name all end the
    chain at the declaration they spell.
    """
    assert _diagnostics(source) == [("unused.field", expected, 16)]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "mod m { pub struct Left { pub n: i32 } pub struct Right { pub n: i32 } "
            "type Pick = Left; pub fn read(x: &self::Pick) -> i32 { x.n } }",
            [("unused.field", 1, 63)],
        ),
        (
            "struct Left;\nstruct Right(u8);\ntype Pick=Left;\npub fn f(_: &crate::Pick) {}",
            [],
        ),
        (
            _LEFT_RIGHT + "type Pick=Left;\npub fn read(x:&Pick)->i32 {x.n}",
            [("unused.field", 2, 16)],
        ),
    ],
    ids=["UA02", "UA18", "A19"],
)
def test_alias_chain_terminal_controls_keep_their_evidence(
    source: str, expected: list[Diagnostic]
) -> None:
    """A module-local alias resolves through `self::`, and unit and tuple structs list no field.

    A19 keeps the bare same-module form answering exactly as before.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            _LEFT_RIGHT + "mod a {pub(super) type Pick=crate::Left;} type Pick=Right;\n"
            "pub fn f(){mod a {pub(super) type Pick=crate::Right;} let _=|x:&a::Pick|x.n;}",
            1,
        ),
        (
            _LEFT_RIGHT + "mod a {pub(super) type Pick=crate::Left;} "
            "mod b {pub(super) type Pick=crate::Right;} type Pick=Right;\n"
            "pub fn f(){use crate::b as a; let _=|x:&a::Pick|x.n;}",
            1,
        ),
        (
            _LEFT_RIGHT + "mod a {pub(super) type Pick=crate::Left;}\n"
            "pub fn f(){mod b {pub(super) type Pick=crate::Right;} let _=|x:&b::Pick|x.n;}",
            1,
        ),
        (
            _LEFT_RIGHT + "mod a {pub(super) type Pick=crate::Left;}\n"
            "pub fn f(){mod a {pub(super) type Pick=crate::Right;} let _=|x:&a::Pick|x.n;}",
            1,
        ),
        (
            _LEFT_RIGHT + "mod a { pub(crate) type Pick = crate::Left; }\n"
            "pub fn f() { mod a { pub(crate) type Pick = crate::Right; } "
            "fn g(x: &a::Pick) -> i32 { x.n } let _ = g; }",
            1,
        ),
        (
            _LEFT_RIGHT + "mod a { pub(crate) type Pick = crate::Left; } "
            "mod b { pub(crate) type Pick = crate::Right; }\n"
            "pub fn f() { { use crate::b as a; let _ = |x: &a::Pick| x.n; } }",
            1,
        ),
        (
            _LEFT_RIGHT + "mod a { pub(crate) type Pick = crate::Left; }\n"
            "pub fn f() { loop { mod a { pub(crate) type Pick = crate::Right; } "
            "let _ = |x: &a::Pick| x.n; break; } }",
            1,
        ),
        (
            _LEFT_RIGHT + "mod a { pub(crate) type Pick = crate::Left; }\n"
            "pub fn f() { { { mod a { pub(crate) type Pick = crate::Right; } "
            "let _ = |x: &a::Pick| x.n; } } }",
            1,
        ),
        (
            _LEFT_RIGHT + "mod a { pub(crate) type Pick = crate::Left; }\n"
            "mod outer { pub(crate) fn f() { mod a { pub(crate) type Pick = crate::Right; } "
            "let _ = |x: &a::Pick| x.n; } }",
            1,
        ),
        (
            _LEFT_RIGHT + "mod a { pub(crate) type Pick = crate::Left; } "
            "mod b { pub(crate) type Pick = crate::Right; }\n"
            "pub fn f() { use crate::b as a; fn g(x: &a::Pick) -> i32 { x.n } let _ = g; }",
            1,
        ),
    ],
    ids=["S01", "S02", "S04", "X09", "UB01", "UB02", "UB05", "UB07", "UB10", "UB11"],
)
def test_block_item_list_decides_the_first_segment_of_a_plain_path(
    source: str, expected: int
) -> None:
    """A block-local module or use alias shadows the module of the same name for its block.

    Rust keeps a block's own items visible to the whole block, so `&a::Pick` names the
    block's `a` even when the root module declares the same name.
    """
    assert _diagnostics(source) == [("unused.field", expected, 15)]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            _LEFT_RIGHT + "mod level { pub(super) type Pick=super::Left; } "
            "use crate::level as imported;\npub fn read(x:&imported::Pick)->i32 {x.n}",
            2,
        ),
        (
            _LEFT_RIGHT + "mod level { pub(super) type Pick=super::Left; }\n"
            "pub fn f(){use crate::level as alias; let _=|x:&alias::Pick| x.n;}",
            2,
        ),
        (
            _LEFT_RIGHT + "mod a {pub(super) type Pick=crate::Left;} use crate::a as b;\n"
            "pub fn read(x:&b::Pick)->i32 {x.n}",
            2,
        ),
        (
            _LEFT_RIGHT + "mod a {pub(super) type Pick=crate::Left;} use crate::a as b; "
            "type Pick=Right;\npub fn read(x:&b::Pick)->i32 {x.n}",
            2,
        ),
        (
            _LEFT_RIGHT + "mod b { pub(crate) type Pick = crate::Left; } "
            "mod c { pub(crate) type Pick = crate::Right; }\n"
            "use crate::b as a; use crate::c as d;\npub fn f(x: &a::Pick) -> i32 { x.n }",
            2,
        ),
        (
            _LEFT_RIGHT + "mod level { pub(crate) type Pick = crate::Left; } "
            "mod other { pub(crate) type Pick = crate::Right; }\n"
            "pub fn read(x: &imported::Pick) -> i32 { x.n }\nuse crate::level as imported;",
            2,
        ),
    ],
    ids=["A10", "A13", "X06", "X07", "UB03", "UB04"],
)
def test_use_alias_binds_the_first_segment_of_a_plain_path(source: str, expected: int) -> None:
    """`use crate::level as imported` binds `imported` for every later path in its scope.

    A use declaration is hoisted across its item list, so it answers even when it is
    written after the reader.
    """
    assert _diagnostics(source) == [("unused.field", expected, 16)]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            _LEFT_RIGHT
            + "fn b() {} mod b { pub(crate) type Pick = crate::Right; } use crate::b as a;\n"
            "pub fn f(x: &a::Pick) -> i32 { x.n }",
            [("unused.field", 1, 15)],
        ),
        (
            _LEFT_RIGHT
            + "mod b { pub(crate) type Pick = crate::Right; } fn b() {} use crate::b as a;\n"
            "pub fn f(x: &a::Pick) -> i32 { x.n }",
            [("unused.field", 1, 15), ("unused.function", 3, 51)],
        ),
    ],
    ids=["VB04", "VB05"],
)
def test_use_alias_reaches_the_module_a_named_value_item_does_not_own(
    source: str, expected: list[Diagnostic]
) -> None:
    """A use binding names a module even when a value item of that name is written first.

    Rust keeps modules and values in separate namespaces, so ``use crate::b as a`` binds
    ``a`` to ``mod b`` whichever of the two comes first, and ``&a::Pick`` still reads the
    field of ``Right``. In VB04 the same-named ``fn b`` stays unreported because the later
    ``mod b`` takes the scope's single name slot in the shared index; VB05 writes the
    module first, so that function keeps its slot and stays a reported unused declaration.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            _LEFT_RIGHT + "mod a {pub(super) type Pick=crate::Left;} "
            "mod b {pub(super) type Pick=crate::Right;} type Pick=Right;\n"
            "pub fn f(){use crate::b as a; let _=|x:&self::a::Pick|x.n;}",
            2,
        ),
        (
            _LEFT_RIGHT + "mod a { pub(crate) type Pick = crate::Left; }\n"
            "pub fn f() { mod a { pub(crate) type Pick = crate::Left; } "
            "let _ = |x: &a::Pick| x.n; }",
            2,
        ),
        (
            _LEFT_RIGHT + "mod a { pub(crate) type Pick = crate::Left; }\n"
            "pub fn f() { mod a { pub(crate) type Pick = crate::Right; } "
            "let _ = |x: &crate::a::Pick| x.n; }",
            2,
        ),
    ],
    ids=["S03", "UB08", "UB12"],
)
def test_first_segment_controls_keep_the_module_they_always_named(
    source: str, expected: int
) -> None:
    """`self::` and `crate::` start where they always did, and an agreeing block alias keeps it."""
    assert _diagnostics(source) == [("unused.field", expected, 16)]


_EPRINT_MACRO = "macro_rules! eprintln { ($s:literal,$v:ident=$e:expr) => {{let _=&$v;}}; }"
_PRINT_MACRO = "macro_rules! print { ($s:literal,$v:ident=$e:expr) => {{let _=&$v;}}; }"
_EPRINT_CALL = 'pub fn show(p:i32){eprintln!("{p}",p=7);}'
_EPRINT_PAYLOAD = "macro_rules! eprint { ($fmt:literal, $v:expr) => {{ let _=&$v; }}; }"
_EPRINT_EMIT = 'pub fn emit(){let p=serde_json::to_string(&2).unwrap(); eprint!("{}",p);}'


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "mod layer0 {#![cfg(any())] #![macro_use] " + _EPRINT_MACRO + "}\n" + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "mod layer0 {#![macro_use]#[cfg(any())] " + _EPRINT_MACRO + "}\n" + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "#[cfg(any())]mod layer0 {#![macro_use] " + _EPRINT_MACRO + "}\n" + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "#[macro_use] mod layer0 {mod layer1 {#![cfg(any())] #![macro_use] "
            + _EPRINT_MACRO
            + "}}\n"
            + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "mod layer0 {#![macro_use]#[cfg(any())] #[macro_use]mod layer1 {"
            + _EPRINT_MACRO
            + "}}\n"
            + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "#[cfg(any())] #[macro_use]mod layer0 {" + _EPRINT_MACRO + "}\n" + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "#[macro_use] #[cfg(any())]mod layer0 {" + _EPRINT_MACRO + "}\n" + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "#[macro_use]mod layer0 {#[cfg(any())] " + _EPRINT_MACRO + "}\n" + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "#[macro_use]mod layer0 {#![cfg(any())] " + _EPRINT_MACRO + "}\n" + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "mod layer0 {#![cfg(any())] #![macro_use]" + _EPRINT_PAYLOAD + "}\n" + _EPRINT_EMIT,
            [],
        ),
        (
            "mod layer0 {#![macro_use] #[cfg(any())]" + _EPRINT_PAYLOAD + "}\n" + _EPRINT_EMIT,
            [],
        ),
        (
            "#[cfg(any())] #[macro_use]mod layer0 {" + _EPRINT_PAYLOAD + "}\n" + _EPRINT_EMIT,
            [],
        ),
    ],
    ids=["C06", "F01", "F03", "S06", "S07", "C04", "C05", "F02", "F04", "E01", "E02", "E04"],
)
def test_cfg_any_disabled_module_exports_no_macro(source: str, expected: list[Diagnostic]) -> None:
    """`cfg(any())` is the empty disjunction, so the item it marks is removed from the file.

    The attribute can sit on the exporter, on a nested exporter or on the macro itself; the
    standard macro keeps its own identity, and an `eprint!` payload reaching the output is
    no longer consumed by a macro of the same name.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "#[cfg(any())] #[macro_use] mod layer0 { #[macro_use] mod layer1 { "
            + _EPRINT_MACRO
            + " } }\n"
            + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "#[macro_use] mod layer0 { #[cfg(any())] #[macro_use] mod layer1 { "
            + _EPRINT_MACRO
            + " } }\n"
            + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "#[macro_use] mod layer0 { #[macro_use] mod layer1 { #![cfg(any())] "
            + _EPRINT_MACRO
            + " } }\n"
            + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "#[macro_use] mod layer0 { #![macro_use] #[cfg(any())] macro_rules! println { "
            "($s:literal,$v:ident=$e:expr) => {{let _=&$v;}}; } }\n"
            'pub fn show(p:i32){println!("{p}",p=7);}',
            [("unused.parameter", 2, 13)],
        ),
        (
            "mod layer0 { #![macro_use] #[cfg(any())] "
            + _EPRINT_MACRO
            + " "
            + _PRINT_MACRO
            + " }\n"
            + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "/// doc\n#[macro_use]\n#[cfg(any())]\nmod layer0 { "
            + _EPRINT_MACRO
            + " }\n"
            + _EPRINT_CALL,
            [("unused.parameter", 5, 13)],
        ),
        (
            "mod layer0 { #![macro_use] mod layer1 { #![cfg(any())] #![macro_use] "
            + _EPRINT_MACRO
            + " } }\n"
            + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "#[macro_use] mod l0 { #[macro_use] mod l1 { #[cfg(any())] #[macro_use] mod l2 { "
            + _EPRINT_MACRO
            + " } } }\n"
            + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "#[cfg(any())] #[macro_use] mod off { "
            + _EPRINT_MACRO
            + " } #[macro_use] mod on { "
            + _PRINT_MACRO
            + " }\n"
            + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "mod layer0 { #![cfg(any())] #![macro_use] "
            + _EPRINT_MACRO
            + ' pub fn inner(p:i32){eprintln!("{p}",p=7);} }\n'
            + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "#[cfg(any())] " + _EPRINT_MACRO + "\n" + _EPRINT_CALL,
            [("unused.parameter", 2, 13)],
        ),
        (
            "mod m { #[cfg(any())] "
            + _EPRINT_MACRO
            + ' pub fn inner(p:i32){eprintln!("{p}",p=7);} }\n'
            + _EPRINT_CALL,
            [("unused.parameter", 1, 111), ("unused.parameter", 2, 13)],
        ),
    ],
    ids=[
        "UC01",
        "UC02",
        "UC03",
        "UC04",
        "UC05a",
        "UC07",
        "UC08",
        "UC09",
        "UC13",
        "UC14",
        "UC15",
        "UC16",
    ],
)
def test_nested_exporter_and_macro_attributes_are_removed_together(
    source: str, expected: list[Diagnostic]
) -> None:
    """A disabled nested exporter, macro or block keeps its own text order.

    The preprocessor removes the disabled item wherever it sits, while a call inside a
    removed module still sees the macro written ahead of it as plain text.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "mod layer0 {#![macro_use]" + _EPRINT_PAYLOAD + "}\n" + _EPRINT_EMIT,
            [("type.broad", 2, 21)],
        ),
        (
            "mod layer0 {#![macro_use]#[cfg(all())] " + _EPRINT_MACRO + "}\n" + _EPRINT_CALL,
            [],
        ),
        (
            "mod layer0 { #![macro_use] "
            + _EPRINT_MACRO
            + " #[cfg(any())] "
            + _PRINT_MACRO
            + " }\n"
            + _EPRINT_CALL,
            [],
        ),
        (_EPRINT_MACRO + "\n" + _EPRINT_CALL, []),
    ],
    ids=["E03", "F05", "UC05b", "UC17"],
)
def test_active_exporters_keep_consuming_the_payload(
    source: str, expected: list[Diagnostic]
) -> None:
    """An active exporter, `all()` and a text-scope macro ahead of the call still shadow it."""
    assert _diagnostics(source) == expected


_DISABLED_BINDING_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "III-off-use": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn run(){#[cfg(any())]use crate::b as a;let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 2, 12)],
    ),
    "III-off-mod": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "pub fn run(){#[cfg(any())]mod a {pub(crate) type Pick=crate::R;}let"
            " _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 2, 12)],
    ),
    "III-off-inner-mod": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "pub fn run(){mod a {#![cfg(any())] pub(crate) type Pick=crate::R;}let"
            " _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 2, 12)],
    ),
    "III-disabled-root-use": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::L;} mod c{pub(crate) type Pick=crate::R;}"
            " #[cfg(any())]use crate::b as a;use crate::c as a;pub fn run(){let"
            " _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "III-off-then-live": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn run(){#[cfg(any())]use crate::a as a;use crate::b as a;let"
            " _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "III-off-mod-live-use": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn run(){#[cfg(any())]mod a {pub(crate) type Pick=crate::L;}use crate::b"
            " as a;let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 c01": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn run(){#[cfg(any())]use crate::b as a;let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 2, 12)],
    ),
    "p19 c02": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "pub fn run(){#[cfg(any())]mod a {pub(crate) type Pick=crate::R;}let"
            " _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 2, 12)],
    ),
    "p19 c03": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "pub fn run(){mod a {#![cfg(any())] pub(crate) type Pick=crate::R;}let"
            " _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 2, 12)],
    ),
    "p19 c04": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::L;} mod c{pub(crate) type Pick=crate::R;}"
            " #[cfg(any())]use crate::b as a;use crate::c as a;pub fn run(){let"
            " _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 c05": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn run(){#[cfg(any())]use crate::a as a;use crate::b as a;let"
            " _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 c06": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn run(){use crate::b as a;#[cfg(any())]use crate::a as a;let"
            " _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 c07": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn run(){#[cfg(any())]mod a {pub(crate) type Pick=crate::L;}use crate::b"
            " as a;let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 c08": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn run(){use crate::b as a;#[cfg(any())]mod a {pub(crate) type"
            " Pick=crate::L;}let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 c09": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn run(){mod a {pub(crate) type Pick=crate::L;}#[cfg(any())]use crate::b"
            " as a;let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 2, 12)],
    ),
    "p19 c10": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn run(){#[cfg(any())]use crate::b as a;#[cfg(any())]use crate::b as"
            " a;let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 2, 12)],
    ),
    "p19 c11": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "mod o {#[cfg(any())] use super::b as a; use super::a; pub(crate) fn f(){let"
            " _=|x:&a::Pick|x.v;}}\n"
        ),
        [("unused.field", 2, 12)],
    ),
    "p19 c12": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn run(){\n"
            "/// doc\n"
            "#[cfg(any())]\n"
            "use crate::b as a;\n"
            "let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 2, 12)],
    ),
    "p19 c13": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn run(){#[cfg(any())]use crate::R as a;let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 2, 12)],
    ),
}


_BOUND_FIRST_SEGMENT_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "III-crate-root-alias": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Pick=R;mod b{pub(crate) type Pick=crate::L;} use crate::b as a; pub fn"
            " run(){use crate as a;let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "III-unresolved-inner-binding": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::L;} use crate::b as a; pub mod c{pub(crate)"
            " type Pick=crate::R;} mod p{pub use crate::c as hop;}\n"
            "pub fn run(){use crate::p::hop as a;let _=|x:&a::Pick|x.v;}"
        ),
        [],
    ),
    "III-reexport": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "pub mod b {pub(crate) type Pick=crate::R;} mod p{pub use crate::b as hop;}\n"
            "pub fn run(){use crate::p::hop as a;let _=|x:&a::Pick|x.v;}"
        ),
        [],
    ),
    "III-relative-shadows-outer-binding": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::L;} use crate::b as a; mod c{pub(crate)"
            " type Pick=crate::R;}\n"
            "pub fn run(){use c as a;let _=|x:&a::Pick|x.v;}"
        ),
        [],
    ),
    "III-relative-use": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn run(){use b as a;let _=|x:&a::Pick|x.v;}"
        ),
        [],
    ),
    "p18 B08": (
        (
            "struct Left { n: i32 }\n"
            "struct Right { n: i32 }\n"
            "mod a { pub(crate) type Pick = crate::Left; }\n"
            "mod b { pub(crate) type Pick = crate::Right; }\n"
            "mod r { pub(crate) use crate::b as a; }\n"
            "pub fn f() { use crate::r::a; let _ = |x: &a::Pick| x.n; }"
        ),
        [],
    ),
    "p19 d01": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Pick=R;mod b{pub(crate) type Pick=crate::L;} use crate::b as a; pub fn"
            " run(){use crate as a;let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 d02": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Pick=R; mod a {pub(crate) type Pick=crate::L;} pub fn run(){use crate as"
            " a;let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 d03": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Pick=crate::L; mod a {pub(crate) type Pick=crate::R;} mod o{ pub fn"
            " f(){use crate as a;let _=|x:&a::Pick|x.v;}}\n"
        ),
        [("unused.field", 2, 12)],
    ),
    "p19 d04": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Pick=crate::L; mod a {pub(crate) type Pick=crate::R;} mod o { use crate"
            " as a; pub(crate) fn f(){let _=|x:&a::Pick|x.v;} }\n"
        ),
        [("unused.field", 2, 12)],
    ),
    "p19 d05": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "mod o { mod a {pub(crate) type Pick=crate::L;} pub fn f(){use crate::b as"
            " a;let _=|x:&a::Pick|x.v;} }\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 d06": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "pub mod b {pub(crate) type Pick=crate::R;} mod p{pub use crate::b as hop;}\n"
            "pub fn run(){use crate::p::hop as a;let _=|x:&a::Pick|x.v;}"
        ),
        [],
    ),
    "p19 d08": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn run(){use b as a;let _=|x:&a::Pick|x.v;}"
        ),
        [],
    ),
    "p19 d09": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "mod c{pub(crate) type Pick=crate::L;}\n"
            "pub fn run(){use b as a;{use crate::c as a;let _=|x:&a::Pick|x.v;}}"
        ),
        [("unused.field", 2, 12)],
    ),
    "p19 d10": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "mod c{pub(crate) type Pick=crate::L;}\n"
            "pub fn run(){use crate::c as a;{use b as a;let _=|x:&a::Pick|x.v;}}"
        ),
        [],
    ),
    "p19 d11": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Pick=R;mod b{pub(crate) type Pick=crate::L;} pub fn run(){use crate::b"
            " as a;{use crate as a;let _=|x:&a::Pick|x.v;}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 d12": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Pick=R;mod b{pub(crate) type Pick=crate::L;} pub fn"
            " run(){#[cfg(any())]use crate::b as a;use crate as a;let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 d13": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Pick=R;mod b{pub(crate) type Pick=crate::L;} pub fn run(){use"
            " crate::{self as a};let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 d14": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "mod o { use super::b as a; pub(crate) fn f(){let _=|x:&a::Pick|x.v;} }\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 d15": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod o { mod a {pub(crate) type Pick=crate::L;} mod b {pub(crate) type"
            " Pick=crate::R;} pub(crate) fn f(){ use b as a; let _=|x:&a::Pick|x.v; } }\n"
        ),
        [],
    ),
}


_TYPE_PARAMETER_FIRST_SEGMENT_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "III-generic-shadow": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::L;} use crate::b as A; pub trait T{type"
            " Pick;}\n"
            "pub fn run<A:T<Pick=R>>(x:&A::Pick)->i32{x.v}"
        ),
        [],
    ),
    "p19 e01": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::L;} use crate::b as A; pub trait T{type"
            " Pick;}\n"
            "pub fn run<A:T<Pick=R>>(x:&A::Pick)->i32{x.v}"
        ),
        [],
    ),
    "p19 e03": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::L;} use crate::b as A; pub trait T{type"
            " Pick;} pub struct S<A>(A);\n"
            "impl<A:T<Pick=R>> S<A>{pub fn g(x:&A::Pick)->i32{x.v}}"
        ),
        [],
    ),
    "p19 e04": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::L;} use crate::b as A; pub trait T{type"
            " Pick;}\n"
            "pub fn run<A:T<Pick=R>>(){let _=|x:&A::Pick|x.v;}"
        ),
        [],
    ),
    "p19 e05": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::L;} use crate::b as A; pub trait T{type"
            " Pick;}\n"
            "pub trait Tr<A:T<Pick=R>>{fn d(x:&A::Pick)->i32{x.v}}"
        ),
        [],
    ),
    "p19 e06": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::L;} use crate::b as A; pub trait T{type"
            " Pick;}\n"
            "pub fn outer<A:T<Pick=R>>(){fn inner<A:T<Pick=R>>(x:&A::Pick)->i32{x.v}}"
        ),
        [("unused.function", 4, 32)],
    ),
    "p19 e07": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn run<'a>(x:&'a a::Pick)->i32{x.v}"
        ),
        [("unused.field", 2, 12)],
    ),
    "p19 e08": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn run<const a:usize>(x:&a::Pick)->i32{x.v}"
        ),
        [("unused.field", 2, 12)],
    ),
    "p19 e09": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::L;} use crate::b as A; pub trait T{type"
            " Pick;}\n"
            "pub fn run<A>(x:&A::Pick)->i32 where A:T<Pick=R> {x.v}"
        ),
        [],
    ),
    "p19 e10": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::L;} use crate::b as A; pub trait T{type"
            " Pick;}\n"
            "pub fn n(x:&A::Pick)->i32{x.v}"
        ),
        [("unused.field", 2, 12)],
    ),
    "p19 e10b": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::L;} use crate::b as A; pub trait T{type"
            " Pick;}\n"
            "pub fn m<A:T<Pick=R>>(_x:&A::Pick){} pub fn n(x:&A::Pick)->i32{x.v}"
        ),
        [("unused.field", 2, 12)],
    ),
    "p19 e11": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::L;} pub trait T{type Pick;} pub struct"
            " S<A:T<Pick=R>>{p:A::Pick}\n"
            "impl<A:T<Pick=R>> S<A>{pub fn g(&self)->i32{self.p.v}}"
        ),
        [],
    ),
    "p19 e12": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::L;} use crate::b as A; pub trait T{type"
            " Pick;} pub trait U{}\n"
            "pub fn run<A:T<Pick=R>+U>(x:&A::Pick)->i32{x.v}"
        ),
        [],
    ),
}


_ABSOLUTE_FIRST_SEGMENT_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "p19 f02": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api; pub mod actual {pub(crate) type Pick=crate::R;} mod"
            " shim{pub mod actual{pub(crate) type Pick=crate::L;}}\n"
            "pub fn run(){use crate::shim as api; let _=|x:&api::actual::Pick|x.v;}"
        ),
        [("unused.field", 2, 12)],
    ),
    "p19 f05": (
        (
            "extern crate self as api; pub mod actual { pub fn f() -> i32 { 1 } }\n"
            "mod shim{pub mod actual{pub fn f(){}}}\n"
            "pub fn run(){use crate::shim as api; ::api::actual::f();}"
        ),
        [],
    ),
    "p19 f06": (
        (
            "extern crate self as api; pub mod actual { pub fn f() -> i32 { 1 } }\n"
            "mod shim{pub mod actual{pub fn f(){}}}\n"
            "pub fn run(){use crate::shim as api; api::actual::f();}"
        ),
        [],
    ),
    "p19 f07": (
        (
            "struct String { n: i32 }\n"
            "type Pick = ::std::string::String;\n"
            "pub fn read(x: &Pick) -> usize { x.len() }\n"
            "pub fn mk() -> String { String { n: 1 } }"
        ),
        [("unused.field", 1, 17)],
    ),
    "p19 f08": (
        (
            "struct String { n: i32 }\n"
            "pub fn read(x: &::std::string::String) -> usize { x.len() }\n"
            "pub fn mk() -> String { String { n: 1 } }"
        ),
        [("unused.field", 1, 17)],
    ),
    "p19 f10": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Start=::std::string::String;\n"
            "pub fn run(x:&crate::Start)->usize{x.len()}"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12)],
    ),
}


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_DISABLED_BINDING_CASES.values()),
    ids=list(_DISABLED_BINDING_CASES),
)
def test_disabled_item_binding_never_names_the_first_segment(
    source: str, expected: list[Diagnostic]
) -> None:
    """A `cfg(any())` item binds nothing, so it never answers for a plain first segment.

    The item list keeps searching outward for the module that does bind the name, and
    among the active candidates a nested module still answers before a use declaration.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_BOUND_FIRST_SEGMENT_CASES.values()),
    ids=list(_BOUND_FIRST_SEGMENT_CASES),
)
def test_bound_first_segment_ends_the_outward_module_search(
    source: str, expected: list[Diagnostic]
) -> None:
    """A bound name decides the first segment even when the file declares no module for it.

    `use crate as name` names the file root, `use crate::{self as name}` names the same
    root, and a relative or re-exported target keeps the annotation unresolved instead of
    reaching the same-named module of an outer scope. The unresolved rows assert the
    approved stop: resolving them would need multi-hop re-exports or relative `use` paths,
    and the Rust-correct `unused.field (1,12)` would be an equally accepted value.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_TYPE_PARAMETER_FIRST_SEGMENT_CASES.values()),
    ids=list(_TYPE_PARAMETER_FIRST_SEGMENT_CASES),
)
def test_visible_type_parameter_is_not_a_module_first_segment(
    source: str, expected: list[Diagnostic]
) -> None:
    """A type parameter visible at the use site stops the lookup before any module.

    A function's parameters also cover its body and a method sees the impl or trait
    parameters, while a lifetime or const parameter declares no type name and a sibling
    function still reaches the module alias written at the file root.
    """
    assert _diagnostics(source) == expected


_CRATE_SELF_ALIAS_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "III-absolute-extern-self": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api; pub mod actual {pub(crate) type Pick=crate::R;} mod"
            " shim{pub mod actual{pub(crate) type Pick=crate::L;}}\n"
            "pub fn run(){use crate::shim as api; let _=|x:&::api::actual::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 f01": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api; pub mod actual {pub(crate) type Pick=crate::R;} mod"
            " shim{pub mod actual{pub(crate) type Pick=crate::L;}}\n"
            "pub fn run(){use crate::shim as api; let _=|x:&::api::actual::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 f04": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api; pub mod actual {pub(crate) type Pick=crate::R;}\n"
            "pub fn run(){mod api{pub mod actual{pub(crate) type Pick=crate::L;}} let"
            " _=|x:&::api::actual::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 f09": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api; pub mod actual {pub(crate) type Pick=crate::R;} mod"
            " shim{pub mod actual{pub(crate) type Pick=crate::L;}}\n"
            "pub fn run(){use crate::shim as api; {let _=|x:&::api::actual::Pick|x.v;}}"
        ),
        [("unused.field", 1, 12)],
    ),
}


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_ABSOLUTE_FIRST_SEGMENT_CASES.values()),
    ids=list(_ABSOLUTE_FIRST_SEGMENT_CASES),
)
def test_absolute_first_segment_leaves_the_file_before_any_lookup(
    source: str, expected: list[Diagnostic]
) -> None:
    """A leading `::` names a crate outside this file, so no block or module binding answers it.

    The relative control still follows the block alias, and a local struct of the same
    name keeps its own unused field because the absolute path never reaches it. The
    external rows assert the approved stop; the Rust-correct value would be an equally
    accepted alternative.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_CRATE_SELF_ALIAS_CASES.values()),
    ids=list(_CRATE_SELF_ALIAS_CASES),
)
def test_absolute_first_segment_through_the_crate_self_alias_starts_at_the_root(
    source: str, expected: list[Diagnostic]
) -> None:
    """A leading `::X` starts at the crate root when an `extern crate self as X` declares X.

    The path then reaches the root module of that name instead of a block alias of the
    same name, so the struct the root alias names keeps its field while the struct the
    block alias names loses it. A block binding still never answers a leading `::`.
    """
    assert _diagnostics(source) == expected


_UNCONFIRMED_ALIAS_TARGET_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "II-reexport-decoy": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod p {pub(crate) use crate::q::Mid as L;} mod q {pub(crate) use crate::R as"
            " Mid;} type Start=crate::p::L;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [],
    ),
    "p19 a01": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod p {pub(crate) use crate::q::Mid as L;} mod q {pub(crate) use crate::R as"
            " Mid;} type Start=crate::p::L;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [],
    ),
    "p19 a02": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod p {pub(crate) use crate::q::Mid as L;} mod q {pub(crate) use crate::R as"
            " Mid;} type Start=crate::p::L;\n"
            "pub fn run(x:&Start)->i32{x.v}"
        ),
        [],
    ),
    "p19 a03": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod p {pub(crate) use crate::R as L;} type Start=crate::p::L;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 a05": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod p {pub(crate) use crate::q::Mid as L;} mod q {pub(crate) use crate::R as"
            " Mid;} type Start=self::p::L;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [],
    ),
    "p19 a06": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod p {pub(crate) use crate::q::Mid as L;} mod q {pub(crate) use crate::R as"
            " Mid;} mod o{type Start=super::p::L; pub fn run(x:&Start)->i32{x.v}}\n"
        ),
        [],
    ),
    "p19 a07": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod p {pub(crate) use crate::q::Mid as L;} mod q {pub(crate) use"
            " crate::r::Inner as Mid;} mod r{pub(crate) use crate::R as Inner;} type"
            " Start=crate::p::L;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [],
    ),
    "p19 a08": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod p {pub(crate) type L=crate::R;} type Start=crate::p::L;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [("unused.field", 1, 12)],
    ),
    "p19 a09": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod p {pub(crate) struct L { pub(crate) v:i32 }} type Start=crate::p::L;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12)],
    ),
    "p19 a10": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod p {pub(crate) use crate::q::Mid as L;} mod q {pub(crate) use crate::R as"
            " Mid;} type Start=crate::p::L;\n"
            "pub fn run(){let _=|x:&crate::Start|x.v;}"
        ),
        [],
    ),
    "p19 a12": (
        (
            "enum L { V(i32) }\n"
            "struct R { v:i32 }\n"
            "mod p {pub(crate) use crate::q::Mid as L;} mod q {pub(crate) use crate::R as"
            " Mid;} type Start=crate::p::L;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [],
    ),
    "p19 a13": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod p {use std::process::Output; pub(crate) type Start=Output;}\n"
            "pub fn run(x:&crate::p::Start)->i32{x.status.code().unwrap_or(0)}"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12)],
    ),
    "p19 a14": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod p {#[cfg(any())] pub(crate) use crate::q::Mid as L; pub(crate) use"
            " crate::R as L;} mod q {pub(crate) use crate::L as Mid;} type"
            " Start=crate::p::L;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [("unused.field", 1, 12)],
    ),
}


_OWN_ALIAS_PARAMETER_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "II-identity-default-homonym": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<L=R>=L; type Start=crate::Id;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [],
    ),
    "p19 b01": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<L=R>=L; type Start=crate::Id;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [],
    ),
    "p19 b02": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<L>=L; type Start=crate::Id<R>;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [],
    ),
    "p19 b03": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<L=R>=L; type Start=Id;\n"
            "pub fn run(x:&Start)->i32{x.v}"
        ),
        [],
    ),
    "p19 b04": (
        ("struct L { v:i32 }\nstruct R { v:i32 }\ntype Id<L=R>=L;\npub fn run(x:&Id)->i32{x.v}"),
        [],
    ),
    "p19 b05": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<L=R>=Vec<L>; type Start=crate::Id;\n"
            "pub fn run(x:&crate::Start)->i32{x[0].v}"
        ),
        [],
    ),
    "p19 b07": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<L=R>=L; type Start=crate::Id<crate::L>;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [],
    ),
    "p19 b08": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<V=L>=V;type Next=crate::Id;type Start=self::Next;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [],
    ),
    "p19 b09": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<X=R>=X; type X=crate::Id;\n"
            "pub fn run(x:&X)->i32{x.v}"
        ),
        [],
    ),
    "p19 b10": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id = L; type Start=crate::Id;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [("unused.field", 2, 12)],
    ),
    "p19 b11": (
        (
            "struct R { v:i32 }\n"
            "type Id<L=R>=L; type Start=crate::Id;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [],
    ),
    "p19 b13": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod m {pub(crate) type Id<L=crate::R>=L;} type Start=crate::m::Id;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [],
    ),
    "p19 b14": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<'a,L=R>=L; type Start=crate::Id<'static>;\n"
            "pub fn run(x:&crate::Start)->i32{x.v}"
        ),
        [],
    ),
}


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_UNCONFIRMED_ALIAS_TARGET_CASES.values()),
    ids=list(_UNCONFIRMED_ALIAS_TARGET_CASES),
)
def test_unconfirmed_in_file_alias_target_keeps_the_annotation(
    source: str, expected: list[Diagnostic]
) -> None:
    """A qualified alias target the file owns but does not declare confirms nothing.

    Neither the final segment nor a same-named declaration elsewhere in the file is
    evidence for the type, so the annotation keeps its own reading; a single-hop
    re-export, an in-module alias and a concrete struct still reach their field.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_OWN_ALIAS_PARAMETER_CASES.values()),
    ids=list(_OWN_ALIAS_PARAMETER_CASES),
)
def test_alias_right_hand_side_naming_its_own_parameter_stops_the_chain(
    source: str, expected: list[Diagnostic]
) -> None:
    """`type Id<L = R> = L` names its parameter, not a same-named type of the file.

    The chain stops without substituting a default or argument, while an alias without
    that parameter still follows a homonym the file declares.
    """
    assert _diagnostics(source) == expected


_STOPPED_PATH_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "a-reexported-module-in-middle": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) use crate::q::m as hop;}mod q{pub mod "
            "m{pub(crate) type L=crate::R;}}\n"
            "type Alias=crate::p::hop::L;\n"
            "pub fn read(x:&Alias)->i32{x.v}"
        ),
        [],
    ),
    "a-promoted-root-can-confirm-terminal": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) use crate::q::inner as sub;}mod q{pub(crate) mod "
            "inner{pub(crate) type L=crate::R;}}\n"
            "pub fn go(){use crate as a;type Alias=a::p::sub::L;let "
            "_=|x:&Alias|->i32{x.v};}"
        ),
        [],
    ),
    "a-reexport-repeated-module-two-hops": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) use crate::q::hop as m;}mod q{pub(crate) use "
            "crate::target as hop;}pub mod target{pub(crate) type "
            "L=crate::R;}type Start=crate::p::m::L;\n"
            "pub fn read(x:&Start)->i32{x.v}"
        ),
        [],
    ),
    "a-same-annotation-as-root-struct": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) use crate::q::Hop as R;}mod q{pub(crate) use "
            "crate::R as Hop;}mod m{type Id=crate::p::R;pub fn "
            "read(x:&Id)->i32{x.v}}"
        ),
        [],
    ),
    "a-same-annotation-after-import": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) use crate::q::Hop as R;}mod q{pub(crate) use "
            "crate::R as Hop;}mod m{pub(crate) type Id=crate::p::R;}pub fn "
            "go(){use crate::m::Id;let _=|x:&Id|->i32{x.v};}"
        ),
        [],
    ),
    "e-associated-path-after-alias": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod m{pub(crate) type L=crate::L;} use m as A; trait Tr{type "
            "L;}struct W;impl Tr for W{type L=R;}type Alias<A>=<A as Tr>::L;\n"
            "pub fn read(x:&Alias<W>)->i32{x.v}"
        ),
        [],
    ),
    "e-bound-stopped-after-aliased-annotation": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "trait Tr{type L;}struct W;impl Tr for W{type L=R;} mod A "
            "{pub(crate) type L=crate::R;}type Alias<A:Tr>=A::L;type "
            "Go=Alias<W>;\n"
            "pub fn read(x:&Go)->i32{x.v}"
        ),
        [],
    ),
    "e-generic-own-helper-conditional": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod A{pub(crate) type Id=crate::R;}trait Tr{type Id;}struct "
            "W;impl Tr for W{type Id=R;}type Alias<A:Tr>=A::Id;type "
            "Go=Alias<W>;\n"
            "pub fn read(x:&Go)->i32{x.v}"
        ),
        [],
    ),
    "e-generic-direct-last-segment": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "trait Trait{type Id;}mod A{pub(crate) type Id=crate::R;} pub fn "
            "go<A:Trait<Id=R>>(x:&A::Id)->i32{x.v}"
        ),
        [],
    ),
    "f-absolute-extern-self-local-terminal": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api;pub mod m{pub(crate) type L=crate::R;}\n"
            "pub fn go(){use crate as api;type Alias=::api::m::L;let "
            "_=|x:&Alias|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "f-absolute-extern-self-specific": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api;pub mod m{pub(crate) type L=crate::R;}\n"
            "pub fn go(){use crate::m as api;type Alias=::api::m::L;let "
            "_=|x:&Alias|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "f-absolute-extern-self-direct": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api;pub mod m{pub(crate) type L=crate::R;}\n"
            "pub fn go(){use crate as api;let _=|x:&::api::m::L|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "f-root-marker-new-final-decoy": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "extern crate self as root;pub mod real{pub(crate) type "
            "L=crate::R;}mod shim{pub mod real{pub(crate) type L=crate::R;}} "
            "use crate::shim as local;\n"
            "pub fn go(){use crate::shim as root;type "
            "Alias=::root::real::L;let _=|x:&Alias|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "f-absolute-extern-terminal-min": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api;mod m{pub(crate) type Id=crate::R;}mod "
            "shim{pub mod m{pub(crate) type Id=crate::R;}}\n"
            "pub fn f(){use crate::shim as api;type X=::api::m::Id;let "
            "_=|x:&X|->i32{x.v};}"
        ),
        [("unused.field", 1, 13)],
    ),
    "f-nested-absolute-core-extern-self": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "extern crate self as root;pub(crate) type Pick=R; mod bad "
            "{pub(crate) type Pick=crate::L;}\n"
            "pub fn go(){use crate::bad as root;{let _=|x:&::root::Pick|x.v;}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "f-root-alias-absolute": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "extern crate self as root;pub(crate) type Pick=R; mod "
            "bad{pub(crate) type Pick=crate::L;}use bad as root2;\n"
            "pub fn read(x:&::root::Pick)->i32{x.v}"
        ),
        [("unused.field", 1, 12)],
    ),
    "f-absolute-core-range": (
        (
            "struct Range {start:usize}\n"
            "struct Another {start:usize}\n"
            "pub fn go(){let _=|x:&::core::ops::Range<usize>|x.start;}"
        ),
        [("unused.field", 2, 17)],
    ),
    "a-reexport-tail-hidden-by-disabled-import": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p {pub(crate) use crate::R as Who; #[cfg(any())] pub(crate) "
            "use crate::L as Who;}type Alias=crate::p::Who;pub fn "
            "read(x:&Alias)->i32{x.v}"
        ),
        [("unused.field", 2, 12)],
    ),
    "a-reexport-tail-live-last": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p {#[cfg(any())] pub(crate) use crate::L as Who;pub(crate) "
            "use crate::R as Who;}type Alias=crate::p::Who;pub fn "
            "read(x:&Alias)->i32{x.v}"
        ),
        [("unused.field", 1, 12)],
    ),
    "A-A-bracketed-concrete-qself-in-alias": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "trait Tr{type L;} struct W; impl Tr for W{type L=R;}\n"
            "type Alias=<W as Tr>::L;\n"
            "pub fn read(x:&Alias)->i32{x.v}"
        ),
        [],
    ),
    "A-A-bracketed-direct-annotation": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "trait Tr{type L;} struct W; impl Tr for W{type L=R;}\n"
            "pub fn read(x:&<W as Tr>::L)->i32{x.v}"
        ),
        [],
    ),
    "A-A-own-param-qualified-rhs-direct": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "trait Tr{type L;} struct W; impl Tr for W{type L=R;} mod "
            "A{pub(crate) type L=crate::L;}\n"
            "type Alias<A:Tr>=A::L;\n"
            "pub fn read(x:&Alias<W>)->i32{x.v}"
        ),
        [],
    ),
    "A-A-extern-self-alias-inside-module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api; pub mod m{pub(crate) type L=crate::R;}\n"
            "mod outer{pub(crate) type Alias=::api::m::L; pub fn "
            "read(x:&Alias)->i32{x.v}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "A-A-extern-self-two-hop": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api; pub mod m{pub(crate) type L=crate::R;}\n"
            "type Alias=::api::m::L; type Go=Alias;\n"
            "pub fn read(x:&Go)->i32{x.v}"
        ),
        [("unused.field", 1, 12)],
    ),
    "A-A-extern-self-plain-segment": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api; pub mod m{pub(crate) type L=crate::R;}\n"
            "type Alias=api::m::L;\n"
            "pub fn read(x:&Alias)->i32{x.v}"
        ),
        [("unused.field", 1, 12)],
    ),
    "A-A-middle-reexport-super-relative": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) use super::q as sub;} mod q{pub(crate) type "
            "L=crate::R;}\n"
            "type Alias=crate::p::sub::L;\n"
            "pub fn read(x:&Alias)->i32{x.v}"
        ),
        [],
    ),
    "A-A-bound-module-then-middle-reexport": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) use crate::q as sub;} mod q{pub(crate) type "
            "L=crate::R;}\n"
            "mod w{use super::p as a; pub(crate) type Alias=a::sub::L; pub fn "
            "read(x:&Alias)->i32{x.v}}"
        ),
        [],
    ),
    "A-A-bound-in-file-unresolvable": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) use crate::q::m as hop;} mod q{pub mod "
            "m{pub(crate) type L=crate::R;}}\n"
            "use crate::p::hop as a; type Alias=a::L;\n"
            "pub fn read(x:&Alias)->i32{x.v}"
        ),
        [],
    ),
    "A-A-relative-use-alias-homonym": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type L=crate::R;}\n"
            "use b as a; type Alias=a::L;\n"
            "pub fn read(x:&Alias)->i32{x.v}"
        ),
        [],
    ),
    "A-A-relative-use-direct": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type L=crate::R;}\n"
            "use b as a;\n"
            "pub fn read(x:&a::L)->i32{x.v}"
        ),
        [],
    ),
    "A-A-real-external-core-local-homonym": (
        (
            "struct Duration { n: i32 }\n"
            "type Pick = ::core::time::Duration;\n"
            "pub fn read(x:&Pick)->u64{x.as_secs()}\n"
            "pub fn mk()->Duration{Duration{n:1}}"
        ),
        [("unused.field", 1, 19)],
    ),
    "K-K-f07": (
        (
            "struct String { n: i32 }\n"
            "type Pick = ::std::string::String;\n"
            "pub fn read(x: &Pick) -> usize { x.len() }\n"
            "pub fn mk() -> String { String { n: 1 } }"
        ),
        [("unused.field", 1, 17)],
    ),
    "K-K-f08": (
        (
            "struct String { n: i32 }\n"
            "pub fn read(x: &::std::string::String) -> usize { x.len() }\n"
            "pub fn mk() -> String { String { n: 1 } }"
        ),
        [("unused.field", 1, 17)],
    ),
    "K-K-II-external-qualified-field": (
        (
            "struct Left { n: i32 }\n"
            "struct Right { n: i32 }\n"
            "mod m { pub(crate) type Left = crate::Right; }\n"
            "pub fn run(x:&crate::m::Left)->i32{x.n}"
        ),
        [("unused.field", 1, 15)],
    ),
    "K-K-bare-concrete": (
        ("struct L { v:i32 }\nstruct R { v:i32 }\ntype Pick=R;pub fn run(x:&Pick)->i32{x.v}"),
        [("unused.field", 1, 12)],
    ),
    "K-K-result-alias": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Pick=R;pub fn mk()->Pick{R{v:1}} pub fn r(p:Pick)->i32{p.v}"
        ),
        [("unused.field", 1, 12)],
    ),
    "K-K-self-type-impl": (
        ("struct S{v:i32} impl S{pub fn new()->Self{S{v:1}} pub fn r(&self)->i32{self.v}}"),
        [],
    ),
    "i1-01 generic alias rhs is param assoc path, direct use": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "trait Tr{type Id;}struct W;impl Tr for W{type Id=R;}type "
            "Alias<A:Tr>=A::Id;\n"
            "pub fn read(x:&Alias<W>)->i32{x.v}\n"
        ),
        [],
    ),
    "i1-02 bracketed concrete qself alias, closure param": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "trait Tr{type L;}struct W;impl Tr for W{type L=R;}type Alias=<W "
            "as Tr>::L;\n"
            "pub fn go(){let _=|x:&Alias|x.v;}\n"
        ),
        [],
    ),
    "i1-03 self-extern absolute path, middle re-export": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api;mod p{pub(crate) use crate::q::m as "
            "hop;}mod q{pub mod m{pub(crate) type L=crate::R;}}\n"
            "type Alias=::api::p::hop::L;\n"
            "pub fn go(x:&Alias)->i32{x.v}\n"
        ),
        [],
    ),
    "i1-04 crate-root alias, middle re-export": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) use crate::q::m as hop;}mod q{pub mod "
            "m{pub(crate) type L=crate::R;}}\n"
            "pub fn go(){use crate as a;type Alias=a::p::hop::L;let "
            "_=|x:&Alias|->i32{x.v};}\n"
        ),
        [],
    ),
    "i1-05 bound module, terminal is a type re-export": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) use crate::q::L as Pick;}mod q{pub(crate) type "
            "L=crate::R;}\n"
            "pub fn go(){use crate::p as a;type Alias=a::Pick;let "
            "_=|x:&Alias|->i32{x.v};}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "i1-06 two hops, second hop stops at a re-exported module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) use crate::q::Pick as Pick;}mod q{pub(crate) "
            "type Pick=crate::R;}\n"
            "type A=B;type B=crate::p::Pick;\n"
            "pub fn read(x:&A)->i32{x.v}\n"
        ),
        [("unused.field", 1, 12)],
    ),
}

_STOPPED_PARAMETER_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "b-annotation-and-parameter-both-homonyms": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) type Id<R=crate::R>=R;}\n"
            "pub fn read(x:&crate::p::Id)->i32{x.v}"
        ),
        [],
    ),
    "b-bare-annotation-shadow-default": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{type Id<R=crate::R>=R;pub fn read(x:&Id)->i32{x.v}}"
        ),
        [],
    ),
    "b-imported-annotation-shadow": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) type Id<R=crate::R>=R;}pub fn go(){use "
            "crate::p::Id;let _=|x:&Id|->i32{x.v};}"
        ),
        [],
    ),
    "b-annotation-homonym-default": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) type Id<T=crate::R>=T;}\n"
            "pub fn read(x:&crate::p::Id)->i32{x.v}"
        ),
        [],
    ),
    "b-double-ref-to-parameter": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<'a,L=R>=&'a &'a L; type Alias=Id<'static>;pub fn "
            "read(x:&Alias)->i32{x.v}"
        ),
        [],
    ),
    "b-bare-reference-parameter": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<'x,L=R>=&'x L; type Alias=Id<'static>;pub fn "
            "read(x:&Alias)->i32{x.v}"
        ),
        [],
    ),
    "b-const-and-own-param": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<const N:usize,L=R>=L; type Alias=Id<3>;pub fn "
            "read(x:&Alias)->i32{x.v}"
        ),
        [],
    ),
    "b-qualified-no-default": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod m{pub(crate) type Id<L>=L;}type Alias=crate::m::Id<R>;pub fn "
            "read(x:&Alias)->i32{x.v}"
        ),
        [],
    ),
    "b-alias-in-method-block": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "pub fn go(){type Id<L=R>=L; type Alias=Id;{let _=|x:&Alias|x.v;}}"
        ),
        [],
    ),
    "b-wrapped-qualified-vec": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<L=R>=std::vec::Vec<L>;type Alias=Id;pub fn "
            "go(x:&Alias)->i32{x[0].v}"
        ),
        [],
    ),
    "b-param-is-not-qualified-final": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod m{pub(crate) type L<T>=T;} type Id<L=R>=crate::m::L<L>; type "
            "Alias=Id;pub fn read(x:&Alias)->i32{x.v}"
        ),
        [("unused.field", 2, 12)],
    ),
    "b-no-parameter-const-control": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<const L:usize>=crate::L; type Alias=Id<3>;pub fn "
            "read(x:&Alias)->i32{x.v}"
        ),
        [("unused.field", 2, 12)],
    ),
    "b-raw-identifier-param": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<r#L=R>=L;type Alias=Id;pub fn read(x:&Alias)->i32{x.v}"
        ),
        [("unused.field", 2, 12)],
    ),
    "b-raw-identifier-rhs": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<L=R>=r#L;type Alias=Id;pub fn read(x:&Alias)->i32{x.v}"
        ),
        [],
    ),
    "b-raw-keyword-equivalent": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "type Id<r#L=R>=L;type Alias=Id;\n"
            "pub fn read(x:&Alias)->i32{x.v}"
        ),
        [("unused.field", 2, 12)],
    ),
    "b-lifetime-and-const": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "type Id<'a,const N:usize,L=R>=&'a L;type Alias=Id<'static,5>;pub "
            "fn read(x:&Alias)->i32{x.v}"
        ),
        [],
    ),
    "B-B-closure-param-bracketed-stop": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "trait Tr{type Id;} struct W; impl Tr for W{type Id=crate::R;}\n"
            "mod p{pub(crate) type Id=<crate::W as crate::Tr>::Id; pub fn "
            "go(){let _=|x:&Id|->i32{x.v};}}"
        ),
        [],
    ),
    "B-B-param-middle-reexport-homonym": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) use crate::q::inner as sub;} mod q{pub(crate) "
            "mod inner{pub(crate) type Id=crate::R;}}\n"
            "mod m{pub(crate) type Id=crate::p::sub::Id; pub fn "
            "read(x:&Id)->i32{x.v}}"
        ),
        [],
    ),
    "B-B-two-hop-stop-at-second": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) type Id=Mid; pub(crate) type Mid<T=crate::R>=T; "
            "pub fn read(x:&Id)->i32{x.v}}"
        ),
        [],
    ),
    "B-B-impl-method-param-homonym": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) type Id<T=crate::R>=T; pub struct S; impl S{pub "
            "fn read(&self, x:&Id)->i32{x.v}}}"
        ),
        [],
    ),
    "B-B-trait-default-method-param-homonym": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) type Id<T=crate::R>=T; pub trait Q{fn "
            "read(&self, x:&Id)->i32{x.v}}}"
        ),
        [],
    ),
    "B-B-resolved-alias-param-control": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) type Id=crate::R; pub fn read(x:&Id)->i32{x.v}}"
        ),
        [("unused.field", 1, 13)],
    ),
    "i2-07 trait method param, own-module alias with default": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{type Id<R=crate::R>=R;pub trait T{fn "
            "read(&self,x:&Id)->i32{x.v}}pub struct S;impl T for S{}}\n"
        ),
        [],
    ),
    "i2-08 sibling module imports the alias, param homonym": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) type Id<R=crate::R>=R;}mod q{use "
            "crate::p::Id;pub fn read(x:&Id)->i32{x.v}}\n"
        ),
        [],
    ),
    "i2-09 impl method param, own-module alias with default": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{type Id<R=crate::R>=R;pub struct S;impl S{pub fn "
            "read(&self,x:&Id)->i32{x.v}}}\n"
        ),
        [],
    ),
    "i2-10 stopped param is reassigned inside the body": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{type Id<R=crate::R>=R;pub fn read(mut "
            "x:&Id)->i32{x=&crate::R{v:1};x.v}}\n"
        ),
        [("unused.field", 1, 13)],
    ),
    "i2-11 two stopped params, both homonyms, both fields read": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{type Id<R=crate::R>=R;type Jj<X=crate::R>=X;pub fn "
            "read(x:&Id,y:&Jj)->i32{x.v+y.v}}\n"
        ),
        [],
    ),
    "i2-12 self-rooted qualified annotation to a defaulted alias": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{type Id<R=crate::R>=R;pub fn read(x:&self::Id)->i32{x.v}}\n"
        ),
        [],
    ),
}

_VALUE_ONLY_IMPORT_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "d-value-only-fn": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;} mod b {pub(crate) type "
            "Pick=crate::R;}\n"
            "pub fn val(){}\n"
            "pub fn go(){use crate::val as a;let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 2, 12)],
    ),
    "d-value-only-const": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;} mod b {pub(crate) type "
            "Pick=crate::R;}\n"
            "pub const val:i32=1;\n"
            "pub fn go(){use crate::val as a;let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 2, 12)],
    ),
    "d-value-only-static": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;} mod b {pub(crate) type "
            "Pick=crate::R;}\n"
            "pub static val:i32=1;\n"
            "pub fn go(){use crate::val as a;let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 2, 12)],
    ),
    "d-value-only-flips-used-field": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type L=crate::R;}pub const val:i32=1;\n"
            "pub fn go(){use crate::val as a;type Alias=a::L;let "
            "_=|x:&Alias|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "d-value-only-direct-field": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type L=crate::R;}pub const val:i32=1;\n"
            "pub fn go(){use crate::val as a;let _=|x:&a::L|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "d-two-imports-value-first": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;} mod b {pub(crate) type "
            "Pick=crate::R;}\n"
            "pub const val:i32=1;\n"
            "pub fn go(){use crate::val as a; use crate::b as a;let "
            "_=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "d-two-imports-type-first": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;} mod b {pub(crate) type "
            "Pick=crate::R;}\n"
            "pub const val:i32=1;\n"
            "pub fn go(){use crate::b as a; use crate::val as a;let "
            "_=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "d-macro-only-import": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;} mod b {pub(crate) type "
            "Pick=crate::R;}\n"
            "#[macro_export] macro_rules! val{()=>{}}\n"
            "pub fn go(){use crate::val as a;let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 2, 12)],
    ),
    "d-one-use-both-namespaces": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;} mod b {pub(crate) type "
            "Pick=crate::R;}\n"
            "pub const val:i32=1;\n"
            "pub fn go(){use crate::{val as a,b as a};let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "d-root-two-level": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;} mod b {pub(crate) type "
            "Pick=crate::R;}\n"
            "pub fn go(){use crate as root; {let _=|x:&root::b::Pick|x.v;}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "d-self-prefix-block": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;} mod b {pub(crate) type "
            "Pick=crate::R;}\n"
            "pub fn go(){use self::{b as a}; {let _=|x:&a::Pick|x.v;}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "d-super-prefix-module": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;} mod b {pub(crate) type "
            "Pick=crate::R;}\n"
            "mod here{use super::{b as a}; pub fn read(x:&a::Pick)->i32{x.v}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "d-self-prefix-module": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod here{mod b {pub(crate) type Pick=crate::R;} use self::b as a; "
            "pub fn read(x:&a::Pick)->i32{x.v}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "d-super-prefix-block": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;} mod b {pub(crate) type "
            "Pick=crate::R;}\n"
            "mod here {pub fn go(){use super::{b as a}; {let "
            "_=|x:&a::Pick|x.v;}}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "d-relative-inside-two-blocks": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;} mod b {pub(crate) type "
            "Pick=crate::R;}\n"
            "pub fn go(){use crate::a as a; {use b as a; {let "
            "_=|x:&a::Pick|x.v;}}}"
        ),
        [],
    ),
    "d-module-boundary-external": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;} mod b {pub(crate) type "
            "Pick=crate::R;}\n"
            "mod here{use std::process as a; pub fn "
            "read(x:&a::Output)->usize{x.stdout.len()}}"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12)],
    ),
    "d-block-alias-unresolved-intermediate": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type L=crate::L;}mod b{pub(crate) type "
            "L=crate::R;}\n"
            "pub fn go(){use b as a;type Start=a::L;let _=|x:&Start|x.v;}"
        ),
        [],
    ),
    "C-C-value-fn-in-use-list": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;}\n"
            "pub fn val(){}\n"
            "pub fn go(){use crate::{val as a};let _=|x:&a::Pick|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "C-C-inner-value-over-outer-type-import": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::L;} mod b{pub(crate) type "
            "Pick=crate::R;}\n"
            "pub fn val(){}\n"
            "pub fn go(){use crate::b as a;{use crate::val as a;let "
            "_=|x:&a::Pick|->i32{x.v};}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "C-C-value-fn-in-submodule": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;}\n"
            "mod vals{pub fn f(){}}\n"
            "pub fn go(){use crate::vals::f as a;let _=|x:&a::Pick|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "C-C-module-level-value-then-type-import": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::L;} mod b{pub(crate) type "
            "Pick=crate::R;}\n"
            "pub const VAL:i32=1;\n"
            "mod w{use crate::VAL as a; use crate::b as a; pub fn "
            "read(x:&a::Pick)->i32{x.v}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "C-C-static-self-prefix-in-module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod w{mod a{pub(crate) type Pick=crate::R;} pub(crate) static "
            "VAL:i32=1; pub fn go(){use self::VAL as a;let "
            "_=|x:&a::Pick|->i32{x.v};}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "C-C-crate-self-and-value-in-one-list": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "type Pick=R; mod a{pub(crate) type Pick=crate::L;}\n"
            "pub fn val(){}\n"
            "pub fn go(){use crate::{self as a, val as a};let "
            "_=|x:&a::Pick|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "C-C-type-import-then-value-import-block": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::L;} mod b{pub(crate) type "
            "Pick=crate::R;}\n"
            "pub static VAL:i32=1;\n"
            "pub fn go(){use crate::b as a; use crate::VAL as a;let "
            "_=|x:&a::Pick|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "C-C-fn-and-module-same-name-control": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::L;}\n"
            "mod vals{pub fn x(){} pub mod x{pub(crate) type Pick=crate::R;}}\n"
            "pub fn go(){use crate::vals::x as a;let _=|x:&a::Pick|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "C-C-self-and-fn-in-one-list": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::L;}\n"
            "mod b{pub(crate) type Pick=crate::R; pub fn f(){}}\n"
            "pub fn go(){use crate::b::{self as a, f as a};let "
            "_=|x:&a::Pick|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "C-C-value-via-reexport-unknown": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;}\n"
            "mod p{pub(crate) use crate::q::val as hop;} mod q{pub fn val(){}}\n"
            "pub fn go(){use crate::p::hop as a;let _=|x:&a::Pick|->i32{x.v};}"
        ),
        [],
    ),
    "C-C-macro-exported-from-submodule": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;}\n"
            "mod mm{#[macro_export] macro_rules! val{()=>{}}}\n"
            "pub fn go(){use crate::val as a;let _=|x:&a::Pick|->i32{x.v};}"
        ),
        [],
    ),
    "C-C-value-beside-glob-unknown": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;}\n"
            "mod p{pub(crate) use crate::q::*; pub fn val(){}} mod q{}\n"
            "pub fn go(){use crate::p::val as a;let _=|x:&a::Pick|->i32{x.v};}"
        ),
        [],
    ),
    "i3-13 one use list binds value and type namespaces": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub const val:i32=1;\n"
            "pub fn go(){use crate::{val as a, b as a};let _=|x:&a::Pick|x.v;}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "i3-14 block value import, enclosing module declares mod a": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "pub const val:i32=1;\n"
            "mod o{mod a{pub(crate) type Pick=crate::L;}pub fn f(){use "
            "crate::val as a;let _=|x:&a::Pick|x.v;}}\n"
        ),
        [("unused.field", 2, 12)],
    ),
    "i3-15 super value import in a block, same module declares mod a": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod o{pub(crate) fn val(){} mod inner{mod a{pub(crate) type "
            "Pick=crate::L;}pub fn go(){use super::val as a;let "
            "_=|x:&a::Pick|x.v;}}}\n"
        ),
        [("unused.field", 2, 12)],
    ),
    "i3-16 fn import is value-only, outer root mod a": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub fn f(){}\n"
            "pub fn go(){use crate::f as a;let _=|x:&a::Pick|x.v;}\n"
        ),
        [("unused.field", 2, 12)],
    ),
    "i3-17 block value import beside a block mod of the same name": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod b {pub(crate) type Pick=crate::R;}\n"
            "pub const val:i32=1;\n"
            "pub fn go(){use crate::val as a;mod a{pub(crate) type "
            "Pick=crate::R;}let _=|x:&a::Pick|x.v;}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "i3-18 value import with no outer type binding": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;}\n"
            "pub const val:i32=1;\n"
            "pub fn go(){use crate::val as a;let _=|x:&a::Pick|x.v;}\n"
        ),
        [("unused.field", 2, 12)],
    ),
}

_INNER_BLOCK_BINDING_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "e-block-item-shadows-generic": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod m {pub(crate) type Pick=crate::L;} use crate::m as A; trait "
            "Tr {type Pick;}\n"
            "pub fn go<A>(){ mod A {pub(crate) type Pick=crate::R;} let "
            "_=|x:&A::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "e-block-use-shadows-generic": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod m {pub(crate) type Pick=crate::L;} use crate::m as A; trait "
            "Tr {type Pick;}\n"
            "mod b {pub(crate) type Pick=crate::R;} pub fn go<A>(){{use "
            "crate::b as A;let _=|x:&A::Pick|x.v;}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "e-impl-method-block-shadow": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod m {pub(crate) type Pick=crate::L;} use crate::m as A; trait "
            "Tr {type Pick;}\n"
            "struct S<A>(A); impl<A> S<A>{pub fn go(){mod A{pub(crate) type "
            "Pick=crate::R;}let _=|x:&A::Pick|x.v;}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "e-trait-method-shadow": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod m {pub(crate) type Pick=crate::L;} use crate::m as A; trait "
            "Tr {type Pick;}\n"
            "pub trait T<A>{fn go(){use crate as A;let _=|x:&A::Pick|x.v;}} "
            "type Pick=R;"
        ),
        [("unused.field", 1, 12)],
    ),
    "e-type-in-const-block": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod m {pub(crate) type Pick=crate::L;} use crate::m as A; trait "
            "Tr {type Pick;}\n"
            "pub fn go<A>(){const P: fn(&crate::L)->i32={mod A{pub(crate) type "
            "Pick=crate::L;}|x:&A::Pick|x.v};let _=P;}"
        ),
        [("unused.field", 2, 12)],
    ),
    "e-block-item-shadows-param-false-positive": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "pub fn f<A>() { mod A {pub(crate) type L=crate::R;} let "
            "_=|x:&A::L|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "e-block-use-shadows-param-false-positive": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type L=crate::R;}pub fn f<A>() {use crate::b as "
            "A; let _=|x:&A::L|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "e-const-parameter-in-method": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod m {pub(crate) type Pick=crate::L;} use crate::m as A; trait "
            "Tr {type Pick;}\n"
            "pub trait T{fn go<const A:usize>(){let _=|x:&A::Pick|x.v;}}"
        ),
        [("unused.field", 2, 12)],
    ),
    "e-lifetime-and-module": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod m {pub(crate) type Pick=crate::L;} use crate::m as A; trait "
            "Tr {type Pick;}\n"
            "pub fn go<'A>(x:&'A A::Pick)->i32{x.v}"
        ),
        [("unused.field", 2, 12)],
    ),
    "e-trait-required-signature": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod A{pub(crate) type Pick=crate::L;}trait Tr{type Pick;}struct "
            "W;impl Tr for W{type Pick=R;}pub trait Api{fn out<A:Tr<Pick=R>>() "
            "-> A::Pick;}pub fn read<P:Api>()->i32{P::out::<W>().v}"
        ),
        [],
    ),
    "e-impl-associated-type": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod A{pub(crate) type Pick=crate::L;}trait Tr{type Pick;}struct "
            "W;impl Tr for W{type Pick=R;}trait Api{type Out;}struct "
            "S<A>(A);impl<A:Tr> Api for S<A>{type Out=A::Pick;}type "
            "Alias=<S<W> as Api>::Out;pub fn read(x:&Alias)->i32{x.v}"
        ),
        [],
    ),
    "e-trait-default-own-where": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod m {pub(crate) type Pick=crate::L;} use crate::m as A; trait "
            "Tr {type Pick;}\n"
            "pub trait U {fn go<A>() where A:Tr<Pick=R>{let "
            "_=|x:&A::Pick|x.v;}}"
        ),
        [],
    ),
    "e-closure-where-bound": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod m {pub(crate) type Pick=crate::L;} use crate::m as A; trait "
            "Tr {type Pick;}\n"
            "pub fn go<A>() where A:Tr<Pick=R>{let _=||{let "
            "_=|x:&A::Pick|x.v;};}"
        ),
        [],
    ),
    "e-nested-function-own-where": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod m {pub(crate) type Pick=crate::L;} use crate::m as A; trait "
            "Tr {type Pick;}\n"
            "pub fn go(){fn nested<A>() where A:Tr<Pick=R>{let "
            "_=|x:&A::Pick|x.v;} let _=nested::<Witness>;}struct Witness;impl "
            "Tr for Witness{type Pick=R;}"
        ),
        [],
    ),
    "e-raw-generic-identifier": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod A{pub(crate) type Pick=crate::L;}trait Tr{type Pick;}\n"
            "pub fn go<r#A:Tr<Pick=R>>(x:&A::Pick)->i32{x.v}"
        ),
        [("unused.field", 2, 12)],
    ),
    "D-D-trait-default-method-block-mod": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod m{pub(crate) type Pick=crate::L;} use crate::m as A;\n"
            "pub trait T2<A>{fn go(&self){mod A{pub(crate) type "
            "Pick=crate::R;} let _=|x:&A::Pick|->i32{x.v};}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "D-D-nested-blocks-use": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod m{pub(crate) type Pick=crate::L;} use crate::m as A;\n"
            "mod b{pub(crate) type Pick=crate::R;}\n"
            "pub fn go<A>(){{{use crate::b as A;let "
            "_=|x:&A::Pick|->i32{x.v};}}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "D-D-impl-method-block-use": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::R;}\n"
            "pub struct S<A>(pub A); impl<A> S<A>{pub fn go(&self){use "
            "crate::b as A;let _=|x:&A::Pick|->i32{x.v};}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "D-D-associated-const-block-mod": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "pub struct S<A>(pub A); impl<A> S<A>{pub const P: "
            "fn(&crate::R)->i32 = {mod A{pub(crate) type Pick=crate::R;} "
            "|x:&A::Pick|x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "D-D-loop-block-use": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::R;}\n"
            "pub fn go<A>(){loop{use crate::b as A;let "
            "_=|x:&A::Pick|->i32{x.v};break;}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "D-D-match-arm-block-use": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::R;}\n"
            "pub fn go<A>(k:i32){match k{_=>{use crate::b as A;let "
            "_=|x:&A::Pick|->i32{x.v};}}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "D-D-signature-param-not-shadowed-by-body-mod": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "pub trait Tr{type Pick;}\n"
            "pub fn go<A:Tr<Pick=crate::R>>(x:&A::Pick)->i32{mod A{pub(crate) "
            "type Pick=crate::L;} x.v}"
        ),
        [],
    ),
    "D-D-sibling-block-use-not-visible": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "pub trait Tr{type Pick;}\n"
            "mod m{pub(crate) type Pick=crate::L;}\n"
            "pub fn go<A:Tr<Pick=crate::R>>(){{use crate::m as A;} let "
            "_=|x:&A::Pick|->i32{x.v};}"
        ),
        [],
    ),
    "D-D-block-mod-without-parameter-control": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod m{pub(crate) type Pick=crate::L;} use crate::m as A;\n"
            "pub fn go(){mod A{pub(crate) type Pick=crate::R;} let "
            "_=|x:&A::Pick|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "D-D-trait-signature-item-gap-stable": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "pub trait Tr{type Pick;}\n"
            "mod m{pub(crate) type Pick=crate::L;} use crate::m as A;\n"
            "pub trait T4{fn go<A:Tr>(x:&A::Pick)->i32;}\n"
            "pub fn read(x:&crate::R)->i32{x.v}"
        ),
        [("unused.field", 1, 12)],
    ),
    "i4-19 nested double block use-as shadows param": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type L=crate::R;}\n"
            "pub fn f<A>(){{use crate::b as A;let _=|x:&A::L|->i32{x.v};}}\n"
        ),
        [("unused.field", 1, 13)],
    ),
    "i4-20 trait default method, block mod shadows trait param": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type L=crate::R;}\n"
            "pub trait T{fn d<A>(){mod A{pub(crate) type L=crate::R;}let "
            "_=|x:&A::L|->i32{x.v};}}\n"
        ),
        [("unused.field", 1, 13)],
    ),
    "i4-21 if-block use-as shadows param": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type L=crate::R;}\n"
            "pub fn f<A>(){if true{use crate::b as A;let "
            "_=|x:&A::L|->i32{x.v};}}\n"
        ),
        [("unused.field", 1, 13)],
    ),
    "i4-22 closure-body block mod shadows param": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type L=crate::R;}\n"
            "pub fn f<A>(){let _=||{mod A{pub(crate) type L=crate::R;}let "
            "_=|x:&A::L|->i32{x.v};};}\n"
        ),
        [("unused.field", 1, 13)],
    ),
    "i4-23 control: signature param, body mod does not reach it": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type L=crate::R;}\n"
            "pub trait Tr{type L;}\n"
            "pub fn f<A:Tr<L=crate::R>>(x:&A::L)->i32{x.v} mod A{pub(crate) "
            "type L=crate::R;}\n"
        ),
        [],
    ),
    "i4-24 nested fn inside impl method, block mod resolves": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type L=crate::R;}\n"
            "pub struct S<A>(A);impl<A> S<A>{pub fn go(){fn inner(){mod "
            "A{pub(crate) type L=crate::R;}let _=|x:&A::L|->i32{x.v};}}}\n"
        ),
        [("unused.field", 1, 13), ("unused.function", 4, 48)],
    ),
}

_DISABLED_PATH_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "c-off-target-module-before-live": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "#[cfg(any())] mod b{pub(crate) type Pick=crate::L;} mod "
            "b{pub(crate) type Pick=crate::R;}\n"
            "pub fn go(){use crate::b as a;let _=|x:&a::Pick|x.v;}"
        ),
        [("unused.field", 1, 12)],
    ),
    "c-off-descendant-before-live": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {#[cfg(any())] pub mod b{pub(crate) type Pick=crate::L;} "
            "pub mod b{pub(crate) type Pick=crate::R;}}\n"
            "pub fn read(x:&a::b::Pick)->i32{x.v}"
        ),
        [("unused.field", 1, 12)],
    ),
    "c-off-terminal-alias-before-live": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {#[cfg(any())] pub(crate) type Pick=crate::L; pub(crate) "
            "type Pick=crate::R;}\n"
            "pub fn read(x:&a::Pick)->i32{x.v}"
        ),
        [("unused.field", 1, 12)],
    ),
    "c-root-alias-off-descendant": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "#[cfg(any())] mod m{pub(crate) type Pick=crate::L;} mod "
            "m{pub(crate) type Pick=crate::R;}\n"
            "pub fn go(){use crate as all;let _=|x:&all::m::Pick|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "c-root-alias-off-terminal": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "#[cfg(any())] type Pick=L; type Pick=R;\n"
            "pub fn go(){use crate as all;let _=|x:&all::Pick|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "c-root-alias-live-descendant-first": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod m{pub(crate) type Pick=crate::R;} #[cfg(any())] mod "
            "m{pub(crate) type Pick=crate::L;}\n"
            "pub fn go(){use crate as all;let _=|x:&all::m::Pick|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "c-root-alias-imports-off-in-block": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;}\n"
            "pub fn go(){#[cfg(any())]use crate as a;let "
            "_=|x:&a::Pick|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "c-outer-block-use-inner-disabled": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;} mod b {pub(crate) type "
            "Pick=crate::R;}\n"
            "pub fn go(){use crate::b as a; { #[cfg(any())] use crate as a; "
            "let _=|x:&a::Pick|x.v;}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "c-late-disabled-decl": (
        (
            "struct L { v:i32 }\n"
            "struct R { v:i32 }\n"
            "mod a {pub(crate) type Pick=crate::L;} mod b {pub(crate) type "
            "Pick=crate::R;}\n"
            "pub fn go(){let _=|x:&a::Pick|x.v; #[cfg(any())] use crate::{b as "
            "a};}"
        ),
        [("unused.field", 2, 12)],
    ),
    "E-E-disabled-middle-module-crate-path": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "#[cfg(any())] mod m{pub mod n{pub(crate) type Pick=crate::L;}} "
            "mod m{pub mod n{pub(crate) type Pick=crate::R;}}\n"
            "type Alias=crate::m::n::Pick;\n"
            "pub fn read(x:&Alias)->i32{x.v}"
        ),
        [("unused.field", 1, 12)],
    ),
    "E-E-disabled-terminal-self-path": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod w{#[cfg(any())] pub(crate) type Pick=crate::L; pub(crate) "
            "type Pick=crate::R; pub fn read(x:&self::Pick)->i32{x.v}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "E-E-inner-attribute-disabled-module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod m{#![cfg(any())] pub(crate) type Pick=crate::L;} mod "
            "m{pub(crate) type Pick=crate::R;}\n"
            "pub fn read(x:&crate::m::Pick)->i32{x.v}"
        ),
        [("unused.field", 1, 12)],
    ),
    "E-E-super-use-disabled-target": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "#[cfg(any())] mod m{pub(crate) type Pick=crate::L;} mod "
            "m{pub(crate) type Pick=crate::R;}\n"
            "mod w{pub fn go(){use super::m as a;let "
            "_=|x:&a::Pick|->i32{x.v};}}"
        ),
        [("unused.field", 1, 12)],
    ),
    "E-E-use-alias-disabled-descendant": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod w{#[cfg(any())] pub mod n{pub(crate) type Pick=crate::L;} pub "
            "mod n{pub(crate) type Pick=crate::R;}}\n"
            "pub fn go(){use crate::w as all;let "
            "_=|x:&all::n::Pick|->i32{x.v};}"
        ),
        [("unused.field", 1, 12)],
    ),
    "E-E-value-path-through-disabled-module": (
        (
            "#[cfg(any())] mod m{pub fn f(){}} mod m{pub fn f()->i32{1}}\n"
            "pub fn go(){crate::m::f();}"
        ),
        [("unused.return", 2, 13)],
    ),
    "E-E-value-target-disabled-twin": (
        (
            "#[cfg(any())] mod m{pub(crate) fn f(){}} mod m{pub(crate) fn "
            "f(){}}\n"
            "pub fn go(){crate::m::f();}"
        ),
        [],
    ),
    "E-E-live-first-then-disabled-control": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod m{pub(crate) type Pick=crate::R;} #[cfg(any())] mod "
            "m{pub(crate) type Pick=crate::L;}\n"
            "pub fn read(x:&crate::m::Pick)->i32{x.v}"
        ),
        [("unused.field", 1, 12)],
    ),
    "E-E-disabled-import-in-alias-table-known-gap": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{#[cfg(any())] pub(crate) use crate::L as Who; pub(crate) "
            "type Who=crate::R; pub fn read(x:&Who)->i32{x.v}}"
        ),
        [("unused.field", 2, 12)],
    ),
    "E-E-disabled-bare-alias-later": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod w{pub(crate) type Pick=crate::R; #[cfg(any())] pub(crate) "
            "type Pick=crate::L; pub fn read(x:&Pick)->i32{x.v}}"
        ),
        [("unused.field", 2, 12)],
    ),
}

_RESULT_POSITION_CASES: dict[str, tuple[str, Policy, list[Diagnostic]]] = {
    "B-result-position-homonym": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) type Id<T=crate::R>=T; pub fn mk(v:i32)->Id{crate::R{v}} pub"
            " fn go()->i32{mk(1).v}}"
        ),
        Policy(),
        [],
    ),
    "B-result-position-let-binding": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) type Id<T=crate::R>=T; pub fn mk(v:i32)->Id{crate::R{v}} pub"
            " fn go()->i32{let y=mk(1); y.v}}"
        ),
        Policy(),
        [],
    ),
    "B-let-annotation-homonym": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) type Id<T=crate::R>=T; pub fn go(r:crate::R)->i32{let y:&Id=&r;"
            " y.v}}"
        ),
        Policy(),
        [("unused.field", 2, 12)],
    ),
    "B-discarded-result-of-stopped-alias": (
        (
            "struct Id { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod p{pub(crate) type Id<T=crate::R>=T; pub fn mk()->Id{todo!()} pub fn go(){mk();}}"
        ),
        Policy(),
        [("unused.field", 1, 13), ("unused.field", 2, 12), ("unused.return", 3, 78)],
    ),
    "B-boundary-converter-returns-stopped-alias": (
        (
            "struct R { v:i32 }\n"
            "use ext::fetch;\n"
            "type Out<T=R>=T;\n"
            "pub fn conv(raw: ext::Value)->Out{R{v:raw.n}}\n"
            "pub fn go()->i32{let raw=fetch(); conv(raw).v}"
        ),
        Policy(third_party_modules=("ext",)),
        [],
    ),
}


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_STOPPED_PATH_CASES.values()),
    ids=list(_STOPPED_PATH_CASES),
)
def test_a_stopped_qualified_path_gives_no_type_evidence(
    source: str, expected: list[Diagnostic]
) -> None:
    """A qualified path the file owns is answered only by the item list it names.

    `crate`, `self` and `super` keep their meaning, a leading `::X` starts at the file
    root when the root declares `extern crate self as X`, and every other first segment is
    looked up in the scopes the path can see. A middle re-export, a terminal the item list
    never declares, a first segment that is a type parameter or a `<A as Tr>::L` path
    yields no evidence instead of falling back to the last segment, while a path that
    leaves the file keeps that fallback (the `(2,16)`, `(1,17)` and `(2,12)` controls).
    The rows that assert `[]` are the approved stop: the corpus also accepts the
    Rust-correct `unused.field (1,12)`, or `(1,13)` where the first struct is the decoy,
    because reaching it needs a re-export or a relative `use` the file never resolves.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_STOPPED_PARAMETER_CASES.values()),
    ids=list(_STOPPED_PARAMETER_CASES),
)
def test_a_stopped_parameter_annotation_gives_no_type_evidence(
    source: str, expected: list[Diagnostic]
) -> None:
    """A parameter whose annotation chain stops has no type for its member reads.

    The written annotation names a declaration the file never confirms, so the reads stay
    unresolved and no in-file type of the same name answers for them; this holds for a
    method parameter, a closure parameter and a parameter that is reassigned in the body.
    The result position is different: it keeps the declared value but offers no type
    evidence for a stopped chain either (see `_RESULT_EVIDENCE_CASES`). The rows that
    assert `[]` also accept the Rust-correct `unused.field (1,13)`.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_VALUE_ONLY_IMPORT_CASES.values()),
    ids=list(_VALUE_ONLY_IMPORT_CASES),
)
def test_a_value_only_import_binds_no_type_first_segment(
    source: str, expected: list[Diagnostic]
) -> None:
    """A `use` that binds only values leaves the type namespace to the outer scope.

    A function, constant, static or macro import binds no type name, so a type path of
    that name keeps searching outward for a module; a `use` that also binds the type
    namespace (`{self as a, f as a}`, a module, a type item) decides the name, and the
    declaration order of a value import and a type import does not matter. The rows that
    assert `[]` are the approved stop for a target that is external, re-exported, globbed
    or exported from a submodule; the corpus also accepts `unused.field (1,12)` there.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_INNER_BLOCK_BINDING_CASES.values()),
    ids=list(_INNER_BLOCK_BINDING_CASES),
)
def test_an_inner_block_binding_answers_before_an_enclosing_type_parameter(
    source: str, expected: list[Diagnostic]
) -> None:
    """A first segment is looked up innermost first across blocks and type parameters.

    A block item list is the anonymous module of that block and sits inside the parameters
    of the item that owns it, so a block `mod` or `use ... as` answers before a same-named
    type parameter; a sibling block and the body of a function whose signature is read do
    not participate, and a signature without a body still sees no parameter.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_DISABLED_PATH_CASES.values()),
    ids=list(_DISABLED_PATH_CASES),
)
def test_a_disabled_item_neither_continues_nor_answers_a_path(
    source: str, expected: list[Diagnostic]
) -> None:
    """A `cfg(any())` item is removed wherever it is written.

    A disabled module neither continues a path through its middle nor answers for its
    terminal, a disabled inner `#![cfg(any())]` module behaves the same, and a disabled
    value item no longer hides the live one of the same name, so the value path reports
    the discarded result of the live item. A disabled `use` still enters the alias table
    and a disabled bare `type` written after the live one still overrides it: both are
    pre-existing gaps of the shared tables that this rule does not reach.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "policy", "expected"),
    list(_RESULT_POSITION_CASES.values()),
    ids=list(_RESULT_POSITION_CASES),
)
def test_a_stopped_result_annotation_keeps_its_written_type(
    source: str, policy: Policy, expected: list[Diagnostic]
) -> None:
    """A stopped result keeps its written declaration as the result contract reads it.

    The name keeps the name-based identification of the changed-audit gate, while these
    assertions record the behavior of the current rule: the declaration still proves the
    function returns a value, so the discarded-result warning and the typed converter
    reading stay as they are, while the written name is no evidence for the type, so a
    member read of the result stays unresolved instead of binding to a same-named in-file
    type. The `let` annotation position keeps the pre-existing false positive, because it
    never passes through the result hook.
    """
    findings = _findings(source, policy)
    assert sorted((finding.rule, finding.line, finding.column) for finding in findings) == expected


_RESULT_EVIDENCE_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "B-result-qself-tail-correct": (
        (
            "struct L { v:bool }\nstruct R { v:i32 }\ntrait Tr{type R;} struct X; impl Tr for X"
            "{type R=crate::R;} mod m{pub(crate) type L=<crate::X as crate::Tr>::R;pub fn make("
            ")->L{crate::R{v:2}} pub fn run()->i32{make().v}}"
        ),
        [],
    ),
    "B08-result-tail-was-correct": (
        (
            "struct L { v:bool }\nstruct R { v:i32 }\nmod q{pub(crate) use crate::R;} mod p{pub"
            "(crate) use crate::q as hop;} mod m{pub(crate) type L=crate::p::hop::R; pub fn mak"
            "e()->L{crate::R{v:1}} pub fn run()->i32{make().v}}"
        ),
        [],
    ),
    "B-result-qself-local": (
        (
            "struct L { v:bool }\nstruct R { v:i32 }\ntrait Tr{type R;} struct X; impl Tr for X"
            "{type R=crate::R;} mod m{pub(crate) type L=<crate::X as crate::Tr>::R;pub fn make("
            ")->L{crate::R{v:2}} pub fn run()->i32{let tmp=make();tmp.v}}"
        ),
        [],
    ),
    "B-path-short-result": (
        (
            "struct L { v:bool }\nstruct R { v:i32 }\ntrait Tr {type L;} struct W; impl Tr for "
            "W {type L=R;}\nfn make<A:Tr<L=R>>()->A::L {R{v:3}} pub fn run()->i32{make::<W>().v"
            "}"
        ),
        [],
    ),
    "B-path-qual-result": (
        (
            "struct L { v:bool }\nstruct R { v:i32 }\ntrait Tr {type L;} struct W; impl Tr for "
            "W {type L=R;}\nfn make<A:Tr<L=R>>()-><A as Tr>::L {R{v:3}} pub fn run()->i32{make:"
            ":<W>().v}"
        ),
        [],
    ),
    "B07-outer-result-collision": (
        (
            "struct L { v:bool }\nstruct R { v:i32 }\ntrait Tr {type L;} struct W; impl Tr for "
            "W {type L=R;}\nmod m{pub(crate) type L=<crate::W as crate::Tr>::L; pub fn make()->"
            "L{crate::R{v:1}} pub fn run()->i32{make().v}}"
        ),
        [],
    ),
    "n1-qself-other-target": (
        (
            "struct L { v:bool }\nstruct R { v:i32 }\nstruct Q { v:u8 }\ntrait Tr{type R;} stru"
            "ct X; impl Tr for X{type R=crate::Q;} mod m{pub(crate) type L=<crate::X as crate::"
            "Tr>::R; pub fn make()->L{crate::Q{v:2}} pub fn run()->u8{make().v}}\n"
        ),
        [],
    ),
    "n2-reexport-renamed": (
        (
            "struct L { v:bool }\nstruct R { v:i32 }\nstruct Q { v:u8 }\nmod q{pub(crate) use c"
            "rate::Q as R;} mod p{pub(crate) use crate::q as hop;} mod m{pub(crate) type L=crat"
            "e::p::hop::R; pub fn make()->L{crate::Q{v:1}} pub fn run()->u8{make().v}}\n"
        ),
        [],
    ),
    "n3-qself-let-other": (
        (
            "struct L { v:bool }\nstruct R { v:i32 }\nstruct Q { v:u8 }\ntrait Tr{type R;} stru"
            "ct X; impl Tr for X{type R=crate::Q;} mod m{pub(crate) type L=<crate::X as crate::"
            "Tr>::R; pub fn make()->L{crate::Q{v:2}} pub fn run()->u8{let t=make(); t.v}}\n"
        ),
        [],
    ),
    "n4-resolved-control": (
        (
            "struct L { v:bool }\nstruct R { v:i32 }\nmod m{pub(crate) type L=crate::R; pub fn "
            "make()->L{crate::R{v:2}} pub fn run()->i32{make().v}}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "n5-discarded-stopped": (
        (
            "struct L { v:bool }\nstruct R { v:i32 }\ntrait Tr{type R;} struct X; impl Tr for X"
            "{type R=crate::R;} mod m{pub(crate) type L=<crate::X as crate::Tr>::R; pub fn make"
            "()->L{crate::R{v:2}} pub fn run(){make();}}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.return", 3, 158)],
    ),
    "n6-unit-alias-control": (
        (
            "struct L { v:bool }\nmod m{pub(crate) type U=(); pub fn act()->U{} pub fn run(){ac"
            "t();}}\n"
        ),
        [("unused.field", 1, 12), ("unused.return", 2, 60)],
    ),
    "n7-self-result-control": (
        (
            "struct L { v:bool }\nstruct R { v:i32 }\nimpl R { fn new()->Self{R{v:1}} } pub fn "
            "run()->i32{R::new().v}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "n8-plain-result-control": (
        (
            "struct L { v:bool }\nstruct R { v:i32 }\nfn make()->L{L{v:true}} pub fn run()->boo"
            "l{make().v}\n"
        ),
        [("unused.field", 2, 12)],
    ),
    "n9-stopped-method-chain": (
        (
            "struct L { v:bool }\nstruct R { v:i32 }\ntrait Tr{type R;} struct X; impl Tr for X"
            "{type R=crate::R;} mod m{pub(crate) type L=<crate::X as crate::Tr>::R; pub fn make"
            "()->L{crate::R{v:2}} pub fn run()->i32{let a=make(); let b=a; b.v}}\n"
        ),
        [],
    ),
}


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_RESULT_EVIDENCE_CASES.values()),
    ids=list(_RESULT_EVIDENCE_CASES),
)
def test_a_stopped_result_alias_gives_no_type_evidence(
    source: str, expected: list[Diagnostic]
) -> None:
    """A stopped result alias leaves a caller's member read unresolved.

    The written name names a declaration the file never confirms, so the read is not bound
    to a same-named in-file struct: a plain call, a `let` binding and a chain of `let`
    bindings all stop, and so do the three neighbours whose target is a third struct (the
    corpus accepts their conservative stop). A chain that resolves still reaches its class
    (`n4`), `Self` still names the type of its impl (`n7`), an unaliased result keeps its
    own type (`n8`), discarding a stopped result still reports `unused.return` (`n5`), and
    the unit alias keeps the pre-existing gap that reads it as a value (`n6`).
    """
    assert _diagnostics(source) == expected


_ABSOLUTE_USE_BINDING_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "r2-01-group-beside-local-module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod api { pub struct Bucket; }\n"
            "use ::{api::src as b};\n"
            "pub fn read(x:&b::L)->i32{x.v}\n"
        ),
        [("unused.field", 2, 12)],
    ),
    "r2-02-scoped-list-leading-marker": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod api { pub struct Bucket; }\n"
            "use ::api::{src as b};\n"
            "pub fn read(x:&b::L)->i32{x.v}\n"
        ),
        [("unused.field", 2, 12)],
    ),
    "r2-03-whole-external-crate": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod api { pub struct Bucket; }\n"
            "use ::api as b;\n"
            "pub fn read(x:&b::L)->i32{x.v}\n"
        ),
        [("unused.field", 2, 12)],
    ),
    "r2-04-block-absolute-use": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod api { pub struct Bucket; }\n"
            "pub fn go(){use ::api::src as b; let _=|x:&b::L|->i32{x.v};}\n"
        ),
        [("unused.field", 2, 12)],
    ),
    "r2-05-local-module-with-src-stays-external": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod api { pub(crate) mod src { pub(crate) type L = crate::R; } }\n"
            "use ::api::src as b;\n"
            "pub fn read(x:&b::L)->i32{x.v}\n"
        ),
        [("unused.field", 2, 12)],
    ),
    "r2-06-disabled-local-module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "#[cfg(any())] mod api { pub struct Bucket; }\n"
            "use ::api::src as b;\n"
            "pub fn read(x:&b::L)->i32{x.v}\n"
        ),
        [("unused.field", 2, 12)],
    ),
    "r2-07-root-alias-single-item": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api;\n"
            "pub mod src { pub(crate) type L = crate::R; }\n"
            "use ::api::src as b;\n"
            "pub fn read(x:&b::L)->i32{x.v}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r2-08-root-alias-scoped-list": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api;\n"
            "pub mod src { pub(crate) type L = crate::R; }\n"
            "use ::api::{src as b};\n"
            "pub fn read(x:&b::L)->i32{x.v}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r2-09-root-alias-group": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api;\n"
            "pub mod src { pub(crate) type L = crate::R; }\n"
            "use ::{api::src as b}; pub fn read(x:&b::L)->i32{x.v}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r2-10-root-alias-whole-module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api;\n"
            "pub mod src { pub(crate) type L = crate::R; }\n"
            "pub fn go(){use ::api as b; let _=|x:&b::src::L|->i32{x.v};}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r2-11-root-alias-in-block": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "extern crate self as api;\n"
            "pub mod src { pub(crate) type L = crate::R; }\n"
            "pub fn go(){use ::api::src as b; {let _=|x:&b::L|->i32{x.v};}}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r2-12-relative-control": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod api { pub(crate) mod src { pub(crate) type L = crate::R; } }\n"
            "use crate::api::src as b;\n"
            "pub fn read(x:&b::L)->i32{x.v}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r2-a08-original": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod api {} use ::api::src as binding; type P=binding::L; pub fn"
            " read(x:&P)->i32{x.v}\n"
        ),
        [("unused.field", 2, 12)],
    ),
    "r2-a09-original": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod api {} use ::{api::src as binding}; pub fn read(x:&binding::L)->i32{x.v}\n"
        ),
        [("unused.field", 2, 12)],
    ),
}

_GLOB_AND_EXTERN_BINDING_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "r4-01-extern-self-only-in-block": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::L;}pub(crate) type Pick=R; pub fn run(){extern"
            " crate self as a; let _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r4-02-extern-self-in-module-body": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::L;}pub(crate) type Pick=R; mod w{pub(crate)"
            " extern crate self as a; pub fn go(){let _=|x:&a::Pick|->i32{x.v};}}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r4-03-extern-self-at-root": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "extern crate self as a; pub(crate) type Pick=R; mod z{pub(crate) type"
            " Pick=crate::L;} pub fn run(){let _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r4-04-disabled-extern-self-resolves-outward": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;}pub(crate) type Pick=L; fn v(){} pub fn"
            " run(){#[cfg(any())] extern crate self as a; use crate::v as a; let"
            " _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r4-05-active-glob-beside-disabled-value": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::L;}mod s{pub mod a{pub(crate) type"
            " Pick=crate::R;}} fn v(){} pub fn run(){use crate::s::*; #[cfg(any())] use"
            " crate::v as a; let _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [("unused.field", 2, 12), ("unused.function", 3, 90)],
    ),
    "r4-06-disabled-glob-beside-active-value": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;}mod s{pub fn z(){}} fn v(){} pub fn"
            " run(){#[cfg(any())] use crate::s::*; use crate::v as a; let"
            " _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r4-07-block-module-beside-glob": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod s{pub mod a{pub(crate) type Pick=crate::L;}} pub fn run(){use crate::s::*;"
            " mod a{pub(crate) type Pick=crate::R;} let _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r4-08-super-glob-in-inner-module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} mod inner{pub fn t(){use super::*; let"
            " _=|x:&a::Pick|->i32{x.v};}}\n"
        ),
        [],
    ),
    "r4-09-extern-self-beside-glob": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod s{pub mod a{pub(crate) type Pick=crate::L;}}pub(crate) type Pick=R; fn v(){}"
            " pub fn run(){use crate::s::*; extern crate self as a; use crate::v as a; let"
            " _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r4-10-extern-self-in-nested-module-block": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "pub(crate) type Pick=R; mod outer{pub(crate) mod inner{pub fn go(){extern crate"
            " self as a; let _=|x:&a::Pick|->i32{x.v};}}} mod a{pub(crate) type"
            " Pick=crate::L;}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r4-11-extern-self-in-module-body-beside-outer-module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "pub(crate) type Pick=R; mod w{pub(crate) extern crate self as a; pub fn go(){let"
            " _=|x:&a::Pick|->i32{x.v};}} mod a{pub(crate) type Pick=crate::L;}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r4-12-glob-beside-value-both-typed": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;}mod s{pub mod a{pub(crate) type"
            " Pick=crate::R;}} fn v(){} pub fn run(){use crate::s::*; use crate::v as a; let"
            " _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [],
    ),
    "r4-13-glob-in-inner-block-beside-outer-value": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;}mod s{pub mod a{pub(crate) type"
            " Pick=crate::R;}} fn v(){} pub fn run(){use crate::v as a; {use crate::s::*; let"
            " _=|x:&a::Pick|->i32{x.v};}}\n"
        ),
        [],
    ),
    "r4-c-local-extern-plus-value": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::L;}pub(crate) type Pick=R; fn v(){} pub fn"
            " run(){extern crate self as a; use crate::v as a; let _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r4-c-local-glob-at-outer-block": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::L;}mod s{pub mod a{pub(crate) type"
            " Pick=crate::R;}} fn v(){} pub fn run(){use crate::s::*; {use crate::v as a; let"
            " _=|x:&a::Pick|->i32{x.v};}}\n"
        ),
        [],
    ),
    "r4-c-local-glob-plus-value": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::L;}mod s{pub mod a{pub(crate) type"
            " Pick=crate::R;}} fn v(){} pub fn run(){use crate::s::*; use crate::v as a; let"
            " _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [],
    ),
}

_EXTERN_CRATE_TARGET_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "r5-01-grouped-binding": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "pub(crate) type Pick=R; mod v{pub(crate) extern crate self as mixed; pub fn"
            " mixed(){}} mod a{pub(crate) type Pick=crate::L;} pub fn accept(){use"
            " crate::v::{mixed as a}; let _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r5-02-deeper-module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "pub(crate) type Pick=R; mod v{pub(crate) mod w{pub(crate) extern crate self as"
            " mixed; pub fn mixed(){}}} mod a{pub(crate) type Pick=crate::L;} pub fn"
            " accept(){use crate::v::w::mixed as a; let _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r5-03-const-beside-extern": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "pub(crate) type Pick=R; mod v{pub(crate) extern crate self as mixed; pub const"
            " mixed:i32=1;} mod a{pub(crate) type Pick=crate::L;} pub fn accept(){use"
            " crate::v::mixed as a; let _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r5-04-alias-name-is-not-the-target-name": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} mod v{pub(crate) extern crate self as"
            " other; pub fn mixed(){}} pub fn accept(){use crate::v::mixed as a; let"
            " _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r5-05-disabled-extern-crate": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} mod v{#[cfg(any())] pub(crate) extern crate"
            " self as mixed; pub fn mixed(){}} pub fn accept(){use crate::v::mixed as a; let"
            " _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r5-06-extern-beside-value-beside-glob": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "pub(crate) type Pick=R; mod v{pub(crate) extern crate self as mixed; pub fn"
            " mixed(){}} mod s{pub fn z(){}} mod a{pub(crate) type Pick=crate::L;} pub fn"
            " accept(){use crate::s::*; use crate::v::mixed as a; let"
            " _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r5-07-extern-target-through-relative-use": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "pub(crate) type Pick=R; mod v{pub(crate) extern crate self as mixed; pub fn"
            " mixed(){}} mod a{pub(crate) type Pick=crate::L;} mod w{pub fn go(){use"
            " super::v::mixed as a; let _=|x:&a::Pick|->i32{x.v};}}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r5-c-mixed-extern": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "pub(crate) type Pick=R; mod v{pub(crate) extern crate self as mixed; pub fn"
            " mixed(){}} mod a{pub(crate) type Pick=crate::L;} pub fn accept(){use"
            " crate::v::mixed as a; {let _=|x:&a::Pick|->i32{x.v};}}\n"
        ),
        [("unused.field", 1, 12)],
    ),
    "r5-c-mixed-extern-root": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "pub(crate) type Pick=R; extern crate self as mixed; fn mixed(){} mod a{pub(crate)"
            " type Pick=crate::L;} pub fn accept(){use crate::mixed as a; {let"
            " _=|x:&a::Pick|->i32{x.v};}}\n"
        ),
        [("unused.field", 1, 12)],
    ),
}

_CONFINED_PATH_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "r6-01-disabled-module-around-the-call": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "#[cfg(any())] mod off{pub fn work(){}} #[cfg(any())] mod carrier{fn"
            " inner(){crate::off::work();}} mod live{fn work(){}}\n"
        ),
        [
            ("unused.field", 1, 12),
            ("unused.field", 2, 12),
            ("unused.function", 3, 69),
            ("unused.function", 3, 111),
        ],
    ),
    "r6-02-disabled-function-with-nested-blocks": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "#[cfg(any())] mod off{pub fn work(){}} #[cfg(any())] fn ghost(){if"
            " true{crate::off::work();} {crate::off::work();}} mod live{fn work(){}}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 129)],
    ),
    "r6-03-disabled-impl-block": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "#[cfg(any())] mod off{pub fn work(){}} #[cfg(any())] struct G; #[cfg(any())] impl"
            " G{fn go(){crate::off::work();}} mod live{fn work(){}}\n"
        ),
        [
            ("unused.field", 1, 12),
            ("unused.field", 2, 12),
            ("unused.function", 3, 88),
            ("unused.function", 3, 127),
        ],
    ),
    "r6-04-disabled-use-inside-a-live-module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "#[cfg(any())] mod off{pub fn work(){}} mod m{#[cfg(any())] use crate::off::work;}"
            " mod live{fn work(){}}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 95)],
    ),
    "r6-05-reexport-terminal-outside-its-container": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod orig{pub fn work(){}} mod p{pub use crate::orig::work;} mod elsewhere{fn"
            " work(){}} pub fn go(){crate::p::work();}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 78)],
    ),
    "r6-06-live-path-keeps-its-target-reachable": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod live{pub fn work(){}} pub fn go(){crate::live::work();}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12)],
    ),
    "r6-07-live-path-beside-a-disabled-twin": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod live{pub fn work(){}} #[cfg(any())] fn ghost(){crate::live::work();} pub fn"
            " go(){crate::live::work();}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12)],
    ),
    "r6-08-disabled-terminal-beside-live-terminal": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod m{#[cfg(any())] pub fn work(){} pub fn work(){}} mod live{pub fn work(){}}"
            " pub fn go(){crate::m::work();}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12)],
    ),
    "r6-09-reexport-const-terminal": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod orig{pub const WORK:i32=1;} mod p{pub use crate::orig::WORK;} mod"
            " elsewhere{fn WORK(){}} pub fn go(){let _=crate::p::WORK;}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 84)],
    ),
    "r6-10-macro-terminal": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "#[macro_export] macro_rules! work{()=>{}} mod p{pub(crate) use crate::work;} mod"
            " elsewhere{fn work(){}} pub fn go(){crate::p::work!();}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 95)],
    ),
    "r6-11-reexport-of-nested-target": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod orig{pub mod deep{pub fn work(){}}} mod p{pub use crate::orig::deep::work;}"
            " mod outer{mod elsewhere{fn work(){}} pub fn go(){crate::p::work();}}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 108)],
    ),
    "r6-12-reexport-terminal-in-nested-container": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod orig{pub fn work(){}} mod outer{mod p{pub use crate::orig::work;} mod side{fn"
            " work(){}} pub fn go(){crate::outer::p::work();}}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 83)],
    ),
    "r6-e-active-reexport-disabled-twin": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod orig{pub fn work()->i32{3}} mod p{#[cfg(any())] pub fn work(){} pub use"
            " crate::orig::work;} mod elsewhere {fn work(){}} pub fn go(){crate::p::work();}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 115)],
    ),
    "r6-e-disabled-function-target": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod src{#[cfg(any())] pub fn work(){}} #[cfg(any())] fn"
            " ghost(){crate::src::work();} mod elsewhere {fn work(){}}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 104)],
    ),
    "r6-e-disabled-path-masks-unused": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "#[cfg(any())] mod off{pub fn work(){}} #[cfg(any())] fn"
            " ghost(){crate::off::work();} mod live {fn work(){}}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 99)],
    ),
    "r6-e-disabled-use-masks-unused": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "#[cfg(any())] mod off{pub fn work(){}} #[cfg(any())] use crate::off::work; mod"
            " live {fn work(){}}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 89)],
    ),
}


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_ABSOLUTE_USE_BINDING_CASES.values()),
    ids=list(_ABSOLUTE_USE_BINDING_CASES),
)
def test_an_explicit_absolute_use_leaves_the_file_unless_the_root_aliases_it(
    source: str, expected: list[Diagnostic]
) -> None:
    """An explicit `::` on a `use` names another crate before any local module of that name.

    A leading `::` is dropped from the expanded module identity, so the binding is read
    from the use item itself: an absolute binding leaves the file even when the file
    declares a module of the same first name, and the external fallback keeps the terminal
    name of the annotation. Only a root `extern crate self as X` makes `::X` this same
    crate, and then the binding starts at the crate root, in a block or in the item list
    of the file alike. The relative control still follows the file's own module.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_GLOB_AND_EXTERN_BINDING_CASES.values()),
    ids=list(_GLOB_AND_EXTERN_BINDING_CASES),
)
def test_a_glob_or_an_extern_crate_at_the_use_site_may_bind_the_type_name(
    source: str, expected: list[Diagnostic]
) -> None:
    """A value-only import does not settle the type namespace while a glob may fill it.

    An active `extern crate self as X` in the same item list names the crate root and
    answers before the value import, and so do a block module and the glob an explicit
    import shadows. A glob the file cannot expand leaves the name owned without a
    confirmed type source, so the search stops instead of reading an outer module of that
    name; a disabled glob, extern crate or value import counts as absent, and a glob on
    its own keeps resolving outward. The disabled value import of the glob row also stops
    consuming the function it names, which rustc 1.91.1 reports as never used at 3:90.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_EXTERN_CRATE_TARGET_CASES.values()),
    ids=list(_EXTERN_CRATE_TARGET_CASES),
)
def test_an_extern_crate_in_the_import_target_binds_the_type_name_too(
    source: str, expected: list[Diagnostic]
) -> None:
    """A container that declares an `extern crate` under a name binds that name as a type.

    `extern crate self as mixed` beside `fn mixed` makes one import reach both namespaces,
    at the file root and in a module body, so the binding names the crate root instead of
    dropping out as a value-only import. An alias of another name, a disabled declaration
    and a declaration of another crate keep the value-only reading.
    """
    assert _diagnostics(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_CONFINED_PATH_CASES.values()),
    ids=list(_CONFINED_PATH_CASES),
)
def test_a_path_confirms_a_container_without_confirming_its_terminal(
    source: str, expected: list[Diagnostic]
) -> None:
    """A path that reaches a container keeps only that container's names alive.

    A path written inside a `cfg(any())` item is removed with it, so it no longer keeps a
    same-named live function of another module reachable. A live path whose container the
    file confirms but whose terminal it does not (a re-export, a macro or a disabled twin)
    confines the terminal to the declarations of that container instead of the whole file,
    while a live path that does reach a declaration keeps it reachable.
    """
    assert _diagnostics(source) == expected


_DISABLED_CONSUMER_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "consumed-disabled-01-depth1-call": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod live{fn work(){}} #[cfg(any())] fn ghost(){crate::live::work();}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 13)],
    ),
    "consumed-disabled-02-depth2-modules": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod live{fn work(){}} #[cfg(any())] mod off{pub mod inner{pub fn"
            " g(){crate::live::work();}}}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 13)],
    ),
    "consumed-disabled-03-depth3-modules": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod live{fn work(){}} #[cfg(any())] mod a{mod b{mod c{pub fn"
            " g(){crate::live::work();}}}}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 13)],
    ),
    "consumed-disabled-04-super-path": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod live{fn work(){}} mod m{#[cfg(any())] fn ghost(){super::live::work();} pub fn"
            " other(){}}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 13)],
    ),
    "consumed-disabled-05-self-path": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod live{fn work(){}} mod m{fn helper(){} #[cfg(any())] fn"
            " ghost(){self::helper();}}\n"
        ),
        [
            ("unused.field", 1, 12),
            ("unused.field", 2, 12),
            ("unused.function", 3, 13),
            ("unused.function", 3, 32),
        ],
    ),
    "consumed-disabled-06-nested-block-and-if": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod live{fn work(){}} #[cfg(any())] fn ghost(){if true{crate::live::work();}"
            " {{crate::live::work();}}}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 13)],
    ),
    "consumed-disabled-07-closure-body": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod live{fn work(){}} #[cfg(any())] fn ghost(){let f=||{crate::live::work();};"
            " f();}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 13)],
    ),
    "consumed-disabled-08-impl-block": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod live{fn work(){}} #[cfg(any())] struct G; #[cfg(any())] impl G{fn"
            " go(){crate::live::work();}}\n"
        ),
        [
            ("unused.field", 1, 12),
            ("unused.field", 2, 12),
            ("unused.function", 3, 13),
            ("unused.function", 3, 71),
        ],
    ),
    "consumed-disabled-09-trait-default-method": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod live{fn work(){}} #[cfg(any())] trait T{fn go(){crate::live::work();}}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 13)],
    ),
    "consumed-disabled-10-use-alias": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod live{fn work(){}} #[cfg(any())] use crate::live::work as w;\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 13)],
    ),
    "consumed-disabled-11-use-plain": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod live{fn work(){}} #[cfg(any())] use crate::live::work;\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 13)],
    ),
    "consumed-disabled-12-turbofish": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod live{fn work<T>(){}} #[cfg(any())] fn ghost(){crate::live::work::<i32>();}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12), ("unused.function", 3, 13)],
    ),
    "consumed-disabled-13-active-caller-control": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod live{pub fn work(){}} pub fn go(){crate::live::work();}\n"
        ),
        [("unused.field", 1, 12), ("unused.field", 2, 12)],
    ),
}


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_DISABLED_CONSUMER_CASES.values()),
    ids=list(_DISABLED_CONSUMER_CASES),
)
def test_a_disabled_item_neither_consumes_nor_names_a_declaration(
    source: str, expected: list[Diagnostic]
) -> None:
    """A path inside a `cfg(any())` item consumes nothing, so the target stays unused.

    Reference evidence: every row except the `active-caller` control compiles with rustc
    1.91.1 (edition 2024, default warnings) and prints `function ... is never used` for the
    declaration the disabled path names; the control row keeps a live caller, so rustc
    reports nothing for it. A disabled `call` path, a disabled `use` (with or without an
    alias), a `crate::`, `self::` or `super::` root, nesting one to three items deep, a
    block, an `if` branch, a closure body, an `impl` body, a trait default method and a
    turbofish call all lose their consumption. The two `mod live` field rows are unchanged
    by this rule.
    """
    assert _diagnostics(source) == expected


_GLOB_REEXPORT_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "r6-01-super-glob-in-module": (
        (
            "fn run_task(){}\n"
            "mod portal{use super::*; pub fn go(){self::run_task()}}\n"
            "pub fn entry(){portal::go()}\n"
        ),
        [],
    ),
    "r6-02-reexport-glob-called-from-root": (
        (
            "fn run_task(){}\n"
            "mod portal{pub(super) use super::*;}\n"
            "pub fn entry(){crate::portal::run_task()}\n"
        ),
        [],
    ),
    "r6-03-glob-in-nested-module": (
        (
            "mod area{fn run_task(){} pub mod portal{use super::*; pub fn go(){self::run_task()}}} "
            "pub fn entry(){area::portal::go()}\n"
        ),
        [],
    ),
    "r6-04-glob-reached-through-a-sibling": (
        (
            "fn run_task(){} mod portal{pub(super) use super::*;} mod second{pub fn go(){super::por"
            "tal::run_task()}}\n"
        ),
        [],
    ),
    "r6-05-grouped-called": (
        (
            "fn run_task(){} mod portal{pub(super) use super::*;} mod second{pub fn go(){super::por"
            "tal::run_task()}} pub fn entry(){second::go()}\n"
        ),
        [],
    ),
    "r6-06-root-function-stays-unused-R6-8": (
        (
            "mod portal{pub(super) mod live{pub fn run_task(){}} pub(super) use live::*;} fn run_ta"
            "sk(){} pub fn entry(){crate::portal::run_task()}\n"
        ),
        [
            ("unused.function", 1, 81),
        ],
    ),
    "r6-07-impl-method-homonym-R6-5": (
        (
            "pub struct Wrap; impl Wrap{fn run_task(){}} mod portal{pub(super) use crate::Wrap as W"
            ";} pub fn entry(){crate::portal::W::run_task()}\n"
        ),
        [],
    ),
    "r6-08-glob-through-outer-module-R6-7": (
        (
            "mod outer{pub(super) fn run_task(){}} mod portal{pub(super) use super::outer::*;} pub "
            "fn entry(){crate::portal::run_task()}\n"
        ),
        [],
    ),
    "r6-09-arch-c03-glob-reexport": (
        ("fn k() -> i32 { 1 }\nmod b { pub use super::*; }\npub fn f() -> i32 { crate::b::k() }\n"),
        [],
    ),
    "r6-10-arch-c07-glob-via-use-alias": (
        (
            "fn k() -> i32 { 1 }\n"
            "mod b { pub(crate) use super::*; }\n"
            "pub fn f() -> i32 { use crate::b::k as m; m() }\n"
        ),
        [],
    ),
    "r6-11-arch-c08-glob-through-sibling-module": (
        (
            "fn k() -> i32 { 1 }\n"
            "mod b { pub(crate) use super::*; }\n"
            "mod c { pub(crate) fn g() -> i32 { super::b::k() } }\n"
            "pub fn f() -> i32 { c::g() }\n"
        ),
        [],
    ),
    "r6-12-arch-c13-glob-in-nested-module": (
        (
            "mod a {\n"
            "    fn k() -> i32 { 1 }\n"
            "    pub(crate) mod b { pub(crate) use super::*; }\n"
            "    pub(crate) fn g() -> i32 { self::b::k() }\n"
            "}\n"
            "pub fn f() -> i32 { a::g() }\n"
        ),
        [],
    ),
    "r6-13-arch-c14-glob-and-another-dead-function": (
        (
            "fn k() -> i32 { 1 }\n"
            "fn j() -> i32 { 2 }\n"
            "mod b { pub(crate) use super::*; }\n"
            "pub fn f() -> i32 { crate::b::k() }\n"
        ),
        [
            ("unused.function", 2, 4),
        ],
    ),
    "r6-14-arch-c99-explicit-reexport": (
        (
            "mod a { pub type Both = u16; pub fn Both() {} }\n"
            "mod b { pub use crate::a::Both as k; }\n"
            "fn k() -> i32 { 17 }\n"
            "pub fn f() { use crate::b::k as m; m(); }\n"
        ),
        [
            ("unused.function", 3, 4),
        ],
    ),
    "r6-15-arch-c01-explicit-reexport-control": (
        (
            "fn k() -> i32 { 1 }\n"
            "mod b { pub(crate) use crate::k; }\n"
            "pub fn f() -> i32 { crate::b::k() }\n"
        ),
        [],
    ),
    "r6-16-arch-c04-glob-to-public-target": (
        (
            "mod a { pub(crate) fn k() -> i32 { 1 } }\n"
            "mod b { pub(crate) use crate::a::*; }\n"
            "pub fn f() -> i32 { crate::b::k() }\n"
        ),
        [],
    ),
    "r6g-01-self-root-inside-a-module": (
        (
            "mod m{fn k()->i32{1} pub(crate) mod b{pub(crate) use super::*;} pub(crate) fn g()->i32"
            "{self::b::k()}} pub fn f()->i32{m::g()}\n"
        ),
        [],
    ),
    "r6g-02-super-root": (
        (
            "mod m{fn k()->i32{1} pub(crate) mod b{pub(crate) use super::*;} pub(crate) fn g()->i32"
            "{super::m::b::k()}} pub fn f()->i32{m::g()}\n"
        ),
        [],
    ),
    "r6g-03-glob-seen-from-a-block": (
        ("fn k()->i32{1} mod b{pub(crate) use super::*;} pub fn f()->i32{{crate::b::k()}}\n"),
        [],
    ),
    "r6g-04-two-level-glob-chain": (
        (
            "mod a{pub(crate) fn k()->i32{1}} mod b{pub(crate) use crate::a::*;} mod c{pub(crate) u"
            "se super::b::*;} pub fn f()->i32{crate::c::k()}\n"
        ),
        [],
    ),
    "r6g-05-disabled-glob-stays-confined": (
        (
            "mod b{pub(crate) mod inner{pub(crate) fn k()->i32{1}} pub(crate) use self::inner::k; #"
            "[cfg(any())] pub(crate) use super::*;} fn k()->i32{2} pub fn f()->i32{crate::b::k()}\n"
        ),
        [
            ("unused.function", 1, 129),
        ],
    ),
    "r6g-06-pub-super-glob-target": (
        (
            "mod outer{pub(super) fn k()->i32{1}} mod b{pub(crate) use crate::outer::*;} pub fn f()"
            "->i32{crate::b::k()}\n"
        ),
        [],
    ),
    "r6g-07-one-of-two-globs-declares-the-terminal": (
        (
            "mod b{pub(crate) mod p{pub(crate) fn k()->i32{1}} pub(crate) mod q{pub(crate) fn j()->"
            "i32{2}} pub(crate) use self::p::*; pub(crate) use self::q::*;} fn k()->i32{3} pub fn f"
            "()->i32{crate::b::k()}\n"
        ),
        [
            ("unused.function", 1, 153),
        ],
    ),
    "r6g-08-out-of-line-glob-target": (
        ("mod x; mod b{pub(crate) use crate::x::*;} pub fn f()->i32{crate::b::k()}\n"),
        [],
    ),
}


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_GLOB_REEXPORT_CASES.values()),
    ids=list(_GLOB_REEXPORT_CASES),
)
def test_a_glob_import_confines_a_terminal_to_the_target_that_declares_it(
    source: str, expected: list[Diagnostic]
) -> None:
    """A confirmed container that imports a glob re-exports the glob target's items.

    A path whose container this file confirms keeps a terminal the container does not
    declare inside that container, but an active glob re-exports the declarations of its
    own target, so the terminal stays reachable there and only where a target declares it.
    A container without an active glob keeps the confinement, a glob chain the file cannot
    follow keeps the terminal reachable across the whole file, a disabled glob counts as
    absent, and a path whose container the file does not confirm keeps the name everywhere.
    The rows are the advance check's `R6-1`...`R6-8` and the architecture's `c01`...`c14`
    and `c99` fixtures; the root function of `R6-8` stays reported because the glob brings
    the target's own function of that name, which a container-wide exception would lose.
    """
    assert _diagnostics(source) == expected


_ABSOLUTE_VALUE_IMPORT_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "r2-01-external-function": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod api{} mod a{pub(crate) type L=crate::R;}\n"
            "pub fn run(){use ::api::provide as a;a(); let _=|x:&a::L|->i32{x.v};}\n"
        ),
        [],
    ),
    "r2-02-external-constant": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod api{} mod a{pub(crate) type L=crate::R;}\n"
            "pub fn run(){use ::api::{ITEM as a};let _=a; let _=|x:&a::L|->i32{x.v};}\n"
        ),
        [],
    ),
    "r2-03-external-static": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod api{} mod a{pub(crate) type L=crate::R;}\n"
            "pub fn run(){use ::{api::ITEM as a};let _=a; let _=|x:&a::L|->i32{x.v};}\n"
        ),
        [],
    ),
    "r2-04-external-function-and-module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod api{} mod a{pub(crate) type L=crate::R;}\n"
            "pub fn run(){use ::api::provide as a;a(); let _=|x:&a::L|->i32{x.v};}\n"
        ),
        [],
    ),
    "r2-05-external-module-only": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod api{} mod a{pub(crate) type L=crate::R;}\n"
            "pub fn run(){use ::api::provide as a; let _=|x:&a::L|->i32{x.v};}\n"
        ),
        [],
    ),
    "r2-06-same-item-list-declares-the-module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod api{} mod a{pub(crate) type L=crate::R;}\n"
            "pub fn run(){use ::api::provide as a; mod a{pub(crate) type L=crate::R;}a(); let _=|x:"
            "&a::L|->i32{x.v};}\n"
        ),
        [
            ("unused.field", 1, 12),
        ],
    ),
    "r2x-01-outer-use-alias-of-a-module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type L=crate::R;}\n"
            "use crate::b as a;\n"
            "pub fn run(){use ::api::provide as a; let _=|x:&a::L|->i32{x.v};}\n"
        ),
        [],
    ),
    "r2x-02-outer-extern-crate-self": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "extern crate self as a;\n"
            "pub fn run(){use ::api::provide as a; let _=|x:&a::L|->bool{x.v};}\n"
        ),
        [],
    ),
    "r2x-03-no-competitor-keeps-the-external-fallback": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod api{} use ::api::src as binding; pub fn read(){let _=|x:&binding::L|->i32{x.v};}\n"
        ),
        [
            ("unused.field", 2, 12),
        ],
    ),
    "r2x-04-external-constant-beside-an-outer-module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type L=crate::R;}\n"
            "pub fn run(){use ::api::ITEM as a;let _=a; let _=|x:&a::L|->i32{x.v};}\n"
        ),
        [],
    ),
    "r2x-05-external-function-in-a-nested-block": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type L=crate::R;}\n"
            "pub fn run(){{use ::api::provide as a;a(); let _=|x:&a::L|->i32{x.v};}}\n"
        ),
        [],
    ),
    "r2x-06-outer-declared-module-in-a-block": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type L=crate::R;}\n"
            "pub fn run(){{use ::api::provide as a; mod a{pub(crate) type L=crate::R;} let _=|x:&a:"
            ":L|->i32{x.v};}}\n"
        ),
        [
            ("unused.field", 1, 12),
        ],
    ),
    "r2x-07-outer-declaration-in-an-enclosing-block": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "pub fn run(){mod a{pub(crate) type L=crate::R;} {use ::api::provide as a; let _=|x:&a:"
            ":L|->i32{x.v};}}\n"
        ),
        [],
    ),
    "r2x-08-outer-glob-with-no-explicit-binding": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod s{pub mod a{pub(crate) type L=crate::R;}}\n"
            "use crate::s::*;\n"
            "pub fn run(){use ::api::provide as a; let _=|x:&a::L|->i32{x.v};}\n"
        ),
        [],
    ),
    "r2x-09-inner-absolute-use-beside-a-local-glob": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod bag{pub fn z(){}}\n"
            "pub fn run(){use ::api::provide as a; use crate::bag::*; z(); let"
            " _=|x:&a::L|->i32{x.v};}\n"
            "pub fn mk()->(L,R){(L{v:true},R{v:1})}\n"
        ),
        [],
    ),
    "r2x-10-inner-absolute-use-beside-an-outer-glob": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod bag{pub fn z(){}}\n"
            "use crate::bag::*;\n"
            "pub fn run(){use ::api::provide as a; z(); let _=|x:&a::L|->i32{x.v};}\n"
            "pub fn mk()->(L,R){(L{v:true},R{v:1})}\n"
        ),
        [],
    ),
}


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_ABSOLUTE_VALUE_IMPORT_CASES.values()),
    ids=list(_ABSOLUTE_VALUE_IMPORT_CASES),
)
def test_an_explicit_absolute_external_use_leaves_the_type_namespace_open(
    source: str, expected: list[Diagnostic]
) -> None:
    """An absolute use of an external crate does not settle a name's type namespace.

    The imported item may be a module that answers the type path, or a function, constant or
    static that leaves the path to an outer binding, so a name an outer item list binds as
    well has no confirmed type source and the search stops instead of leaving the file.
    Without such a binding the path still leaves the file and falls back to its final
    segment, and a module the same item list declares answers before the import. An active
    glob along the same outward search also stops it, because the absolute external use
    counts as an explicit import of the name: that stop is approved, and rustc reports both
    fields unread where the rule reports nothing. The rows are the advance check's
    `function`, `constant`, `static`, `dual`, `module`, `same-scope`, `g1` and `g2` fixtures.
    """
    assert _diagnostics(source) == expected


_SHADOWING_GLOB_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "r4-01-block-glob-and-outer-extern-crate-self": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} type Pick=L; mod bag{pub mod a{pub(crate) type P"
            "ick=crate::R;}} pub fn value(){}\n"
            "pub fn run(){extern crate self as a; {use crate::bag::*; let _=|x:&a::Pick|->i32{x.v};"
            "}}\n"
        ),
        [],
    ),
    "r4-02-block-glob-and-value-import-beside-extern": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} type Pick=L; mod bag{pub mod a{pub(crate) type P"
            "ick=crate::R;}} pub fn value(){}\n"
            "pub fn run(){use crate::value as a; extern crate self as a; {use crate::bag::*; let _="
            "|x:&a::Pick|->i32{x.v};}}\n"
        ),
        [],
    ),
    "r4-03-block-glob-beside-an-inner-value-import": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} type Pick=L; mod bag{pub mod a{pub(crate) type P"
            "ick=crate::R;}} pub fn value(){}\n"
            "pub fn run(){extern crate self as a; {use crate::bag::*; use crate::value as a; let _="
            "|x:&a::Pick|->i32{x.v};}}\n"
        ),
        [],
    ),
    "r4-04-disabled-block-glob": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} type Pick=L; mod bag{pub mod a{pub(crate) type P"
            "ick=crate::R;}} pub fn value(){}\n"
            "pub fn run(){extern crate self as a; {#[cfg(any())] use crate::bag::*; let _=|x:&a::Pi"
            "ck|->bool{x.v};}}\n"
        ),
        [
            ("unused.field", 2, 12),
        ],
    ),
    "r4-05-block-glob-and-target-extern-crate": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} type Pick=L; mod bag{pub mod a{pub(crate) type P"
            "ick=crate::R;}} pub fn value(){}\n"
            "mod exported{pub(crate) extern crate self as both; pub fn both(){}}\n"
            "pub fn run(){use crate::exported::both as a; {use crate::bag::*; let _=|x:&a::Pick|->i"
            "32{x.v};}}\n"
        ),
        [],
    ),
    "r4-06-block-glob-and-target-extern-beside-value-import": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} type Pick=L; mod bag{pub mod a{pub(crate) type P"
            "ick=crate::R;}} pub fn value(){}\n"
            "mod exported{pub(crate) extern crate self as both; pub fn both(){}}\n"
            "pub fn run(){use crate::exported::both as a; {use crate::bag::*; use crate::value as a"
            "; let _=|x:&a::Pick|->i32{x.v};}}\n"
        ),
        [],
    ),
    "r4-07-block-glob-and-outer-absolute-alias": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} type Pick=L; mod bag{pub mod a{pub(crate) type P"
            "ick=crate::R;}} pub fn value(){}\n"
            "extern crate self as root_name;\n"
            "pub fn run(){use ::root_name as a; {use crate::bag::*; let _=|x:&a::Pick|->i32{x.v};}}"
            "\n"
        ),
        [],
    ),
    "r4-08-inner-explicit-type-import": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} type Pick=L; mod bag{pub mod a{pub(crate) type P"
            "ick=crate::R;}} pub fn value(){}\n"
            "pub fn run(){extern crate self as a; {use crate::bag::a; let _=|x:&a::Pick|->i32{x.v};"
            "}}\n"
        ),
        [
            ("unused.field", 1, 12),
        ],
    ),
    "r4g-01-block-glob-beside-an-outer-declared-module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} mod s{pub fn z(){}} pub fn run(){use crate::s::*"
            "; let _=|x:&a::Pick|->i32{x.v};}\n"
        ),
        [
            ("unused.field", 1, 12),
        ],
    ),
    "r4g-02-block-glob-beside-an-outer-keyword-use": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod b{pub(crate) type Pick=crate::R;} type Pick=L; mod bag{pub mod a{pub(crate) type P"
            "ick=crate::L;}} pub fn run(){use crate::b as a; {use crate::bag::*; let _=|x:&a::Pick|"
            "->bool{x.v};}}\n"
        ),
        [
            ("unused.field", 1, 12),
        ],
    ),
    "r4g-03-block-glob-beside-an-outer-whole-root-alias": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "pub(crate) type Pick=R; mod bag{pub mod a{pub(crate) type Pick=crate::L;}} pub fn run("
            "){use crate as a; {use crate::bag::*; let _=|x:&a::Pick|->bool{x.v};}}\n"
        ),
        [
            ("unused.field", 1, 12),
        ],
    ),
    "r4g-04-extern-crate-in-a-module-body-beside-a-block-glob": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} type Pick=L; mod bag{pub mod a{pub(crate) type P"
            "ick=crate::R;}} pub fn value(){}\n"
            "mod m{extern crate self as a; pub fn read()->i32{{use crate::bag::*; let _=|x:&a::Pick"
            "|->i32{x.v}; 0}}}\n"
        ),
        [],
    ),
    "r4g-05-target-extern-crate-in-a-module-body-beside-a-block-glob": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} type Pick=L; mod bag{pub mod a{pub(crate) type P"
            "ick=crate::R;}} pub fn value(){}\n"
            "mod exported{pub(crate) extern crate self as both; pub fn both(){}}\n"
            "mod m{use crate::exported::both as a; pub fn read()->i32{{use crate::bag::*; let _=|x:"
            "&a::Pick|->i32{x.v}; 0}}}\n"
        ),
        [],
    ),
    "r4g-06-two-block-globs-beside-an-outer-extern-crate": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} type Pick=L; mod bag{pub mod a{pub(crate) type P"
            "ick=crate::R;}} pub fn value(){}\n"
            "pub fn run(){extern crate self as a; {use crate::bag::*; {let _=|x:&a::Pick|->i32{x.v}"
            ";}}}\n"
        ),
        [],
    ),
    "r4g-07-disabled-extern-crate-beside-a-block-glob": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} type Pick=L; mod bag{pub mod a{pub(crate) type P"
            "ick=crate::R;}} pub fn value(){}\n"
            "pub fn run(){#[cfg(any())] extern crate self as a; {use crate::bag::*; let _=|x:&a::Pi"
            "ck|->i32{x.v};}}\n"
        ),
        [
            ("unused.field", 1, 12),
        ],
    ),
    "r4g-08-inner-explicit-module-declaration-beside-a-glob": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} mod bag{pub mod a{pub(crate) type Pick=crate::L;"
            "}} pub fn run(){extern crate self as a; {use crate::bag::*; mod a{pub(crate) type Pick"
            "=crate::L;} let _=|x:&a::Pick|->bool{x.v};}}\n"
        ),
        [
            ("unused.field", 2, 12),
        ],
    ),
    "r4g-09-two-block-globs-beside-a-target-extern-crate": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} type Pick=L; mod bag{pub mod a{pub(crate) type P"
            "ick=crate::R;}} pub fn value(){}\n"
            "mod exported{pub(crate) extern crate self as both; pub fn both(){}}\n"
            "pub fn run(){use crate::exported::both as a; {use crate::bag::*; {let _=|x:&a::Pick|->"
            "i32{x.v};}}}\n"
        ),
        [],
    ),
    "r4g-10-outer-absolute-alias-beside-a-block-glob-in-a-module": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod a{pub(crate) type Pick=crate::R;} type Pick=L; mod bag{pub mod a{pub(crate) type P"
            "ick=crate::R;}} pub fn value(){}\n"
            "extern crate self as root_name;\n"
            "mod m{use ::root_name as a; pub fn read()->i32{{use crate::bag::*; let _=|x:&a::Pick|-"
            ">i32{x.v}; 0}}}\n"
        ),
        [],
    ),
}


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_SHADOWING_GLOB_CASES.values()),
    ids=list(_SHADOWING_GLOB_CASES),
)
def test_an_inner_active_glob_may_bind_ahead_of_an_outer_crate_source(
    source: str, expected: list[Diagnostic]
) -> None:
    """An inner active glob may bind a name an outer crate item names.

    An `extern crate self` declaration, an import that names an `extern crate` item and an
    absolute alias of this file's own crate all name a crate item, and an active glob in an
    inner item list may bind that name ahead of them, so the file has no confirmed type
    source and the search stops. A module an outer item list declares, a keyword-rooted use
    and a whole-root alias keep resolving outward, a disabled glob or `extern crate` counts
    as absent, and an explicit inner import answers ahead of the glob. The rows are the
    advance check's `S1`...`S8` fixtures.

    `r4g-02` (an outer `use crate::b as a`) and `r4g-03` (an outer `use crate as a`) are
    known-limit controls, not the expected behavior: Rust lets the inner glob's `bag::a`
    answer first, so the unread field is `R.v` at `2:12`, while an older source of the
    first segment keeps resolving through the outer binding.
    """
    assert _diagnostics(source) == expected


_R1_OUT_OF_LINE_MODULE_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "mf-01-absolute-use-through-the-crate-alias": (
        (
            "pub struct L { v:bool }\n"
            "pub struct R { v:i32 }\n"
            "extern crate self as api_name;\n"
            "pub mod local{pub(crate) type Picked=super::L;}\n"
            "use ::api_name::local as binding;\n"
            "pub fn read_dummy(x:&binding::Picked)->i32{x.v}\n"
        ),
        [
            ("unused.field", 2, 16),
        ],
    ),
    "mf-02-absolute-grouped-alias": (
        (
            "pub struct L { v:bool }\n"
            "pub struct R { v:i32 }\n"
            "extern crate self as api_name;\n"
            "pub mod local{pub(crate) type Picked=super::L;}\n"
            "use ::api_name::{local as binding};\n"
            "pub fn read_dummy(x:&binding::Picked)->i32{x.v}\n"
        ),
        [
            ("unused.field", 2, 16),
        ],
    ),
    "mf-03-absolute-leading-marker-list": (
        (
            "pub struct L { v:bool }\n"
            "pub struct R { v:i32 }\n"
            "extern crate self as api_name;\n"
            "pub mod local{pub(crate) type Picked=super::L;}\n"
            "use ::{api_name::local as binding};\n"
            "pub fn read_dummy(x:&binding::Picked)->i32{x.v}\n"
        ),
        [
            ("unused.field", 2, 16),
        ],
    ),
    "mf-04-whole-crate-alias": (
        (
            "pub struct L { v:bool }\n"
            "pub struct R { v:i32 }\n"
            "extern crate self as api_name;\n"
            "pub mod local{pub(crate) type Picked=super::L;}\n"
            "use ::api_name as binding;\n"
            "pub fn read_dummy(x:&binding::local::Picked)->i32{x.v}\n"
        ),
        [
            ("unused.field", 2, 16),
        ],
    ),
    "mf-05-extern-crate-self-in-a-block": (
        (
            "pub struct L { v:bool }\n"
            "pub struct R { v:i32 }\n"
            "pub mod local{pub(crate) type Picked=super::L;}\n"
            "pub fn read_dummy(){extern crate self as binding; let _=|x:&binding::local::Picked|->i"
            "32{x.v};}\n"
        ),
        [
            ("unused.field", 2, 16),
        ],
    ),
    "mf-06-relative-self-own-alias": (
        (
            "pub struct L { v:bool }\n"
            "pub struct R { v:i32 }\n"
            "pub mod local{pub(crate) type Picked=super::L;}\n"
            "extern crate self as own;\n"
            "use self::own as binding;\n"
            "pub fn read_dummy(x:&binding::local::Picked)->i32{x.v}\n"
        ),
        [
            ("unused.field", 2, 16),
        ],
    ),
}


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_R1_OUT_OF_LINE_MODULE_CASES.values()),
    ids=list(_R1_OUT_OF_LINE_MODULE_CASES),
)
def test_an_out_of_line_module_file_is_read_as_its_own_crate_root(
    source: str, expected: list[Diagnostic]
) -> None:
    """Record the known R1 limit for a file an out-of-line `mod` declares.

    Each file is analysed as its own crate root, so `extern crate self as api_name;` in
    `part.rs` makes `::api_name::...` start at that file instead of the real crate root and
    the field the real crate root's `local::Picked` aliases is reported unread. A crate root
    (`lib.rs` holding `extern crate self as api_name; pub mod part; pub mod
    local{pub(crate) type Picked=crate::part::R;}`) compiles these files and rustc reports
    the unread field at `part.rs:1:16`; the assertions below record that known limit, not
    the expected behavior. The rows are the advance check's `MF-1`...`MF-6` fixtures.
    """
    assert _diagnostics(source) == expected


_GLOB_CONTAINER_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "gc-01-explicit-alias-beside-glob": (
        (
            "mod portal { pub(super) use super::other as run_task; use super::*; }\n"
            "fn run_task() {}\n"
            "fn other() {}\n"
            "pub fn entry() { crate::portal::run_task() }\n"
        ),
        [
            ("unused.function", 2, 4),
        ],
    ),
    "gc-02-explicit-item-import-beside-glob": (
        (
            "mod portal { mod live { pub(crate) fn run_task() {} } pub(super) use live::run_task; u"
            "se super::*; }\n"
            "fn run_task() {}\n"
            "pub fn entry() { crate::portal::run_task() }\n"
        ),
        [
            ("unused.function", 2, 4),
        ],
    ),
    "gc-03-grouped-explicit-alias-beside-glob": (
        (
            "mod portal { pub(super) use super::{other as run_task}; use super::*; }\n"
            "fn run_task() {}\n"
            "fn other() {}\n"
            "pub fn entry() { crate::portal::run_task() }\n"
        ),
        [
            ("unused.function", 2, 4),
        ],
    ),
    "gc-04-explicit-alias-in-a-submodule": (
        (
            "fn work() {}\n"
            "mod z {pub(crate) fn alt(){}} mod port {pub(crate) use crate::z::alt as work; mod extr"
            "a{} use self::extra::*;} pub fn entry(){crate::port::work()}\n"
        ),
        [
            ("unused.function", 1, 4),
        ],
    ),
    "gc-05-explicit-alias-with-a-target-homonym": (
        (
            "fn work() {}\n"
            "mod port {mod z {pub(crate) fn alt(){}} mod spare{fn work(){}} pub(crate) use self::z:"
            ":alt as work; use self::spare::*;} pub fn entry(){crate::port::work()}\n"
        ),
        [
            ("unused.function", 1, 4),
            ("unused.function", 2, 54),
        ],
    ),
    "gc-06-private-target-item": (
        (
            "fn run_task() {}\n"
            "mod portal { use super::*; mod live { fn run_task() {} pub(super) fn other() {} } use "
            "live::*; pub fn go() { other(); self::run_task() } }\n"
            "pub fn entry() { portal::go() }\n"
        ),
        [
            ("unused.function", 2, 42),
        ],
    ),
    "gc-07-private-target-through-a-glob-chain": (
        (
            "fn run_task() {}\n"
            "mod mid { use super::*; pub(super) mod portal { use super::*; use live::*; mod live { "
            "fn run_task() {} } pub(crate) fn go() { self::run_task() } } }\n"
            "pub fn entry() { mid::portal::go() }\n"
        ),
        [],
    ),
    "gc-08-private-target-behind-an-import-chain": (
        (
            "fn run_task() {}\n"
            "mod portal { mod inner { pub(crate) use crate::*; } use inner as m; use m::*; mod live"
            " { fn run_task() {} } use live::*; pub(crate) fn go() { self::run_task() } }\n"
            "pub fn entry() { portal::go() }\n"
        ),
        [],
    ),
    "gc-09-private-target-behind-a-glob-chain": (
        (
            "fn run_task() {}\n"
            "mod portal { mod inner { pub(crate) use crate::*; } use inner::*; mod live { fn run_ta"
            "sk() {} } use live::*; pub(crate) fn go() { self::run_task() } }\n"
            "pub fn entry() { portal::go() }\n"
        ),
        [],
    ),
    "gc-10-re-exported-target-through-two-globs": (
        (
            "mod portal { pub(super) mod mid { pub(crate) mod live { pub(crate) fn run_task() {} } "
            "pub(crate) use live::*; } pub(super) use mid::*; }\n"
            "fn run_task() {}\n"
            "pub fn entry() { crate::portal::run_task() }\n"
        ),
        [],
    ),
    "gc-11-target-re-exports-the-name": (
        (
            "fn run_task() {}\n"
            "mod mid { pub(crate) use super::run_task; pub(super) mod portal { use super::*; use li"
            "ve::*; mod live { fn run_task() {} } pub(crate) fn go() { self::run_task() } } }\n"
            "pub fn entry() { mid::portal::go() }\n"
        ),
        [],
    ),
    "gc-12-glob-written-before-the-explicit-alias": (
        (
            "mod portal{use super::*; pub(super) use super::other as run_task;}\n"
            "fn run_task() {}\n"
            "fn other() {}\n"
            "pub fn entry(){crate::portal::run_task()}\n"
        ),
        [
            ("unused.function", 2, 4),
        ],
    ),
    "gc-13-block-explicit-alias-beside-a-module-glob": (
        (
            "fn run_task() {}\n"
            "fn other() {}\n"
            "mod portal{use super::*; pub(crate) fn go(){use super::other as run_task; let _=run_ta"
            "sk; self::run_task();}}\n"
            "pub fn entry(){portal::go()}\n"
        ),
        [],
    ),
    "gc-14-disabled-explicit-alias-beside-a-glob": (
        (
            "mod portal{#[cfg(any())] pub(super) use super::other as run_task; pub(crate) use super"
            "::*;}\n"
            "fn run_task() {}\n"
            "pub fn other() {}\n"
            "pub fn entry(){crate::portal::run_task()}\n"
        ),
        [],
    ),
    "gc-15-explicit-type-import-beside-a-glob": (
        (
            "struct L { v:bool }\n"
            "struct R { v:i32 }\n"
            "mod portal{pub(crate) use crate::R as Pick; use crate::*;}\n"
            "fn helper() {}\n"
            "pub fn run(x:&portal::Pick)->i32{x.v}\n"
        ),
        [
            ("unused.field", 1, 12),
            ("unused.function", 4, 4),
        ],
    ),
    "gc-16-pub-crate-glob-target": (
        (
            "fn run_task() {}\n"
            "mod portal{pub(crate) mod live{pub(crate) fn run_task(){}} pub(crate) use live::*;}\n"
            "pub fn entry(){crate::portal::run_task()}\n"
        ),
        [
            ("unused.function", 1, 4),
        ],
    ),
    "gc-17-pub-super-glob-target": (
        (
            "mod outer{pub(super) fn run_task(){}}\n"
            "fn run_task() {}\n"
            "mod portal{pub(super) use crate::outer::*;}\n"
            "pub fn entry(){crate::portal::run_task()}\n"
        ),
        [
            ("unused.function", 2, 4),
        ],
    ),
    "gc-18-importer-inside-the-glob-target": (
        (
            "fn run_task() {}\n"
            "mod outer{fn run_task(){} pub(crate) mod portal{use super::*; pub(crate) fn go(){self:"
            ":run_task()}}}\n"
            "pub fn entry(){outer::portal::go()}\n"
        ),
        [
            ("unused.function", 1, 4),
        ],
    ),
    "gc-19-two-level-glob-chain": (
        (
            "fn run_task() {}\n"
            "mod a{pub(crate) mod b{pub(crate) mod c{pub(crate) fn run_task(){}} pub(crate) use c::"
            "*;} pub(crate) use b::*;}\n"
            "pub fn entry(){crate::a::run_task()}\n"
        ),
        [],
    ),
}


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_GLOB_CONTAINER_CASES.values()),
    ids=list(_GLOB_CONTAINER_CASES),
)
def test_an_explicit_import_or_a_visible_glob_target_answers_a_terminal(
    source: str, expected: list[Diagnostic]
) -> None:
    """A container answers a terminal through an explicit import or a visible glob target.

    An explicit import of the name in the container answers ahead of its globs, so the name
    stays confined to that item list; a container without an active glob keeps the name
    itself. A glob re-exports only the target declarations it can import - those carrying a
    visibility modifier, or every item when the importing container sits inside the target -
    so only those targets confine the name. A container whose globs all leave the file
    imports no in-file declaration and keeps the name, while an unconfirmed target (a glob
    chain, a target that re-exports the name, an out-of-line module) keeps the name reachable
    across the whole file.

    `gc-07`...`gc-11` and `gc-19` are approved conservative rows: rustc reports the single
    function at `2:90`, `2:93`, `2:81`, `2:4`, `2:108` and `1:4`, which needs following a
    glob chain or a target re-export, and this rule follows neither. Every other row states
    rustc's own coordinate, except `gc-15`, where rustc marks the whole struct dead at `1:8`
    because nothing constructs it while this rule reports its unread field at `1:12`.
    """
    assert _diagnostics(source) == expected


_ABSOLUTE_GLOB_CASES: dict[str, tuple[str, list[Diagnostic]]] = {
    "ag-01-absolute-own-submodule-glob": (
        (
            "extern crate self as home;\n"
            "mod src {pub(crate) fn work(){}} mod port{pub(crate) use ::home::src::*;} fn work(){} "
            "pub fn entry(){crate::port::work()}\n"
        ),
        [
            ("unused.function", 2, 78),
        ],
    ),
    "ag-02-absolute-own-beside-a-local-module": (
        (
            "extern crate self as home;\n"
            "mod src {pub(crate) fn work(){}} mod port{mod home{} pub(crate) use ::home::src::*;} f"
            "n work(){} pub fn entry(){crate::port::work()}\n"
        ),
        [
            ("unused.function", 2, 89),
        ],
    ),
    "ag-03-absolute-own-grouped-glob": (
        (
            "extern crate self as home;\n"
            "mod src {pub(crate) fn work(){}} mod port{pub(crate) use ::{home::src::*};} fn work(){"
            "} pub fn entry(){crate::port::work()}\n"
        ),
        [
            ("unused.function", 2, 80),
        ],
    ),
    "ag-04-absolute-external-glob": (
        (
            "mod port {mod api{fn work(){}} pub(crate) use ::api::*;} pub fn entry(){crate::port::w"
            "ork()}\n"
        ),
        [
            ("unused.function", 1, 22),
        ],
    ),
    "ag-05-absolute-external-grouped-glob": (
        (
            "mod port {mod api{fn work(){}} pub(crate) use ::{api::*};} pub fn entry(){crate::port:"
            ":work()}\n"
        ),
        [
            ("unused.function", 1, 22),
        ],
    ),
    "ag-06-external-glob-beside-a-root-homonym": (
        (
            "mod live { pub(crate) fn run_task() {} }\n"
            "mod portal { pub(super) use ::live::*; }\n"
            "fn run_task() {}\n"
            "pub fn entry() { crate::portal::run_task() }\n"
        ),
        [
            ("unused.function", 3, 4),
        ],
    ),
    "ag-07-external-glob-without-a-declared-name": (
        (
            "mod live { pub(crate) fn other() {} }\n"
            "mod portal { pub(super) use ::live::*; }\n"
            "fn run_task() {}\n"
            "pub fn entry() { crate::portal::run_task() }\n"
        ),
        [
            ("unused.function", 3, 4),
        ],
    ),
    "ag-08-external-glob-beside-a-container-homonym": (
        (
            "mod portal { mod live { pub(crate) fn run_task() {} } pub(super) use ::live::*; }\n"
            "fn run_task() {}\n"
            "pub fn entry() { crate::portal::run_task() }\n"
        ),
        [
            ("unused.function", 2, 4),
        ],
    ),
    "ag-09-external-glob-beside-a-confirmed-glob": (
        (
            "mod portal { mod live { pub(crate) fn run_task() {} } pub(super) use ::live::*; mod in"
            "ner { pub(crate) use crate::*; } pub(super) use inner::*; }\n"
            "fn run_task() {}\n"
            "pub fn entry() { crate::portal::run_task() }\n"
        ),
        [],
    ),
    "ag-10-absolute-own-scoped-list-glob": (
        (
            "extern crate self as home;\n"
            "mod src{pub(crate) fn work(){}}\n"
            "mod port{pub(crate) use ::home::{src::*};}\n"
            "fn work() {}\n"
            "pub fn entry(){crate::port::work()}\n"
        ),
        [
            ("unused.function", 4, 4),
        ],
    ),
    "ag-11-absolute-own-whole-crate-glob": (
        (
            "extern crate self as home;\n"
            "mod src{pub(crate) fn work(){}}\n"
            "mod port{pub(crate) use ::home::*;}\n"
            "fn work() {}\n"
            "pub fn entry(){crate::port::work()}\n"
        ),
        [],
    ),
    "ag-12-external-grouped-glob-beside-a-root-module": (
        (
            "mod live{pub fn run_task(){}}\n"
            "mod portal{pub(super) use ::{live::*};}\n"
            "fn run_task() {}\n"
            "pub fn entry(){crate::portal::run_task()}\n"
        ),
        [
            ("unused.function", 3, 4),
        ],
    ),
    "ag-13-external-glob-beside-a-container-module": (
        (
            "mod portal{mod live{pub(crate) fn other(){}} pub(super) use ::live::*;}\n"
            "fn run_task() {}\n"
            "pub fn entry(){crate::portal::run_task()}\n"
        ),
        [
            ("unused.function", 2, 4),
        ],
    ),
}


@pytest.mark.parametrize(
    ("source", "expected"),
    list(_ABSOLUTE_GLOB_CASES.values()),
    ids=list(_ABSOLUTE_GLOB_CASES),
)
def test_an_absolute_glob_keeps_its_root_and_confines_an_external_terminal(
    source: str, expected: list[Diagnostic]
) -> None:
    """An absolute glob keeps its leading `::`, and an external one confines the terminal.

    An expanded module identity drops the leading `::`, so the glob item's own absolute
    marker decides the root: `::home::src::*`, `::home::{src::*}` and `::{home::src::*}`
    name this crate's `src` through `extern crate self as home`, while `::vendor::*` leaves
    the file even when a module of that name is visible. A container whose globs all leave
    the file re-exports no in-file declaration, so its terminal stays confined to the
    container; a confirmed target that declares the name confines it to that target; and a
    confirmed target that declares nothing leaves it reachable across the file.

    `ag-06`...`ag-09`, `ag-12` and `ag-13` also carry a same-named `pub` or `pub(crate)`
    local function that rustc reports at `1:26`, `1:26`, `1:39`, `1:39`, `1:17` and `1:35`,
    and `ag-11` carries a `pub(crate) src::work` that rustc reports at `2:23`; the export
    heuristic keeps those alive, so only the remaining coordinates follow rustc.
    """
    assert _diagnostics(source) == expected
