"""Rust grammar integration through the public analysis and CLI seams."""

import subprocess
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest
from tree_sitter import Node

from pluvy.cli import main
from pluvy.diagnostics import Finding, Report
from pluvy.engine import check
from pluvy.languages.rust.imports import UseEntry
from pluvy.languages.rust.plugin import RustLanguage
from pluvy.languages.rust.syntax import RustMetrics
from pluvy.languages.rust.test_syntax import RustTestSyntax
from pluvy.metrics.contracts import Metrics
from pluvy.metrics.measure import _code_lines, _measure
from pluvy.parsing.treesitter import walk
from pluvy.plugins.builtins import builtin_deletion_gate, builtin_registry
from pluvy.policy.models import (
    Boundary,
    Checkers,
    DispatchOptions,
    FunctionSizeOptions,
    ImportOptions,
    ObjectModelOptions,
    Policy,
)
from pluvy.source import Language, Source

_TYPE_RULES = ("type.broad", "type.assertion", "type.suppression")
_RUST_PARSER = RustLanguage().parser


type UseExpansion = tuple[UseEntry, ...]


def _check(
    content: str, policy: Policy | None = None, path: str = "Example.rs"
) -> tuple[Finding, ...]:
    return check(
        Source(path, content.encode(), Language.RUST),
        policy if policy is not None else Policy(),
    )


def _rules(content: str, policy: Policy, rule: str, path: str = "Example.rs") -> list[Finding]:
    return [f for f in _check(content, policy, path) if f.rule == rule]


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(("git", "-C", str(root), *arguments), check=True, capture_output=True)


@pytest.mark.parametrize(
    ("declaration", "rule"),
    [
        ("use std::any::Any;\nfn erased(value: Box<dyn Any>) {}", "type.broad"),
        ("fn erased(value: Box<dyn std::any::Any>) {}", "type.broad"),
        ("fn erased(value: &(dyn core::any::Any + Send)) {}", "type.broad"),
        ("fn erased(value: serde_json::Value) {}", "type.broad"),
        ("use serde_json::Value;\nfn erased(value: Value) {}", "type.broad"),
        ("use serde_json::Value as Json;\nfn erased(value: Json) {}", "type.broad"),
        ("use serde_json::Value;\nfn erased(value: Option<Value>) {}", "type.broad"),
        ("fn erased(value: ::serde_json::Value) {}", "type.broad"),
        ("fn cast(count: usize) { let raw = count as *const u8; }", "type.assertion"),
        ("fn cast(count: usize) { let raw = count as *mut u8; }", "type.assertion"),
        (
            "fn cast(bits: u32) -> f32 { unsafe { std::mem::transmute::<u32, f32>(bits) } }",
            "type.assertion",
        ),
        (
            "use std::mem::transmute;\nfn cast(bits: u32) -> f32 { unsafe { transmute(bits) } }",
            "type.assertion",
        ),
        (
            "fn cast(bits: &u32) -> i32 { unsafe { core::mem::transmute_copy(bits) } }",
            "type.assertion",
        ),
        ("#[allow(dead_code)]\nfn run() {}", "type.suppression"),
        ("#[allow(clippy::all)]\nfn run() {}", "type.suppression"),
        ("#[expect(unused)]\nfn run() {}", "type.suppression"),
        ("#![allow(unused)]\nfn run() {}", "type.suppression"),
        ("#[cfg_attr(test, allow(unused))]\nfn run() {}", "type.suppression"),
        ("// noqa\nfn run() {}", "type.suppression"),
    ],
)
def test_rust_type_and_suppression_diagnostics(declaration: str, rule: str) -> None:
    assert len(_rules(declaration, Policy(), rule)) == 1


@pytest.mark.parametrize(
    "content",
    [
        "fn shaped(value: Box<dyn std::fmt::Display>) {}",
        "fn failed() -> Result<(), Box<dyn std::error::Error>> { Ok(()) }",
        "fn grouped(value: std::collections::HashMap<String, i32>) {}",
        "struct Value { n: i32 }\nfn erased(value: Value) {}",
        "use serde_json::*;\nfn erased(value: Value) {}",
        "fn cast(count: i64) -> usize { count as usize }",
        "fn cast(count: i64) -> f64 { count as f64 }",
        "fn transmute(bits: u32) -> f32 { 0.0 }\nfn cast(bits: u32) { let _ = transmute(bits); }",
        "use std::mem::transmute;\nfn run() {}",
        "#[derive(Debug)]\nstruct S;",
        "#[deny(unused)]\nfn run() {}",
        "// rationale\nfn run() {}",
    ],
)
def test_rust_concrete_contracts_remain_clean(content: str) -> None:
    assert [f for f in _check(content) if f.rule in _TYPE_RULES] == []


def test_rust_lexical_reads_preserve_field_owners_and_parameter_scopes() -> None:
    findings = _check("""
struct Point { x: i64, written: i64 }
impl Point {
    fn new(x: i64) -> Self { Self { x, written: 0 } }
    fn read(&self, ignored: i32) -> i64 { self.x }
    fn dead(&self, value: i64) -> i64 { value }
}
struct Other { x: i64 }
fn main() { let point = Point::new(1); println!("{}", point.read(1)); }
""")
    assert {(f.rule, f.line) for f in findings} == {
        ("unused.field", 2),
        ("unused.parameter", 5),
        ("unused.function", 6),
        ("unused.field", 8),
    }


def test_rust_closure_parameters_and_explicit_discards() -> None:
    findings = _check("""
fn main() {
    let first = |a: i32, b: i32| -> i32 { a + b };
    let second = |ignored| 1;
    let _ = first(1, 2);
    second(1);
}
""")
    assert {(f.rule, f.line, f.severity) for f in findings} == {
        ("unused.parameter", 4, "error"),
        ("unused.return", 5, "warning"),
        ("unused.return", 6, "warning"),
    }


def test_rust_underscore_names_and_external_contracts_are_not_dead() -> None:
    content = """
fn _internal() {}
fn keep(_unused: i32) {}
pub fn exported() {}
pub(crate) fn crate_wide() {}
trait Shape { fn area(&self) -> f64; fn name(&self) -> String { String::from("shape") } }
struct Square;
impl Shape for Square { fn area(&self) -> f64 { 1.0 } }
impl Square { fn used(&self) {} }
fn main() {
    keep(1);
    let square = Square;
    square.used();
    let _area = square.area();
    let shape: &dyn Shape = &square;
    let _name = shape.name();
}
#[test]
fn checked() {}
"""
    assert _check(content) == ()


@pytest.mark.parametrize(
    "content",
    [
        (
            'fn main() { let p = Point { x: 1 }; println!("{}", p.sum()); }\n'
            "struct Point { x: i64 }\n"
            "impl Point { fn sum(&self) -> i64 { self.x } }\n"
        ),
        (
            "struct Point { x: i64, y: i64 }\n"
            'fn show(p: &Point) { let Point { x, y } = *p; println!("{}", x + y); }\n'
        ),
        "#[derive(Debug, Clone)]\nstruct Point { x: i64, y: i64 }\n",
        "fn main() { let f = |x| x + 1; assert_eq!(f(1), 2); }\n",
        "fn main() { let mut count = 0; let mut inc = || count += 1; inc(); }",
        (
            "struct Config { debug: bool, name: String }\n"
            'fn run(c: &Config) -> String { format!("{} {}", c.name, c.debug) }\n'
        ),
    ],
)
def test_rust_resolved_uses_inside_macros_and_patterns(content: str) -> None:
    assert not [f for f in _check(content) if f.rule == "unused.field"]


def test_rust_inherent_private_method_without_reads_is_reported() -> None:
    findings = _check("struct S;\nimpl S { fn helper(&self) {} }\n")
    assert [(f.rule, f.line, f.column) for f in findings] == [("unused.function", 2, 13)]


@pytest.mark.parametrize(
    ("declarations", "selection"),
    [
        ("", 'fn select(language: &str) -> bool { language == "rust" }'),
        (
            "#[derive(PartialEq)]\nenum Lang { PYTHON, RUST }\nstruct Holder { language: Lang }\n",
            "impl Holder { fn select(&self) -> bool { self.language == Lang::RUST } }",
        ),
        (
            "#[derive(PartialEq)]\nenum Lang { PYTHON, RUST }\nstruct Holder { language: Lang }\n",
            "impl Holder { fn select(&self) -> i32 { "
            "match self.language { Lang::PYTHON => 1, Lang::RUST => 2 } } }",
        ),
    ],
)
def test_rust_mirrored_identity_comparisons_are_dispatch(declarations: str, selection: str) -> None:
    content = declarations + selection + "\n"
    assert _rules(content, Policy(), "architecture.dispatch"), content


@pytest.mark.parametrize("expression", ["count == 3", 'name == "rust"', "self.kind == Kind::Plain"])
def test_rust_other_comparisons_are_not_dispatch(expression: str) -> None:
    content = "fn select(name: &str, count: i32) -> bool { " + expression + " }"
    assert _rules(content, Policy(), "architecture.dispatch") == []


@pytest.mark.parametrize(
    "selection",
    [
        'fn select(provider: &str) -> bool { provider == "github" }',
        'fn select() -> bool { kind::provider == "github" }',
        "fn select(provider: &str) -> i32 { match provider { _ => 1 } }",
    ],
)
def test_rust_configured_selectors_detect_identity_dispatch(selection: str) -> None:
    policy = Policy(
        checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("provider",)))
    )
    content = selection + "\n"
    assert _rules(content, Policy(), "architecture.dispatch") == []
    assert _rules(content, policy, "architecture.dispatch")


def test_rust_configured_selectors_replace_the_default_identities() -> None:
    content = 'fn select(language: &str) -> bool { language == "rust" }\n'
    policy = Policy(
        checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("provider",)))
    )
    assert _rules(content, Policy(), "architecture.dispatch")
    assert _rules(content, policy, "architecture.dispatch") == []


@pytest.mark.parametrize(
    "selection",
    [
        'fn select(language: &str) -> bool { (language) == "rust" }',
        'fn select(language: &str) -> bool { language == ("rust") }',
        'fn select(language: &str) -> bool { (language) == ("rust") }',
        "fn select(language: &str) -> i32 { match (language) { _ => 1 } }",
    ],
)
def test_rust_parenthesized_operands_are_unwrapped(selection: str) -> None:
    findings = _rules(selection + "\n", Policy(), "architecture.dispatch")
    assert [finding.rule for finding in findings] == ["architecture.dispatch"]


@pytest.mark.parametrize(
    "selection",
    [
        'fn select(provider: &str) -> bool { provider == ("local") }',
        'fn select(provider: &str) -> bool { (provider) == "local" }',
        'fn select(provider: &str) -> bool { ("local") == provider }',
        'fn select(provider: &str) -> bool { (("local")) == provider }',
        'fn select(provider: &str) -> bool { provider == (r"local") }',
        "fn select(provider: &str) -> bool { provider == (Lang::RUST) }",
        'fn select(provider: &str) -> bool { provider == (\n // default\n "local"\n) }',
        'fn select(provider: &str) -> bool { (\n // selected\n provider\n) == "local" }',
    ],
)
def test_rust_parenthesized_identity_comparisons_are_dispatch(selection: str) -> None:
    policy = Policy(
        checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("provider",)))
    )
    content = selection + "\n"
    assert _rules(content, Policy(), "architecture.dispatch") == []
    assert len(_rules(content, policy, "architecture.dispatch")) == 1


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ('fn check(language: &str) { assert(language == "rust"); }', 0),
        ('fn check(language: &str) { check(language == "rust"); }', 1),
        ('fn check(language: &str) { expect(language == "rust"); }', 1),
    ],
)
def test_rust_assertion_prefixed_function_calls(content: str, expected: int) -> None:
    assert len(_rules(content + "\n", Policy(), "architecture.dispatch")) == expected


@pytest.mark.parametrize(
    "target", ["vendor::api::Client", "vendor::api", "vendor::*", "vendor::api::*"]
)
def test_rust_imports_enforce_architecture_boundaries(target: str) -> None:
    boundary = Boundary(name="restricted", sources=("*.rs",), forbidden_imports=("vendor::*",))
    policy = Policy(checkers=Checkers(architecture_import=ImportOptions(boundaries=(boundary,))))
    findings = _rules(f"use {target};\n", policy, "architecture.import")
    assert [(f.line, f.column) for f in findings] == [(1, 1)]
    assert findings[0].message.endswith(f"forbidden dependency {target}")


def test_rust_use_lists_expand_in_place() -> None:
    boundary = Boundary(name="restricted", sources=("*.rs",), forbidden_imports=("vendor::*",))
    policy = Policy(checkers=Checkers(architecture_import=ImportOptions(boundaries=(boundary,))))
    content = "use vendor::{alpha, beta::Gamma};\nuse std::fmt::{self, Display};\n"
    findings = _rules(content, policy, "architecture.import")
    assert [f.message.rsplit(" ", 1)[-1] for f in findings] == [
        "vendor::alpha",
        "vendor::beta::Gamma",
    ]
    assert [(f.line, f.column) for f in findings] == [(1, 1), (1, 1)]


def test_rust_module_functions_follow_the_object_model_policy() -> None:
    content = (
        "fn helper() {}\nfn _internal() {}\npub fn public() {}\nstruct S;\n"
        "impl S { fn m(&self) {} }\n"
    )
    policy = Policy(
        checkers=Checkers(architecture_object_model=ObjectModelOptions(paths=("*.rs",)))
    )
    findings = _rules(content, policy, "architecture.object_model")
    assert [(f.line, f.column) for f in findings] == [(1, 1), (3, 1)]


@pytest.mark.parametrize(
    ("content", "options", "rule", "actual"),
    [
        (
            "fn f(a: i32, b: i32, c: i32) {}",
            FunctionSizeOptions(parameters=2),
            "size.parameters",
            3,
        ),
        (
            "struct S;\nimpl S { fn f(&self, a: i32, b: i32) {} }",
            FunctionSizeOptions(parameters=1),
            "size.parameters",
            2,
        ),
        (
            "fn f() { let g = |a: i32, b: i32, c: i32| a; }",
            FunctionSizeOptions(parameters=2),
            "size.parameters",
            3,
        ),
        (
            "fn f((a, b): (i32, i32), c: i32) {}",
            FunctionSizeOptions(parameters=1),
            "size.parameters",
            2,
        ),
        (
            "fn f(x: i32) -> i32 { let a = 1; let b = 2; a + b }",
            FunctionSizeOptions(statements=1),
            "size.statements",
            2,
        ),
        (
            "fn f(x: i32) { let a = 1; let b = 2; }",
            FunctionSizeOptions(statements=2),
            "size.statements",
            0,
        ),
        (
            "fn f() -> i32 { let a = unsafe { 1 + 2 }; let b = a; b }",
            FunctionSizeOptions(statements=1),
            "size.statements",
            2,
        ),
        (
            "fn f(o: Option<i32>) -> i32 { match o { Some(v) => v, None => 0 } }",
            FunctionSizeOptions(complexity=2),
            "size.complexity",
            3,
        ),
        (
            "fn f(r: Result<i32, ()>) -> Result<i32, ()> { Ok(r? + 1) }",
            FunctionSizeOptions(complexity=1),
            "size.complexity",
            2,
        ),
        (
            "fn f(a: bool, b: bool) -> bool { a && b }",
            FunctionSizeOptions(complexity=1),
            "size.complexity",
            2,
        ),
        ("fn f() { loop { break; } }", FunctionSizeOptions(complexity=1), "size.complexity", 2),
    ],
)
def test_rust_function_metrics(
    content: str, options: FunctionSizeOptions, rule: str, actual: int
) -> None:
    findings = _rules(content, Policy(checkers=Checkers(function_size=options)), rule)
    if actual == 0:
        assert findings == []
    else:
        assert len(findings) == 1
        assert f"is {actual};" in findings[0].message


def test_rust_nested_closure_has_independent_complexity() -> None:
    content = "fn run() { let f = |x: i32| if x > 0 { 1 } else { 0 }; }"
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(complexity=1)))
    findings = _rules(content, policy, "size.complexity")
    assert [(f.line, f.column) for f in findings] == [(1, content.index("|x") + 1)]


def test_rust_comments_do_not_count_as_function_lines() -> None:
    content = "fn run() {\n// rationale\n/* longer\ncomment */\n}\n"
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(lines=2)))
    assert not [f for f in _check(content, policy) if f.rule.startswith("size.")]


@pytest.mark.parametrize(
    "body",
    [
        "assert_eq!(value, value);",
        "assert!(true);",
        "debug_assert!(true);",
        'assert_eq!(value, value, "same");',
        'assert_eq!("a", "a");',
        'assert!(true, "{}", 1);',
        'assert_eq!(concatenated, concatenated, "{}", 1);',
    ],
)
def test_rust_mirrored_assertions_are_tautologies(body: str) -> None:
    content = "#[test]\nfn checks() { let value = 1; let concatenated = 2; " + body + " }"
    findings = _rules(content, Policy(), "test.tautology", path="tests/sample.rs")
    assert len(findings) == 1
    assert "Assertion in checks cannot fail" in findings[0].message


@pytest.mark.parametrize(
    "body",
    [
        'assert_eq!(value == "a", value == "b");',
        "assert_ne!(compute(1, 2), compute(1, 2));",
        'assert_ne!("a", "a");',
        "assert_eq!(first, second);",
    ],
)
def test_rust_failable_assertions_are_not_tautologies(body: str) -> None:
    content = (
        '#[test]\nfn checks() { let value = "a"; let (first, second) = (1, 2); ' + body + " }\n"
        "fn compute(a: i32, b: i32) -> i32 { a + b }\n"
    )
    findings = _check(content, path="tests/sample.rs")
    assert not [f for f in findings if f.rule in {"test.tautology", "test.vacuous"}]


def test_rust_assertion_operands_compare_raw_bytes() -> None:
    content = '#[test]\nfn checks() { assert_eq!("文", "文"); assert_eq!("文", "字"); }\n'
    findings = _rules(content, Policy(), "test.tautology", "tests/s.rs")
    assert [(f.line, f.column) for f in findings] == [(2, 15)]


@pytest.mark.parametrize("body", ["let value = 1;", 'println!("done");', "dbg!(1);"])
def test_rust_tests_without_assertions_are_vacuous(body: str) -> None:
    findings = _rules(
        "#[test]\nfn checks() { " + body + " }", Policy(), "test.vacuous", path="tests/sample.rs"
    )
    assert [(f.line, f.column, f.severity) for f in findings] == [(2, 1, "error")]


@pytest.mark.parametrize(
    "declaration",
    [
        "#[test]\nfn checks() { assert_eq!(1 + 1, 2); }",
        "#[test]\nfn checks() { let value = compute(); }\nfn compute() -> i32 { 1 }",
        (
            "#[test]\nfn checks() { if ready() { work(); } }\n"
            "fn ready() -> bool { true }\nfn work() {}"
        ),
        "#[test]\n#[should_panic]\nfn checks() { boom(); }\nfn boom() {}",
        "#[tokio::test]\nasync fn checks() { assert!(ready()); }\nfn ready() -> bool { true }",
    ],
)
def test_rust_meaningful_tests_remain_clean(declaration: str) -> None:
    assert _rules(declaration, Policy(), "test.vacuous", path="tests/sample.rs") == []
    assert _rules(declaration, Policy(), "test.tautology", path="tests/sample.rs") == []


def test_rust_inline_tests_outside_test_paths_are_not_candidates() -> None:
    findings = _check("#[test]\nfn checks() { assert!(true); }", path="src/lib.rs")
    assert not [f for f in findings if f.rule.startswith("test.")]


def test_rust_guarded_field_projections_share_one_region() -> None:
    content = """
struct Source { a: Option<i32>, b: Option<i32>, c: Option<i32> }
struct Target { a: Option<i32>, b: Option<i32>, c: Option<i32> }
fn project(source: &Source) -> Target {
    let mut target = Target { a: None, b: None, c: None };
    if source.a != None { target.a = source.a; }
    if source.b != None { target.b = source.b; }
    if source.c != None { target.c = source.c; }
    target
}
"""
    findings = _rules(content, Policy(), "structure.guarded_projection")
    assert [(f.line, f.column) for f in findings] == [(6, 5)]
    assert "3 guarded field projections from source into target" in findings[0].message


def test_rust_two_projections_and_non_empty_branches_are_not_reported() -> None:
    content = """
struct Source { a: Option<i32>, b: Option<i32>, c: Option<i32> }
struct Target { a: Option<i32>, b: Option<i32>, c: Option<i32> }
fn project(source: &Source) -> Target {
    let mut target = Target { a: None, b: None, c: None };
    if source.a != None { target.a = source.a; }
    if source.b != None { target.b = source.b; }
    if source.c != None { target.c = source.c; } else { target.c = Some(1); }
    target
}
"""
    assert _rules(content, Policy(), "structure.guarded_projection") == []


def test_rust_third_party_result_requires_ingress_conversion() -> None:
    policy = Policy(third_party_modules=("vendor_api::Client",))
    content = "use vendor_api::Client;\npub fn run() -> String { Client::fetch() }"
    findings = _rules(content, policy, "type.boundary")
    assert [(f.line, f.column) for f in findings] == [(2, 26)]
    assert "Convert the third-party result" in findings[0].message


@pytest.mark.parametrize(
    "body",
    [
        "Client::fetch().to_string().len()",
        "String::from_utf8(Client::fetch()).unwrap().len()",
    ],
)
def test_rust_explicit_ingress_conversion(body: str) -> None:
    policy = Policy(third_party_modules=("vendor_api::Client",))
    content = "use vendor_api::Client;\nfn run() -> usize { " + body + " }"
    assert _rules(content, policy, "type.boundary") == []


def test_rust_bound_third_party_results_report_at_their_unconverted_use() -> None:
    policy = Policy(third_party_modules=("vendor_api::Client",))
    content = (
        "use vendor_api::Client;\n"
        "fn store<T>(_value: T) {}\n"
        "pub fn run() -> Result<String, std::io::Error> { "
        "let value = Client::fetch()?; store(&value); Ok(value) }"
    )
    assert [(f.line, f.column) for f in _rules(content, policy, "type.boundary")] == [(3, 54)]


_ENCODING_POLICY = Policy.model_validate_json(
    '{"checkers": {"type.broad": {"encoding": {"outputs": '
    '[{"call": "vendor::publish", "arguments": [1]}]}}}}'
)
_ENCODING_PREAMBLE = (
    "use std::io::Write;\n"
    "struct User; struct Envelope { body: String } struct Obj { path: String }\n"
    "fn send(_value: String) {}\n"
    "pub fn run(user: &User, path: &str, encoded: &str)"
    " -> Result<(), Box<dyn std::error::Error>> { "
)


def _encoding(body: str) -> list[Finding]:
    return _rules(_ENCODING_PREAMBLE + body + " Ok(()) }\n", _ENCODING_POLICY, "type.broad")


@pytest.mark.parametrize(
    "body",
    [
        'let payload = serde_json::to_string(&user)?; println!("{}", payload);',
        'let payload = serde_json::to_string(&user)?; eprintln!("{}", payload);',
        'let payload = serde_json::to_string(&user)?; println!("{payload}");',
        "let bytes = serde_json::to_vec(&user)?; std::io::stdout().write_all(&bytes)?;",
        "let bytes = serde_json::to_vec(&user)?; std::io::stderr().lock().write_all(&bytes)?;",
        "let bytes = serde_json::to_vec(&user)?; std::fs::write(path, &bytes)?;",
        "let bytes = serde_json::to_vec(&user)?; std::fs::File::create(path)?.write_all(&bytes)?;",
        "let bytes = serde_json::to_vec(&user)?; std::fs::write(/* audit sink */ path, &bytes)?;",
        "let payload = serde_json::to_string(&user)?; vendor::publish!(header, payload);",
        "let payload = serde_json::to_string(&user)?; vendor::publish!(obj.path, payload);",
    ],
)
def test_rust_encoding_reaching_outputs_is_clean(body: str) -> None:
    assert _encoding(body) == []


def test_rust_decoding_stays_internal_and_is_not_an_encoding_flow() -> None:
    decoded = "let value = serde_json::from_str::<User>(&encoded)?; let _value = value;"
    assert _encoding(decoded) == []
    consumed = (
        "let value = serde_json::from_str::<User>(&encoded)?; "
        "fn use_value<T>(_value: T) {} use_value(value);"
    )
    assert _encoding(consumed) == []


@pytest.mark.parametrize(
    "body",
    [
        "let payload = serde_json::to_string(&user)?; send(payload);",
        'let payload = serde_json::to_string(&user)?; println!("{}", payload.len());',
        'let payload = serde_json::to_string(&user)?; println!("{}", payload); send(payload);',
        "let payload = serde_json::to_string(&user)?; vendor::publish!(a, b, payload);",
        "let record = Envelope { body: serde_json::to_string(&user)? }; "
        'println!("{}", record.body);',
        'let record = (serde_json::to_string(&user)?, 1); println!("{}", record.1);',
        "let bytes = serde_json::to_vec(&user)?; "
        "std::io::Write::write_all(&mut Vec::new(), &bytes)?;",
        "let bytes = serde_json::to_string(&user)?; std::fs::write(&bytes, path)?;",
        "let value = serde_json::to_value(&user)?; fn inspect<T>(_value: T) {} inspect(value);",
    ],
)
def test_rust_encoding_derived_or_misplaced_consumers_are_reported(body: str) -> None:
    findings = _encoding(body)
    assert len(findings) == 1
    assert "erases their contract" in findings[0].message


def test_rust_macro_arguments_count_by_top_level_position() -> None:
    content = (
        "struct User;\nfn send(_value: String) {}\n"
        "pub fn run(user: &User, header: &str) -> Result<(), Box<dyn std::error::Error>> { "
        "let payload = serde_json::to_string(&user)?; vendor::publish!(header, payload); Ok(()) }\n"
    )
    assert _rules(content, _ENCODING_POLICY, "type.broad") == []


def test_rust_approved_next_line_directive_is_honored() -> None:
    content = (
        "fn first(value: Box<dyn std::any::Any>) {}\n"
        "// pluvy: ignore-next-line type.broad -- Reviewed erasure for the audit log.\n"
        "fn second(value: Box<dyn std::any::Any>) {}\n"
    )
    assert [(f.line, f.rule) for f in _check(content) if f.rule == "type.broad"] == [
        (1, "type.broad")
    ]


def test_rust_unused_directive_is_reported() -> None:
    content = "// pluvy: ignore-next-line type.broad -- nothing below\nfn run() {}\n"
    assert [(f.line, f.rule) for f in _check(content) if f.rule == "type.suppression"] == [
        (1, "type.suppression")
    ]


def test_rust_discovery_and_cli_preserve_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text("{}\n")
    source = tmp_path / "Example.rs"
    content = b"pub fn erased(value: Box<dyn std::any::Any>) {}"
    source.write_bytes(content)
    assert builtin_registry().language_for(source.name) == Language.RUST
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.files == 1
    assert {f.rule for f in report.findings} == {"type.broad", "unused.parameter"}
    assert source.read_bytes() == content


def test_rust_deletion_gate_binds_the_test_syntax() -> None:
    binding = builtin_deletion_gate().bindings.binding_for(Language.RUST)
    assert binding is not None
    assert isinstance(binding.syntax, RustTestSyntax)


def test_rust_changed_suppression_sample(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "gate@example.invalid")
    _git(tmp_path, "config", "user.name", "Gate Test")
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text("{}\n")
    source = tmp_path / "Sample.rs"
    directive = "// pluvy: ignore-next-line type.broad -- Erased audit payload.\n"
    source.write_text("pub fn erased(value: Box<dyn std::any::Any>) {}\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "rust fixture")
    source.write_text(directive + "pub fn erased(value: Box<dyn std::any::Any>) {}\n")
    assert main(["--root", str(tmp_path), "--base", "HEAD", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert [(f.line, f.rule) for f in report.findings] == [(2, "unused.parameter")]


def test_rust_recovered_syntax_warns_and_keeps_type_findings(
    caplog: pytest.LogCaptureFixture,
) -> None:
    findings = _check("pub fn erased(value: Box<dyn Any>) {}\nfn broken( {\n")
    assert any(f.rule == "type.broad" for f in findings)
    assert "syntax" in caplog.text.lower()
    assert not any(f.rule.startswith("unused.") for f in findings)


def test_rust_variant_paths_name_the_erased_value() -> None:
    content = (
        "pub fn erased(value: serde_json::Value) { if let serde_json::Value::Null = value {} }\n"
        "use serde_json::Value;\n"
        "pub fn imported() { let _ = Value::Null; }\n"
        "use serde_json::Value as Json;\n"
        "pub fn aliased() { let _ = Json::Null; }\n"
    )
    findings = _rules(content, Policy(), "type.broad")
    assert [(f.line, f.column) for f in findings] == [(1, 22), (1, 50), (3, 29), (5, 28)]


@pytest.mark.parametrize(
    ("declaration", "target"),
    [
        ("use vendor::{*};", "vendor::*"),
        ("use ::vendor::Client;", "vendor::Client"),
        ("use vendor :: Client;", "vendor::Client"),
        ("use vendor::{/* reviewed */ Client};", "vendor::Client"),
        ("use vendor::{alpha as beta};", "vendor::alpha"),
    ],
)
def test_rust_import_equivalence_forms_enforce_boundaries(declaration: str, target: str) -> None:
    boundary = Boundary(name="restricted", sources=("*.rs",), forbidden_imports=("vendor::*",))
    policy = Policy(checkers=Checkers(architecture_import=ImportOptions(boundaries=(boundary,))))
    findings = _rules(declaration + "\n", policy, "architecture.import")
    assert [(f.line, f.column) for f in findings] == [(1, 1)]
    assert findings[0].message.endswith(f"forbidden dependency {target}")


def test_rust_import_lists_skip_comments_without_inventing_dependencies() -> None:
    boundary = Boundary(name="restricted", sources=("*.rs",), forbidden_imports=("vendor::*",))
    policy = Policy(checkers=Checkers(architecture_import=ImportOptions(boundaries=(boundary,))))
    content = "use vendor::{/* first */ alpha, /* second */ beta};\n"
    findings = _rules(content, policy, "architecture.import")
    assert [f.message.rsplit(" ", 1)[-1] for f in findings] == [
        "vendor::alpha",
        "vendor::beta",
    ]


def test_rust_boundary_and_imports_through_the_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text(
        '{"third_party_modules": ["vendor_api::Client"], "checkers": '
        '{"architecture.import": {"boundaries": [{"name": "restricted", "sources": ["*.rs"], '
        '"forbidden_imports": ["vendor::*"]}]}}}\n'
    )
    (tmp_path / "Example.rs").write_text(
        "use vendor_api::Client;\n"
        "use vendor::{*};\n"
        "pub fn run() -> String { Client::fetch() }\n"
        "pub fn direct() -> String { vendor_api::Client::fetch() }\n"
    )
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert [(f.line, f.column) for f in report.findings if f.rule == "type.boundary"] == [(3, 26)]
    assert [(f.line, f.column) for f in report.findings if f.rule == "architecture.import"] == [
        (2, 1)
    ]


_EXTERNAL_CRATE_SPELLINGS = (
    ("use api as foreign;", "foreign"),
    ("use api;", "api"),
    ("use ::api as foreign;", "foreign"),
    ("extern crate api as foreign;", "foreign"),
)


def _policy_root(root: Path) -> None:
    (root / ".pluvy").mkdir()
    (root / ".pluvy/pluvy.json").write_text("{}\n")


@pytest.mark.parametrize(("declaration", "caller"), _EXTERNAL_CRATE_SPELLINGS)
def test_rust_external_crate_root_never_links_a_local_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], declaration: str, caller: str
) -> None:
    """An import whose root is not a keyword stays unresolved, like an external crate."""
    _policy_root(tmp_path)
    (tmp_path / "lib.rs").write_text(f"{declaration}\npub fn run() {{ {caller}::work(); }}\n")
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    assert Report.model_validate_json(capsys.readouterr().out).findings == ()


@pytest.mark.parametrize(("declaration", "caller"), _EXTERNAL_CRATE_SPELLINGS)
def test_rust_external_crate_root_keeps_a_same_named_local_snapshot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], declaration: str, caller: str
) -> None:
    """A same-named local file neither reads the external call nor loses its own finding."""
    _policy_root(tmp_path)
    (tmp_path / "lib.rs").write_text(f"{declaration}\npub fn run() {{ {caller}::work(); }}\n")
    (tmp_path / "api.rs").write_text("fn work() -> u32 { 1 }\n")
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert sorted((f.path, f.rule, f.line, f.column) for f in report.findings) == [
        ("api.rs", "unused.function", 1, 4)
    ]


@pytest.mark.parametrize(
    "call",
    [
        "::serde_json::to_string(&1)?",
        "sj::to_string(&1)?",
        "serde_json :: to_string(&1)?",
    ],
)
def test_rust_encoded_path_forms_keep_their_identity(call: str) -> None:
    content = (
        "use serde_json::{self as sj};\n"
        "pub fn run() -> Result<(), Box<dyn std::error::Error>> { let _ = " + call + "; Ok(()) }\n"
    )
    findings = _rules(content, Policy(), "type.broad")
    assert len(findings) == 1
    assert findings[0].line == 2


def test_rust_local_module_function_is_not_an_encoder() -> None:
    content = (
        "mod serde_json { pub fn to_string() {} }\npub fn run() { serde_json::to_string(); }\n"
    )
    assert _rules(content, Policy(), "type.broad") == []


def test_rust_full_path_configuration_only_classifies_imported_names() -> None:
    policy = Policy(third_party_modules=("vendor_api::Client",))
    direct = (
        "pub fn run() -> String { vendor_api::Client::fetch() }\n"
        "pub fn other() -> String { vendor_api::Other::fetch() }\n"
    )
    assert _rules(direct, policy, "type.boundary") == []
    imported = "use vendor_api::Client;\npub fn run() -> String { Client::fetch() }\n"
    assert [(f.line, f.column) for f in _rules(imported, policy, "type.boundary")] == [(2, 26)]


@pytest.mark.parametrize(
    "conversion",
    [
        "raw_input.parse::<User>().unwrap().len()",
        "(raw_input).to_string().len()",
        "String::from_utf8(raw_input).unwrap().len()",
    ],
)
def test_rust_boundary_results_converted_by_recognized_forms(conversion: str) -> None:
    """A recognized conversion of the third-party result itself needs no ingress."""
    policy = Policy(third_party_modules=("vendor_api::Client",))
    content = (
        "use vendor_api::Client;\n"
        "type User = String;\n"
        "pub fn run() -> usize { let raw_input = Client::fetch(); " + conversion + " }\n"
    )
    assert _rules(content, policy, "type.boundary") == []


def test_rust_boundary_result_stays_reported_without_a_recognized_conversion() -> None:
    """Using the third-party result directly still reports at the unconverted value."""
    policy = Policy(third_party_modules=("vendor_api::Client",))
    content = (
        "use vendor_api::Client;\n"
        "struct User;\n"
        "pub fn run() -> usize { let raw_input = Client::fetch(); raw_input.len() }\n"
    )
    assert [(f.line, f.column) for f in _rules(content, policy, "type.boundary")] == [(3, 29)]


def test_rust_nested_same_name_function_does_not_steal_the_method() -> None:
    content = "struct P;\nimpl P { fn h(&self) {} pub fn run(&self) { fn h() {} self.h(); } }\n"
    findings = _check(content)
    assert [(f.rule, f.line, f.column) for f in findings] == [("unused.function", 2, 48)]


def test_rust_equal_keyword_path_is_a_discarded_association_result() -> None:
    content = (
        "struct P { x: i32 }\n"
        "impl P { fn new() -> Self { Self { x: 1 } } fn make() { Self::new(); } }\n"
        "pub fn main() { let _value = P::new(); let p = P { x: 1 }; P::make(); }\n"
    )
    findings = [f for f in _check(content) if f.rule == "unused.return"]
    assert [(f.line, f.column, f.message.split("'")[1]) for f in findings] == [(2, 57, "new")]


@pytest.mark.parametrize(
    ("annotation", "argument"),
    [
        ("&Self", "&other"),
        ("&mut Self", "&mut other"),
    ],
)
def test_rust_self_annotations_resolve_to_the_impl_type(annotation: str, argument: str) -> None:
    """Only a bare or referenced ``Self`` is the declaring impl's own type name.

    ``Self`` written as the whole parameter type, with or without a reference, binds the
    impl type, so the member read reaches it and the other same-named field is reported.
    """
    content = (
        "struct P { x: i32 }\n"
        "struct Q { x: i32 }\n"
        "impl P { pub fn same(&self, other: " + annotation + ") -> i32 { other.x } }\n"
        "pub fn run() { let p = P { x: 1 }; let mut other = P { x: 2 }; "
        "let _value = p.same(" + argument + "); }\n"
    )
    assert [(f.rule, f.line, f.column) for f in _check(content)] == [("unused.field", 2, 12)]


@pytest.mark.parametrize(
    ("annotation", "argument"),
    [
        ("Option<Self>", "None"),
        ("Box<dyn Fn(&Self)>", "Box::new(|_item: &P| ())"),
    ],
)
def test_rust_nested_self_annotations_keep_the_written_type(annotation: str, argument: str) -> None:
    """A ``Self`` nested inside another generic type keeps the annotation as written.

    The written outer type is not this impl, so the parameter keeps the annotation this file
    writes instead of the impl type; that outer type then carries no type evidence.
    """
    from pluvy.analysis.session import AnalysisSession, SemanticBinding
    from pluvy.languages.rust.semantic_syntax import RustSemanticSyntax
    from pluvy.parsing.treesitter import node_text

    content = (
        "struct P { x: i32 }\n"
        "impl P { pub fn same(&self, other: " + annotation + ") -> i32 { self.x } }\n"
        "pub fn run() { let p = P { x: 1 }; let _value = p.same(" + argument + "); }\n"
    )
    snapshot = Source("Example.rs", content.encode(), Language.RUST)
    assert not _RUST_PARSER.tree(snapshot).root_node.has_error
    session = AnalysisSession(Policy())
    session.prepare(
        (snapshot,), {Language.RUST: SemanticBinding(_RUST_PARSER, RustSemanticSyntax())}
    )
    index = session.context(snapshot, _RUST_PARSER).require_index()
    declared = next(
        symbol
        for symbol in index.symbols()
        if symbol.kind == "parameter" and symbol.name == "other"
    )
    assert declared.annotation is not None and node_text(declared.annotation) == annotation
    assert [(f.rule, f.line) for f in _check(content) if f.rule == "unused.field"] == []


@pytest.mark.parametrize(
    "body",
    [
        "for x in 0..3 { let _value = x; }",
        "while let Some(x) = next_value() { let _value = x; }",
        "match 1 { 1 => { let x = 2; let _value = x; } _ => {} }",
        "match Some(1) { Some(x) => { let _value = x; } None => {} }",
    ],
)
def test_rust_loop_and_arm_bindings_shadow_outer_parameters(body: str) -> None:
    content = "pub fn next_value() -> Option<i32> { None }\npub fn run(x: i32) { " + body + " }\n"
    assert [(f.rule, f.line, f.column) for f in _check(content)] == [("unused.parameter", 2, 12)]


def test_rust_unit_returns_are_not_discarded_values() -> None:
    content = (
        "fn unit() { return (); }\n"
        "fn helper() {}\n"
        "fn other() { return helper(); }\n"
        "pub fn main() { unit(); other(); let closure = || (); closure(); }\n"
    )
    assert [f for f in _check(content) if f.rule == "unused.return"] == []


def test_rust_parameter_counts_skip_receivers_and_comments() -> None:
    content = "struct S;\nimpl S { fn f(&self, /* documented */ x: i32) {} }\n"
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(parameters=1)))
    assert _rules(content, policy, "size.parameters") == []
    body = "struct S;\nimpl S { fn f(self: Box<Self>, x: i32) {} }\n"
    assert _rules(body, policy, "size.parameters") == []
    excess = "struct S;\nimpl S { fn f(&self, /* documented */ x: i32, y: i32) {} }\n"
    assert len(_rules(excess, policy, "size.parameters")) == 1


def test_rust_value_block_tail_expression_is_not_a_statement() -> None:
    wrapped = "pub fn f() { let x = { if true {1} else {2} }; let _value = x; }\n"
    tail = "pub fn f() { let x = { one(); two(); 3 }; }\n"
    block = "fn one() {}\nfn two() {}\n" + tail
    nested = "pub fn f() { let _x = {{1}}; }\n"
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(statements=2)))
    assert _rules(wrapped, policy, "size.statements") == []
    findings = _rules(block, policy, "size.statements")
    assert [(f.line, f.column) for f in findings] == [(3, 1)]
    assert "is 3;" in findings[0].message
    plain = "pub fn f() { let x = if true {1} else {2}; }\n"
    assert _rules(plain, policy, "size.statements") == []
    assert _rules(nested, policy, "size.statements") == []


def test_rust_struct_initializer_guarded_projection() -> None:
    content = """
struct Source { a: Option<i32>, b: Option<i32>, c: Option<i32> }
struct Target { a: Option<i32>, b: Option<i32>, c: Option<i32> }
pub fn project(source: &Source) -> Target {
    Target {
        a: if source.a != None { source.a } else { None },
        b: if source.b != None { source.b } else { None },
        c: if source.c != None { source.c } else { None },
    }
}
"""
    findings = _rules(content, Policy(), "structure.guarded_projection")
    assert [(f.line, f.column) for f in findings] == [(6, 9)]
    assert "3 guarded field projections from source into Target" in findings[0].message


@pytest.mark.parametrize(
    "third_form",
    [
        "c: if source.c != None { source.c } else { None },",
        "c: if source.c != None { source.c } else { Some(0) },",
        "c: if source.c != None { source.b } else { None },",
    ],
)
def test_rust_struct_initializer_guarded_projection_negatives(third_form: str) -> None:
    content = (
        "struct Source { a: Option<i32>, b: Option<i32>, c: Option<i32> }\n"
        "struct Target { a: Option<i32>, b: Option<i32>, c: Option<i32> }\n"
        "pub fn project(source: &Source) -> Target {\n"
        "    Target {\n"
        "        a: if source.a != None { source.a } else { None },\n"
        "        b: if source.b != None { source.b } else { None },\n"
        "        " + third_form + "\n"
        "    }\n"
        "}\n"
    )
    if third_form == "c: if source.c != None { source.c } else { None },":
        assert len(_rules(content, Policy(), "structure.guarded_projection")) == 1
    else:
        assert _rules(content, Policy(), "structure.guarded_projection") == []


def test_rust_struct_pattern_wildcard_is_not_a_field_read() -> None:
    content = "struct P { value: i32 }\npub fn read(p: P) { let P { value: _, .. } = p; }\n"
    findings = [f for f in _check(content) if f.rule == "unused.field"]
    assert [(f.line, f.column) for f in findings] == [(1, 12)]


def test_rust_macro_member_access_with_comment_counts_as_read() -> None:
    content = (
        "struct P { x: i32 }\n"
        "impl P { fn get(&self) -> i32 { self.x } }\n"
        'pub fn run(p: &P) { println!("{}", p. /* logged */ get()); }\n'
    )
    assert [f for f in _check(content) if f.rule == "unused.function"] == []


def _changed(content: str, lines: frozenset[int]) -> list[tuple[str, int]]:
    source = Source("Example.rs", content.encode(), Language.RUST, lines)
    return sorted((finding.rule, finding.line) for finding in check(source, Policy()))


def test_rust_changed_lines_keep_an_associated_constant_diagnostic() -> None:
    """An edit on the last initializer line keeps that constant's own diagnostic.

    The pointer cast the constant reports sits on an earlier line of the same initializer,
    while the method declared next to it stays independent of the edit.
    """
    content = (
        "pub struct Holder;\n"
        "impl Holder {\n"
        "    pub const SIZE: usize = {\n"
        "        let _marker = 1usize as *const u8;\n"
        "        2\n"
        "    };\n"
        "    pub fn width() -> usize { 1usize as *const u8 as usize }\n"
        "}\n"
    )
    assert _changed(content, frozenset({5})) == [("type.assertion", 4)]
    assert _changed(content, frozenset({7})) == [("type.assertion", 7)]


def _changed_with(content: str, lines: frozenset[int], policy: Policy) -> list[tuple[str, int]]:
    source = Source("Example.rs", content.encode(), Language.RUST, lines)
    return sorted((finding.rule, finding.line) for finding in check(source, policy))


_RUST_BLOCK_ITEMS = (
    "mod inner {\n"
    "    pub struct Record {\n"
    "        raw: Box<dyn std::any::Any>,\n"
    "        name: String,\n"
    "    }\n"
    "    pub fn run(r: &Record) -> String { r.name.clone() }\n"
    "}\n"
)

_RUST_ASSOCIATED_TYPE = (
    "pub trait Holder {\n"
    "    type Erased;\n"
    "    fn value(&self) -> i32;\n"
    "}\n"
    "pub struct Item;\n"
    "impl Holder for Item {\n"
    "    type Erased = Box<\n"
    "        dyn std::any::Any,\n"
    "    >;\n"
    "    fn value(&self) -> i32 { 1 }\n"
    "}\n"
)

_RUST_IMPORT_BOUNDARY = Boundary(name="domain", sources=("*.rs",), forbidden_imports=("vendor::*",))
_RUST_BOUNDARY_POLICY = Policy(
    checkers=Checkers(architecture_import=ImportOptions(boundaries=(_RUST_IMPORT_BOUNDARY,)))
)


def test_rust_changed_lines_keep_a_direct_block_item_whole() -> None:
    """An edit on any line of a direct block item keeps that item's own diagnostics.

    A struct declared in an inline module, an associated type written across lines and a
    nested struct are units of their own body, so an edit on a continuation line still
    reports the diagnostic the item's first line anchors. The function next to them stays
    unrelated to those edits.
    """
    struct_findings = [("type.broad", 3), ("unused.field", 3)]
    assert _changed(_RUST_BLOCK_ITEMS, frozenset({4})) == struct_findings
    assert _changed(_RUST_BLOCK_ITEMS, frozenset({5})) == struct_findings
    assert _changed(_RUST_BLOCK_ITEMS, frozenset({6})) == []
    assert _changed(_RUST_ASSOCIATED_TYPE, frozenset({9})) == [("type.broad", 8)]
    assert _changed(_RUST_ASSOCIATED_TYPE, frozenset({10})) == []


def test_rust_changed_lines_keep_a_comment_and_an_attribute_on_their_line() -> None:
    """A documentation comment or an outer attribute is no item of the item it decorates.

    Editing only that line selects that line, while the item's own body keeps its
    diagnostics; the attribute stays outside the block header too.
    """
    documented = (
        "mod inner {\n"
        "    /// Documented record.\n"
        "    pub struct Record {\n"
        "        raw: Box<dyn std::any::Any>,\n"
        "        name: String,\n"
        "    }\n"
        "    pub fn run(r: &Record) -> String { r.name.clone() }\n"
        "}\n"
    )
    attributed = documented.replace("    /// Documented record.", "    #[repr(C)]")
    item_findings = [("type.broad", 4), ("unused.field", 4)]
    assert _changed(documented, frozenset({2})) == []
    assert _changed(documented, frozenset({5})) == item_findings
    assert _changed(attributed, frozenset({2})) == []
    assert _changed(attributed, frozenset({5})) == item_findings


def test_rust_changed_lines_locate_a_multi_line_use_inside_an_inline_module() -> None:
    """A continuation line of a multi-line use reports the anchor the use itself spells."""
    content = "mod inner {\n    use vendor::{\n        Alpha,\n        Beta,\n    };\n}\n"
    expected = [("architecture.import", 2), ("architecture.import", 2)]
    assert _changed_with(content, frozenset({2}), _RUST_BOUNDARY_POLICY) == expected
    assert _changed_with(content, frozenset({3}), _RUST_BOUNDARY_POLICY) == expected
    assert _changed_with(content, frozenset({4}), _RUST_BOUNDARY_POLICY) == expected


_HOLDER_METHODS = (
    "    pub fn alpha(&self) -> usize { 1usize as *const u8 as usize }\n"
    "    pub fn beta(&self) -> usize { 1usize as *const u8 as usize }\n"
)


def test_rust_changed_lines_keep_a_module_level_constant() -> None:
    """A module-level constant stays its own unit without a value-declaration branch."""
    content = (
        "pub const LIMIT: usize = {\n"
        "    let _marker = 1usize as *const u8;\n"
        "    2\n"
        "};\n"
        "pub static OTHER: usize = {\n"
        "    let _marker = 1usize as *const u8;\n"
        "    3\n"
        "};\n"
    )
    assert _changed(content, frozenset({3})) == [("type.assertion", 2)]
    assert _changed(content, frozenset({7})) == [("type.assertion", 6)]


def test_rust_changed_lines_end_a_block_header_on_the_opening_line() -> None:
    """A blank line written after the opening brace belongs to the body, not the header.

    Editing it selects nothing, while editing the opening line itself still selects the
    whole block; a trait and an inline module keep the same boundary.
    """
    holder = "pub struct Holder;\nimpl Holder {\n\n" + _HOLDER_METHODS + "}\n"
    whole = [("type.assertion", 4), ("type.assertion", 5)]
    commented = holder.replace("impl Holder {", "impl Holder { // holder")
    assert _changed(holder, frozenset({3})) == []
    assert _changed(commented, frozenset({2})) == whole
    between = "pub struct Holder;\nimpl Holder {\n" + _HOLDER_METHODS.replace(
        "    pub fn beta", "\n    pub fn beta"
    )
    assert _changed(between + "}\n", frozenset({4})) == []
    trait = (
        "pub trait Holder {\n\n    fn value(&self) -> usize { 1usize as *const u8 as usize }\n}\n"
    )
    assert _changed(trait, frozenset({2})) == []
    trait_header = trait.replace("pub trait Holder {", "pub trait Holder { // holder")
    assert _changed(trait_header, frozenset({1})) == [("type.assertion", 3)]
    inline = "mod inner {\n\n    pub fn run() -> usize { 1usize as *const u8 as usize }\n}\n"
    assert _changed(inline, frozenset({2})) == []


def test_rust_changed_block_header_blank_line_through_the_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A blank line inserted after the opening brace selects nothing in either Git mode."""
    _policy_root(tmp_path)
    source = tmp_path / "sample.rs"
    source.write_text("pub struct Holder;\nimpl Holder {\n" + _HOLDER_METHODS + "}\n")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "gate@example.invalid")
    _git(tmp_path, "config", "user.name", "Gate Test")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "fixture")
    source.write_text(source.read_text().replace("impl Holder {\n", "impl Holder {\n\n"))
    assert main(["--root", str(tmp_path), "--base", "HEAD", "--format", "json"]) == 0
    assert Report.model_validate_json(capsys.readouterr().out).findings == ()
    _git(tmp_path, "add", ".")
    assert main(["--root", str(tmp_path), "--staged", "--format", "json"]) == 0
    assert Report.model_validate_json(capsys.readouterr().out).findings == ()


def test_rust_conditional_attributes_distinguish_predicates_from_attributes() -> None:
    assert (
        _rules("#[cfg_attr(allow, derive(Clone))]\npub fn run() {}\n", Policy(), "type.suppression")
        == []
    )
    findings = _rules(
        '#[cfg_attr(feature = "serde", allow(unused))]\npub fn run() {}\n',
        Policy(),
        "type.suppression",
    )
    assert len(findings) == 1


def test_rust_conditional_derive_counts_as_a_field_read() -> None:
    content = '#[cfg_attr(feature = "serde", derive(Clone, Debug))]\nstruct P { x: i32, y: i32 }\n'
    assert [f for f in _check(content) if f.rule == "unused.field"] == []


def test_rust_uninvoked_transmute_reference_is_not_an_assertion() -> None:
    content = "pub fn run() { let _f = std::mem::transmute::<u32, f32>; }\n"
    assert _rules(content, Policy(), "type.assertion") == []
    invoked = "pub fn run(bits: u32) -> f32 { unsafe { std::mem::transmute::<u32, f32>(bits) } }\n"
    assert len(_rules(invoked, Policy(), "type.assertion")) == 1


@pytest.mark.parametrize(
    "content",
    [
        "struct R { n: i32 }\nfn helper() -> R { R { n: 1 } }\n"
        "pub fn main() { let value = crate::helper(); let _n = value.n; }\n",
        "struct R { n: i32 }\nfn a() -> R { R { n: 1 } }\n"
        "pub fn main() { let value = self::a(); let _n = value.n; }\n",
        "struct R { n: i32 }\nfn b() -> R { R { n: 1 } }\n"
        "mod inner { pub fn run() -> super::R { super::b() } }\n"
        "pub fn main() { let value = inner::run(); let _n = value.n; }\n",
        "struct R { n: i32 }\nfn helper() -> R { R { n: 1 } }\n"
        "mod tests { use super::helper; pub fn t() -> super::R { helper() } }\n"
        "pub fn main() { let value = tests::t(); let _n = value.n; }\n",
        "struct R { n: i32 }\nfn helper() -> R { R { n: 1 } }\n"
        "mod tests { use super::*; pub fn t() -> R { helper() } }\n"
        "pub fn main() { let value = tests::t(); let _n = value.n; }\n",
        "mod inner { pub struct R { pub n: i32 } pub(super) fn helper() -> R { R { n: 1 } } }\n"
        "pub fn main() { let value = inner::helper(); let _n = value.n; }\n",
    ],
)
def test_rust_in_file_module_paths_resolve(content: str) -> None:
    assert _check(content) == ()


def test_rust_parent_module_call_keeps_the_inline_module_result() -> None:
    """A parent module call reaches the inline module function and keeps its result evidence."""
    module = "mod inner { pub(super) fn helper() -> i32 { 1 } }\n"
    resolved = module + "pub fn main() { inner::helper(); }\n"
    assert [(f.rule, f.line, f.column) for f in _check(resolved)] == [("unused.return", 2, 17)]
    unresolved = module + "pub fn main() { inner::missing(); }\n"
    assert _check(unresolved) == ()


def test_rust_private_function_without_any_module_path_is_reported() -> None:
    content = "fn helper() {}\npub fn main() {}\n"
    assert [(f.rule, f.line, f.column) for f in _check(content)] == [("unused.function", 1, 4)]


def test_rust_external_module_declaration_keeps_private_items() -> None:
    content = "mod child;\nfn helper() {}\npub fn main() {}\n"
    assert [f for f in _check(content) if f.rule == "unused.function"] == []


def test_rust_block_comment_directive_is_invalid_and_does_not_suppress() -> None:
    content = (
        "/* pluvy: ignore-next-line type.broad -- reviewed */\n"
        "pub fn erased(value: Box<dyn std::any::Any>) {}\n"
    )
    assert [(f.line, f.rule) for f in _check(content) if f.rule in _TYPE_RULES] == [
        (1, "type.suppression"),
        (2, "type.broad"),
    ]


def test_rust_local_value_name_is_not_the_erased_json_value() -> None:
    local = "struct Value { n: i32 }\npub fn run(value: Value) {}\n"
    assert [f for f in _check(local) if f.rule == "type.broad"] == []
    imported = "use serde_json::Value;\npub fn run(value: Value) {}\n"
    assert [(f.line, f.column) for f in _rules(imported, Policy(), "type.broad")] == [(2, 19)]
    shadowed = (
        "use serde_json::Value;\n"
        "mod inside { struct Value { n: i32 } pub fn run(value: Value) {} }\n"
    )
    assert [f for f in _check(shadowed) if f.rule == "type.broad"] == []


def _import_policy(*forbidden: str) -> Policy:
    boundary = Boundary(name="restricted", sources=("*.rs",), forbidden_imports=forbidden)
    return Policy(checkers=Checkers(architecture_import=ImportOptions(boundaries=(boundary,))))


def test_rust_bare_use_lists_keep_canonical_identities() -> None:
    policy = _import_policy("vendor::*")
    for declaration in (
        "use {vendor::Client};",
        "use vendor::{{Client}};",
        "use {vendor::Client};",
    ):
        findings = _rules(declaration + "\n", policy, "architecture.import")
        assert [(f.line, f.column) for f in findings] == [(1, 1)]
        assert findings[0].message.endswith("vendor::Client")
    assert _rules("use {allowed::Thing};\n", policy, "architecture.import") == []


def test_rust_bare_use_lists_keep_third_party_bindings() -> None:
    policy = Policy(third_party_modules=("vendor_api::Client",))
    content = "use {vendor_api::Client};\npub fn run() -> String { Client::fetch() }\n"
    assert [(f.line, f.column) for f in _rules(content, policy, "type.boundary")] == [(2, 26)]


def test_rust_crate_root_configuration_covers_direct_paths() -> None:
    policy = Policy(third_party_modules=("vendor_api",))
    content = (
        "pub fn a() -> String { vendor_api::Client::fetch() }\n"
        "pub fn b() -> String { ::vendor_api::Client::fetch() }\n"
        "mod inner { pub fn c() -> String { vendor_api::Client::fetch() } }\n"
        "pub fn d() -> String { inner::c() }\n"
    )
    findings = _rules(content, policy, "type.boundary")
    assert [(f.line, f.column) for f in findings] == [(1, 24), (2, 24), (3, 36)]


def test_rust_crate_root_configuration_covers_sub_item_imports() -> None:
    policy = Policy(third_party_modules=("vendor_api",))
    content = "use vendor_api::Client;\npub fn run() -> String { Client::fetch() }\n"
    assert [(f.line, f.column) for f in _rules(content, policy, "type.boundary")] == [(2, 26)]


@pytest.mark.parametrize(
    "declaration",
    [
        "use vendor_api::Client;",
        "use vendor_api::{Client};",
        "use vendor_api::Client as Api;",
        "use vendor_api::sub::Client;",
    ],
)
def test_rust_configured_crate_root_covers_imported_forms(declaration: str) -> None:
    """A configured crate root classifies the items imported from that crate."""
    policy = Policy(third_party_modules=("vendor_api",))
    name = "Api" if " as Api" in declaration else "Client"
    content = declaration + "\npub fn run() -> String { " + name + "::fetch() }\n"
    assert [(f.line, f.column) for f in _rules(content, policy, "type.boundary")] == [(2, 26)]


def test_rust_configured_crate_root_covers_absolute_sub_item_imports() -> None:
    """A leading :: import keeps its external crate identity beside a local mod."""
    policy = Policy(third_party_modules=("vendor_api",))
    local = (
        "mod vendor_api { pub struct Client; "
        "impl Client { pub fn fetch() -> String { String::new() } } }\n"
    )
    content = local + "use ::vendor_api::Client;\npub fn run() -> String { Client::fetch() }\n"
    assert [(f.line, f.column) for f in _rules(content, policy, "type.boundary")] == [(3, 26)]


@pytest.mark.parametrize(
    ("path", "content"),
    [
        (
            "Example.rs",
            "use vendor_api_ext::Client;\npub fn run() -> String { Client::fetch() }\n",
        ),
        (
            "Example.rs",
            "use vendor_api::*;\npub fn run() -> String { fetch() }\n",
        ),
        (
            "vendor_api.rs",
            "mod vendor_api { pub struct Client; "
            "impl Client { pub fn fetch() -> String { String::new() } } }\n"
            "use vendor_api::Client;\npub fn run() -> String { Client::fetch() }\n",
        ),
    ],
)
def test_rust_configured_crate_root_skips_local_imports(path: str, content: str) -> None:
    """Sibling crates, wildcard imports and local modules stay unclassified."""
    policy = Policy(third_party_modules=("vendor_api",))
    assert _rules(content, policy, "type.boundary", path) == []


@pytest.mark.parametrize("keyword", ["crate", "self", "super"])
def test_rust_configured_keyword_roots_stay_internal(keyword: str) -> None:
    """A configured crate, self or super keyword never classifies an import."""
    policy = Policy(third_party_modules=(keyword,))
    content = (
        "mod m { pub struct Client; "
        "impl Client { pub fn fetch() -> String { String::new() } } }\n"
        "use " + keyword + "::m::Client;\npub fn run() -> String { Client::fetch() }\n"
    )
    assert _rules(content, policy, "type.boundary") == []


@pytest.mark.parametrize(
    ("keyword", "content"),
    [
        (
            "crate",
            "pub fn fetch() -> i32 { 1 }\nuse crate as api;\npub fn f() -> i32 { api::fetch() }\n",
        ),
        (
            "super",
            "pub mod ops{pub fn fetch()->i32{1}} "
            "mod m{use super::ops as api; pub fn f() -> i32 { api::fetch() }}\n",
        ),
    ],
)
def test_rust_configured_keyword_root_alias_stays_internal(keyword: str, content: str) -> None:
    """Aliasing a keyword root keeps it internal instead of configured evidence."""
    assert _rules(content, Policy(third_party_modules=(keyword,)), "type.boundary") == []


def test_rust_configured_root_alias_keeps_its_identity() -> None:
    """An aliased non-keyword configured root still names the external crate."""
    content = "use vendor_api as v;\npub fn run() -> String { v::Client::fetch() }\n"
    findings = _rules(content, Policy(third_party_modules=("vendor_api",)), "type.boundary")
    assert [(f.line, f.column) for f in findings] == [(2, 26)]


def test_rust_full_path_configuration_keeps_broad_types() -> None:
    policy = Policy(third_party_modules=("serde_json::Value",))
    content = "pub fn run(value: serde_json::Value) {}\n"
    assert [(f.line, f.column) for f in _rules(content, policy, "type.broad")] == [(1, 19)]


def test_rust_local_module_shadows_external_crate() -> None:
    policy = Policy(third_party_modules=("vendor_api",))
    direct = (
        "mod vendor_api { pub mod Client { pub fn fetch() -> String { String::new() } } }\n"
        "pub fn run() -> String { vendor_api::Client::fetch() }\n"
    )
    assert _rules(direct, policy, "type.boundary") == []
    imported = (
        "mod vendor_api { pub mod Client { pub fn fetch() -> String { String::new() } } }\n"
        "use vendor_api::Client;\npub fn run() -> String { Client::fetch() }\n"
    )
    assert _rules(imported, policy, "type.boundary") == []


def test_rust_local_module_shadows_encoder_and_stream_identities() -> None:
    encoder = (
        "mod serde_json { pub fn to_string() -> String { String::new() } }\n"
        "use serde_json::to_string;\npub fn run() { let _ = to_string(); }\n"
    )
    assert _rules(encoder, Policy(), "type.broad") == []
    alias = (
        "mod serde_json { pub fn to_string() -> String { String::new() } }\n"
        "use serde_json as sj;\npub fn run() { let _ = sj::to_string(); }\n"
    )
    assert _rules(alias, Policy(), "type.broad") == []
    stream = (
        "mod std { pub mod io { pub fn stdout() -> Vec<u8> { Vec::new() } } }\n"
        "use std::io;\n"
        "use ::std::io::Write;\n"
        "pub fn run() -> Result<(), Box<dyn ::std::error::Error>> { "
        "let bytes = serde_json::to_vec(&1)?; "
        "io::stdout().write_all(&bytes)?; Ok(()) }\n"
    )
    assert len(_rules(stream, Policy(), "type.broad")) == 1


@pytest.mark.parametrize(
    "body",
    [
        "let bytes = serde_json::to_vec(&1)?; let mut sink = Vec::new(); sink.write_all(&bytes)?;",
        "let bytes = serde_json::to_vec(&1)?; std::io::stderr().lock().write(&bytes[..1])?;",
        'let payload = serde_json::to_string(&1)?; let label = format!("{payload}"); send(label);',
    ],
)
def test_rust_encoding_reports_when_only_the_consumption_moves(body: str) -> None:
    """Writing the same encoding to a memory sink or an internal consumer reports."""
    content = (
        "use std::io::Write;\nstruct User;\nfn send(_value: String) {}\n"
        "pub fn run() -> Result<(), Box<dyn std::error::Error>> { " + body + " Ok(()) }\n"
    )
    findings = _rules(content, Policy(), "type.broad")
    assert [(f.rule, f.line) for f in findings] == [("type.broad", 4)]


@pytest.mark.parametrize(
    "conversion",
    [
        "let _u: User = raw_input.parse::<User>().unwrap();",
        "let _u: User = (raw_input).parse::<User>().unwrap();",
        "let _s = (raw_input).to_string();",
        "let _u: User = decode::<User>(&raw_input);",
    ],
)
def test_rust_boundary_results_convert_through_data_flow(conversion: str) -> None:
    prefix = "type User = String;\nfn decode<T>(_input: &str) -> T { unimplemented!() }\n"
    direct = (
        prefix
        + "pub fn run() { let raw_input = vendor_api::Client::fetch(); "
        + conversion
        + " }\n"
    )
    assert _rules(direct, Policy(third_party_modules=("vendor_api",)), "type.boundary") == []
    imported = (
        prefix
        + "use vendor_api::Client;\n"
        + "pub fn run() { let raw_input = Client::fetch(); "
        + conversion
        + " }\n"
    )
    policy = Policy(third_party_modules=("vendor_api::Client",))
    assert _rules(imported, policy, "type.boundary") == []


def test_rust_boundary_results_reach_the_binding_when_not_converted() -> None:
    policy = Policy(third_party_modules=("vendor_api",))
    content = (
        "use vendor_api::Client;\nfn send<T>(_value: T) {}\n"
        "pub fn run() { let raw_input = vendor_api::Client::fetch(); send(raw_input); }\n"
    )
    assert [(f.line, f.column) for f in _rules(content, policy, "type.boundary")] == [(3, 20)]


@pytest.mark.parametrize(
    ("body", "reported"),
    [
        ('println!("{{payload}}");', True),
        ('let payload_more = 1; println!("{payload_more}");', True),
        ('println!("{payload:?}");', False),
        ('println!("{p}", p = payload);', False),
        ('println!("{payload}"); send(payload);', True),
        ('let label = format!("{payload}"); println!("{label}");', True),
        (
            'let label = format!("{payload}"); println!("{payload}"); let _used = label;',
            True,
        ),
        ('println!("{payload}");', False),
    ],
)
def test_rust_inline_capture_is_exact_and_function_scoped(body: str, reported: bool) -> None:
    content = (
        "struct User;\nfn send(_value: String) {}\n"
        "pub fn run(user: &User) -> Result<(), Box<dyn std::error::Error>> { "
        "let payload = serde_json::to_string(&user)?; " + body + " Ok(()) }\n"
    )
    findings = _rules(content, Policy(), "type.broad")
    assert bool(findings) is reported


@pytest.mark.parametrize(
    "body",
    [
        'fn inner(payload: String) { println!("{payload}"); } inner(String::new());',
        'let printer = || println!("{payload}"); printer();',
    ],
)
def test_rust_inline_capture_inside_a_nested_function_does_not_exempt(body: str) -> None:
    content = (
        "struct User;\n"
        "pub fn run(user: &User) -> Result<(), Box<dyn std::error::Error>> { "
        "let payload = serde_json::to_string(&user)?; " + body + " Ok(()) }\n"
    )
    assert len(_rules(content, Policy(), "type.broad")) == 1


def test_rust_inline_capture_of_another_function_does_not_exempt() -> None:
    content = (
        "struct User;\n"
        'fn other() { let payload = String::new(); println!("{payload}"); }\n'
        "pub fn run(user: &User) -> Result<(), Box<dyn std::error::Error>> { "
        "let payload = serde_json::to_string(&user)?; Ok(()) }\n"
    )
    findings = _rules(content, Policy(), "type.broad")
    assert [(f.line, f.column) for f in findings] == [(3, 83)]


@pytest.mark.parametrize(
    ("body", "parameters"),
    [
        ('format!("{value:width$}")', "value: u32, width: usize"),
        ('format!("{value:.decimals$}")', "value: f64, decimals: usize"),
        (
            'format!("{value:>width$.decimals$}")',
            "value: f64, width: usize, decimals: usize",
        ),
        ('format!("{value:*<width$}")', "value: &str, width: usize"),
        ('format!("{value:+08.3}")', "value: f64"),
    ],
)
def test_rust_dynamic_format_width_and_precision_are_reads(body: str, parameters: str) -> None:
    """An implicit named width or precision reads the binding it names at this call."""
    content = f"pub fn render({parameters}) -> String {{ {body} }}\n"
    assert _check(content) == ()


def test_rust_dynamic_format_names_resolve_the_call_site_binding() -> None:
    content = (
        'pub fn pad(value: u32, width: usize) -> String { format!("{value:width$}") }\n'
        "pub fn unused(width: usize) {}\n"
    )
    findings = [f for f in _check(content) if f.rule == "unused.parameter"]
    assert [finding.line for finding in findings] == [2]


@pytest.mark.parametrize(
    "body",
    [
        'format!("{0:1$}", value, width)',
        'format!("{value:width$}", width = width)',
    ],
)
def test_rust_explicit_format_width_stays_unchanged(body: str) -> None:
    """An explicit position or named argument keeps reading the value it spells."""
    content = f"pub fn render(value: f64, width: usize) -> String {{ {body} }}\n"
    assert _check(content) == ()


@pytest.mark.parametrize(
    "body",
    [
        'format!("{0:.1$}", value, decimals)',
        'format!("{value:.decimals$}", decimals = decimals)',
    ],
)
def test_rust_explicit_format_precision_stays_unchanged(body: str) -> None:
    """A fixed or named precision keeps the reads the call site already spells."""
    content = f"pub fn render(value: f64, decimals: usize) -> String {{ {body} }}\n"
    assert _check(content) == ()


@pytest.mark.parametrize(
    ("body", "parameters"),
    [
        ('format!("{value:width$x}")', "value: u32, width: usize"),
        ('format!("{value:.decimals$e}")', "value: f64, decimals: usize"),
        (
            'format!("{value:>width$.decimals$?}")',
            "value: f64, width: usize, decimals: usize",
        ),
        ('format!("{value:#width$x}")', "value: u32, width: usize"),
    ],
)
def test_rust_dynamic_format_names_keep_their_type_marker(body: str, parameters: str) -> None:
    """A named width or precision still reads its binding before a format type marker."""
    content = f"pub fn render({parameters}) -> String {{ {body} }}\n"
    assert _check(content) == ()


_TYPE_MARKERS = ("x", "#x", "X", "o", "b", "e", "E", "p")


@pytest.mark.parametrize("marker", _TYPE_MARKERS)
def test_rust_format_type_marker_does_not_read_a_same_named_parameter(marker: str) -> None:
    """A bare type marker never spells the ``name$`` a named width requires."""
    name = marker.removeprefix("#")
    content = (
        f'pub fn render(value: &u32, {name}: u32) -> String {{ format!("{{value:{marker}}}") }}\n'
    )
    findings = [f for f in _check(content) if f.rule == "unused.parameter"]
    assert [(finding.rule, finding.line) for finding in findings] == [("unused.parameter", 1)]


@pytest.mark.parametrize("marker", _TYPE_MARKERS)
def test_rust_format_type_marker_does_not_read_a_same_named_function(marker: str) -> None:
    """A bare type marker never consumes a same-named private function."""
    name = marker.removeprefix("#")
    content = (
        f"fn {name}() -> u32 {{ 1 }}\n"
        f'pub fn render(value: &u32) -> String {{ format!("{{value:{marker}}}") }}\n'
    )
    findings = [f for f in _check(content) if f.rule == "unused.function"]
    assert [(finding.rule, finding.line) for finding in findings] == [("unused.function", 1)]


@pytest.mark.parametrize(
    ("body", "parameters"),
    [
        ('format!("{value:}>width$}")', "value: u32, width: usize"),
        ('format!("{value:}^.decimals$}")', "value: f64, decimals: usize"),
        (
            'format!("{value:}>width$.decimals$}")',
            "value: f64, width: usize, decimals: usize",
        ),
    ],
)
def test_rust_right_brace_fill_reads_its_named_width_and_precision(
    body: str, parameters: str
) -> None:
    """A right brace used as the fill character does not end the placeholder early."""
    content = f"pub fn render({parameters}) -> String {{ {body} }}\n"
    assert _check(content) == ()


def test_rust_left_brace_fill_still_reads_its_named_width() -> None:
    content = 'pub fn render(value: u32, width: usize) -> String { format!("{value:{>width$}") }\n'
    assert _check(content) == ()


def test_rust_escapes_after_a_right_brace_fill_read_no_binding() -> None:
    content = (
        "pub fn render(value: u32, literal: u32) -> String "
        '{ format!("{value:}>6}}} {{{{literal}}}}") }\n'
    )
    findings = [f for f in _check(content) if f.rule == "unused.parameter"]
    assert [(finding.rule, finding.line) for finding in findings] == [("unused.parameter", 1)]


def test_rust_right_brace_fill_keeps_the_serialization_payload_slot() -> None:
    """The payload reader still ignores a named width whose fill is a right brace."""
    content = (
        "pub fn go(msg: &str) {\n"
        "    let encoded = serde_json::to_string(&1);\n"
        '    println!("{msg:}>width$}", width = encoded);\n'
        "}\n"
    )
    findings = _rules(content, Policy(), "type.broad")
    assert [(f.line, f.column) for f in findings] == [(2, 19)]


def test_rust_escaped_braces_do_not_read_a_binding() -> None:
    content = 'pub fn render(value: u32) -> String { format!("{{value}}") }\n'
    findings = [f for f in _check(content) if f.rule == "unused.parameter"]
    assert [finding.line for finding in findings] == [1]


def test_rust_dynamic_format_name_is_not_a_serialization_payload_slot() -> None:
    """A width name selecting a named argument never makes that argument an output.

    The fixture spells a type error on purpose: it is the only shape that tells the
    read-side width interpretation apart from the serializer's payload detection.
    """
    content = (
        "pub fn go(msg: &str) {\n"
        "    let encoded = serde_json::to_string(&1);\n"
        '    println!("{msg:width$}", width = encoded);\n'
        "}\n"
    )
    findings = _rules(content, Policy(), "type.broad")
    assert [(f.line, f.column) for f in findings] == [(2, 19)]


@pytest.mark.parametrize(
    ("arguments", "body", "permitted"),
    [
        ([1], 'vendor::publish!("tag", payload.len());', False),
        ([1], "vendor::publish!(payload);", False),
        ([0], 'vendor::publish!("{}", payload);', True),
        ([0], "vendor::publish!(payload);", True),
        ([0], 'vendor::publish!("tag", payload);', False),
        ([1], 'vendor::publish!("tag", payload);', True),
    ],
)
def test_rust_configured_macro_slots_count_after_the_format_string(
    arguments: list[int], body: str, permitted: bool
) -> None:
    policy = Policy.model_validate_json(
        '{"checkers": {"type.broad": {"encoding": {"outputs": [{"call": '
        '"vendor::publish", "arguments": ' + repr(arguments).replace("'", '"') + "}]}}}}"
    )
    content = (
        "struct User;\n"
        "pub fn run(user: &User) -> Result<(), Box<dyn std::error::Error>> { "
        "let payload = serde_json::to_string(&user)?; " + body + " Ok(()) }\n"
    )
    assert (len(_rules(content, policy, "type.broad")) == 0) is permitted


@pytest.mark.parametrize(
    "body",
    [
        "assert!(!true);",
        "assert_eq!(-1, 1);",
        "assert_eq!(pick::<u8, u8>(1), 2);",
        "assert!(value != value);",
        "assert!(first == second);",
        "assert_ne!(value, value);",
        "assert_eq!(value, 1);",
    ],
)
def test_rust_non_mirrored_assertions_are_not_tautologies(body: str) -> None:
    content = (
        "#[test]\nfn checks() { let (value, first, second) = (1, 1, 2); " + body + " }\n"
        "fn pick<A, B>(input: A) -> A { input }\n"
    )
    findings = _check(content, path="tests/sample.rs")
    assert not [f for f in findings if f.rule in {"test.tautology", "test.vacuous"}]


@pytest.mark.parametrize(
    "body",
    [
        "assert!(value == value);",
        "debug_assert!(value == value);",
        "assert_eq!(pick::<u8, u8>(value), pick::<u8, u8>(value));",
        "assert!(true);",
        "assert_eq!(-1, -1);",
    ],
)
def test_rust_mirrored_assertions_remain_tautologies(body: str) -> None:
    content = (
        "#[test]\nfn checks() { let value = 1; " + body + " }\n"
        "fn pick<A, B>(input: A) -> A { input }\n"
    )
    findings = _rules(content, Policy(), "test.tautology", path="tests/sample.rs")
    assert [(f.line, f.column) for f in findings] == [(2, 30)]


def test_rust_declared_wrapper_keeps_field_ownership() -> None:
    content = (
        "struct P { size: usize }\n"
        "struct Wrap<T> { size: usize, inner: T }\n"
        "impl P { pub fn get(h: &Wrap<Self>) -> usize { h.size } }\n"
        "pub fn run() { let w = Wrap { size: 1, inner: P { size: 2 } }; "
        "let _value = P::get(&w); let _ = w.inner; }\n"
    )
    assert [(f.line, f.column) for f in _check(content) if f.rule == "unused.field"] == [(1, 12)]


def test_rust_standard_wrapper_keeps_the_impl_type_as_owner() -> None:
    content = (
        "struct P { size: usize }\n"
        "impl P { pub fn get(h: &Option<Self>) -> usize { h.size } }\n"
        "pub fn run() { let p = P { size: 1 }; let _value = p.get(&Some(P { size: 2 })); }\n"
    )
    assert [f for f in _check(content) if f.rule == "unused.field"] == []


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (
            "fn h() -> i32 { 1 }\npub fn run() { crate::h(); }\n",
            [(2, 16)],
        ),
        (
            "fn h() -> i32 { 1 }\npub fn run() { self::h(); }\n",
            [(2, 16)],
        ),
        (
            "fn b() -> i32 { 1 }\nmod inner { pub fn run() { super::b(); } }\n"
            "pub fn main() { let _value = inner::run(); }\n",
            [(2, 28)],
        ),
        (
            "fn h() -> i32 { 1 }\nmod m { use super::h as g; pub fn run() { g(); } }\n"
            "pub fn main() { let _value = m::run(); }\n",
            [(2, 43)],
        ),
        (
            "fn h() -> i32 { 1 }\nmod m { use super::{h}; pub fn run() { h(); } }\n"
            "pub fn main() { let _value = m::run(); }\n",
            [(2, 40)],
        ),
        (
            "fn a() -> i32 { 1 }\nmod m { pub mod n { pub fn f() { super::super::a(); } } }\n"
            "pub fn main() { m::n::f(); }\n",
            [(2, 34)],
        ),
    ],
)
def test_rust_module_paths_resolve_to_the_called_declaration(
    content: str, expected: list[tuple[int, int]]
) -> None:
    findings = _check(content)
    assert [(f.line, f.column) for f in findings if f.rule == "unused.return"] == expected
    assert not [f for f in findings if f.rule == "unused.function"]


def test_rust_inner_module_self_path_hits_the_inner_declaration() -> None:
    content = (
        "fn h() -> i32 { 1 }\n"
        "mod m { fn h() -> i32 { 2 } pub fn run() { let _value = self::h(); } }\n"
        "pub fn main() { let _value = h(); m::run(); }\n"
    )
    assert _check(content) == ()


def test_rust_root_level_super_path_is_conservatively_exempt() -> None:
    content = "fn a() -> i32 { 1 }\npub fn run() { super::a(); }\n"
    findings = _check(content)
    assert [f for f in findings if f.rule == "unused.function"] == []
    assert [f for f in findings if f.rule == "unused.return"] == []


def test_rust_external_module_exempts_module_level_declarations_only() -> None:
    private_field = "mod child;\nstruct S { value: i32 }\npub fn run() {}\n"
    assert [f for f in _check(private_field) if f.rule == "unused.field"] == []
    nested = "mod child;\npub fn run() { fn local_dead() {} }\n"
    assert [(f.rule, f.line, f.column) for f in _check(nested)] == [("unused.function", 2, 19)]
    closure = "mod child;\npub fn run() { let dead = || {}; }\n"
    assert [(f.rule, f.line, f.column) for f in _check(closure)] == [("unused.function", 2, 20)]
    method = "mod child;\nstruct S;\nimpl S { fn helper(&self) {} }\n"
    assert [f for f in _check(method) if f.rule == "unused.function"] == []


def test_rust_inline_module_constants_are_not_fields() -> None:
    content = (
        "pub mod config { pub const TIMEOUT: u64 = 30; pub static LIMIT: u64 = 3; }\n"
        "pub fn run() {}\n"
    )
    assert [f for f in _check(content) if f.rule == "unused.field"] == []


@pytest.mark.parametrize(
    ("content", "reported"),
    [
        (
            "struct P { v: i32 }\npub fn run(p: P) { match p { P { v: 0 } => {}, _ => {} } }\n",
            False,
        ),
        (
            "struct P { v: Option<i32> }\npub fn run(p: P) { if let P { v: Some(_) } = p {} }\n",
            False,
        ),
        (
            "struct P { v: Option<i32> }\npub fn run(p: P) { if let P { v: bound } = p {} }\n",
            False,
        ),
        ("struct P { v: Option<i32> }\npub fn run(p: P) { let P { v: _ } = p; }\n", True),
    ],
)
def test_rust_struct_pattern_reads_every_bound_subpattern(content: str, reported: bool) -> None:
    findings = [f for f in _check(content) if f.rule == "unused.field"]
    assert bool(findings) is reported


def test_rust_struct_pattern_wildcard_reads_no_field() -> None:
    content = (
        "struct Q { value: i32, other: i32 }\npub fn run(q: Q) { let Q { value: _, .. } = q; }\n"
    )
    findings = [f for f in _check(content) if f.rule == "unused.field"]
    assert [(f.line, f.column) for f in findings] == [(1, 12), (1, 24)]


@pytest.mark.parametrize(
    ("body", "reported"),
    [
        ("let f = || { return (1); }; f();", True),
        ("let f = || { return i(); }; f();", True),
        ("let f = || { return *&(); }; f();", False),
        ("let f = || { untracked() }; f();", False),
        ("let f = || { () }; f();", False),
        ("let f = || { helper() }; f();", True),
    ],
)
def test_rust_return_values_require_proven_expressions(body: str, reported: bool) -> None:
    content = (
        "fn i() -> i32 { 1 }\nfn helper() -> i32 { 1 }\nfn untracked() {}\n"
        "pub fn run() { " + body + " }\n"
    )
    findings = [f for f in _check(content) if f.rule == "unused.return"]
    assert bool(findings) is reported


def test_rust_parenthesized_stream_receiver_is_terminal() -> None:
    content = (
        "use std::io::Write;\n"
        "pub fn run() -> Result<(), Box<dyn std::error::Error>> { "
        "let bytes = serde_json::to_vec(&1)?; "
        "(&mut std::io::stdout()).write_all(&bytes)?; Ok(()) }\n"
    )
    assert _rules(content, Policy(), "type.broad") == []


def test_rust_explicit_write_requires_a_proven_stream_receiver() -> None:
    permitted = (
        "pub fn run() -> Result<(), Box<dyn std::error::Error>> { "
        "let bytes = serde_json::to_vec(&1)?; "
        "std::io::Write::write_all(&mut std::io::stdout(), &bytes)?; Ok(()) }\n"
    )
    assert _rules(permitted, Policy(), "type.broad") == []
    memory = (
        "pub fn run() -> Result<(), Box<dyn std::error::Error>> { "
        "let bytes = serde_json::to_vec(&1)?; "
        "std::io::Write::write_all(&mut Vec::new(), &bytes)?; Ok(()) }\n"
    )
    assert len(_rules(memory, Policy(), "type.broad")) == 1
    writeln = (
        "pub fn run() -> Result<(), Box<dyn std::error::Error>> { "
        "let bytes = serde_json::to_vec(&1)?; "
        "std::io::stdout().writeln(&bytes)?; Ok(()) }\n"
    )
    assert len(_rules(writeln, Policy(), "type.broad")) == 1


@pytest.mark.parametrize(
    ("body", "permitted"),
    [
        ('let s = serde_json::to_string(&1).unwrap(); println!("{s}");', True),
        ('let s = serde_json::to_string(&1).expect("boom"); println!("{s}");', True),
        (
            "let bytes = serde_json::to_vec(&1)?; "
            'std::fs::File::create("x").unwrap().write_all(&bytes)?;',
            True,
        ),
        (
            "let bytes = serde_json::to_vec(&1)?; "
            'let mut f = std::fs::File::create("x").unwrap(); f.write_all(&bytes)?;',
            True,
        ),
        ("let n = serde_json::to_string(&1).unwrap().len(); let _n = n;", False),
    ],
)
def test_rust_unwrap_and_expect_are_transparent(body: str, permitted: bool) -> None:
    content = (
        "use std::io::Write;\npub fn run() -> Result<(), Box<dyn std::error::Error>> { "
        + body
        + " Ok(()) }\n"
        if "?" in body
        else "pub fn run() { " + body + " }\n"
    )
    assert (_rules(content, Policy(), "type.broad") == []) is permitted


def test_rust_closure_parameters_count_by_top_level_pattern() -> None:
    content = (
        "pub fn run() { let f = |(a, b), (c, d)| a + b + c + d; let _value = f((1, 2), (3, 4)); }\n"
    )
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(parameters=1)))
    findings = _rules(content, policy, "size.parameters")
    assert [(f.line, f.column) for f in findings] == [(1, 24)]
    assert "is 2;" in findings[0].message


def test_rust_control_statements_count_in_blocks() -> None:
    content = "fn foo() {}\npub fn run() { if true {} foo(); }\n"
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(statements=1)))
    findings = _rules(content, policy, "size.statements")
    assert [(f.line, f.column) for f in findings] == [(2, 1)]
    assert "is 2;" in findings[0].message


def test_rust_import_evidence_is_expanded_once_per_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each session expands a snapshot once and owns the evidence itself."""
    from tree_sitter import Node

    from pluvy.analysis.session import AnalysisSession, SemanticBinding
    from pluvy.languages.rust import imports as rust_imports
    from pluvy.languages.rust.plugin import RustLanguage
    from pluvy.languages.rust.semantic_syntax import RustSemanticSyntax

    calls: list[int] = []
    original = rust_imports._expand_use

    def counted(argument: Node) -> tuple[rust_imports.UseEntry, ...]:
        calls.append(argument.id)
        return original(argument)

    monkeypatch.setattr(rust_imports, "_expand_use", counted)
    use_list = ", ".join(f"name{index}" for index in range(20))
    body = (
        "use serde_json::{" + use_list + "};\n"
        "pub fn run(" + ", ".join(f"v{index}: serde_json::Value" for index in range(40)) + ") {}\n"
    )
    assert _check(body)
    assert len(calls) == 1

    parser = RustLanguage().parser
    composed = RustSemanticSyntax()
    binding = SemanticBinding(parser, composed)
    sources = tuple(Source(f"module{index}.rs", body.encode(), Language.RUST) for index in range(2))
    first = AnalysisSession(Policy())
    first.prepare(sources, {Language.RUST: binding})
    assert len(calls) == 3
    first_context = first.context(sources[0], parser)
    first_syntax = first_context.require_index().syntax
    assert isinstance(first_syntax, RustSemanticSyntax)
    assert first_syntax is not composed
    assert first_syntax.import_evidence(first_context) is first_syntax.import_evidence(
        first_context
    )
    second = AnalysisSession(Policy())
    second.prepare(sources, {Language.RUST: binding})
    assert len(calls) == 5
    second_syntax = second.context(sources[0], parser).require_index().syntax
    assert second_syntax is not first_syntax
    assert not composed._imports


def test_rust_extern_crate_alias_keeps_only_its_module_symbol() -> None:
    """The index keeps the crate symbol, while a value lookup skips it."""
    from pluvy.analysis.session import AnalysisSession, SemanticBinding
    from pluvy.languages.rust.plugin import RustLanguage
    from pluvy.languages.rust.semantic_syntax import RustSemanticSyntax
    from pluvy.parsing.treesitter import walk

    content = (
        "fn k() -> i32 { 1 }\n"
        "pub fn run() { extern crate core as k; k::ptr::null::<i32>(); k(); }\n"
    )
    parser = RustLanguage().parser
    source = Source("Example.rs", content.encode(), Language.RUST)
    session = AnalysisSession(Policy())
    session.prepare((source,), {Language.RUST: SemanticBinding(parser, RustSemanticSyntax())})
    index = session.context(source, parser).require_index()
    declaration = next(
        node for node in walk(index.context.root) if node.type == "extern_crate_declaration"
    )
    scope = index.locations[declaration.id]
    module = index.lookup("k", scope)
    assert module is not None and module.kind == "import" and not module.binds_value
    value = index.lookup("k", scope, value=True)
    assert value is not None and value.kind == "function"


def test_rust_extern_crate_alias_is_not_a_value_reference() -> None:
    """A bare value reference skips the crate alias and reaches the same-named function."""
    content = "fn k() -> i32 { 17 }\npub fn f() { extern crate core as k; k(); }\n"
    findings = _check(content)
    assert [(f.rule, f.line, f.column) for f in findings] == [("unused.return", 2, 38)]


def test_rust_turbofish_calls_resolve_without_losing_boundary_evidence() -> None:
    unresolved = (
        "struct User;\nfn decode<T>(input: &str) -> T { consume(input) }\n"
        "fn consume<T>(_input: &str) -> T { unimplemented!() }\n"
        'pub fn run() { let _value = decode::<User>("x"); }\n'
    )
    assert [f for f in _check(unresolved) if f.rule == "unused.function"] == []
    policy = Policy(third_party_modules=("vendor_api",))
    concrete = (
        "struct User;\npub fn run() -> User { vendor_api::Client::fetch::<User>().unwrap() }\n"
    )
    assert _rules(concrete, policy, "type.boundary") == []
    erased = (
        "use serde_json::Value as Json;\n"
        "pub fn run() -> usize { vendor_api::Client::fetch::<Json>().len() }\n"
    )
    assert [(f.rule, f.line, f.column) for f in _rules(erased, policy, "type.boundary")] == [
        ("type.boundary", 2, 25)
    ]


def _configured(*modules: str) -> Policy:
    return Policy(third_party_modules=modules)


def test_rust_configured_crate_roots_are_order_independent() -> None:
    content = (
        "pub fn a() -> String { alpha_api::Client::fetch() }\n"
        "pub fn b() -> String { beta_api::Client::fetch() }\n"
    )
    forward = _rules(content, _configured("alpha_api", "beta_api"), "type.boundary")
    reverse = _rules(content, _configured("beta_api", "alpha_api"), "type.boundary")
    assert [(f.line, f.column) for f in forward] == [(1, 24), (2, 24)]
    assert [(f.line, f.column) for f in reverse] == [(1, 24), (2, 24)]


def test_rust_wildcard_import_keeps_the_direct_path_identity() -> None:
    content = (
        "use serde_json::value::*;\n"
        "pub fn run(value: u32) -> Result<(), Box<dyn std::error::Error>> { "
        "let _encoded = serde_json::to_string(&value)?; Ok(()) }\n"
    )
    assert [(f.line, f.column) for f in _rules(content, Policy(), "type.broad")] == [(2, 83)]


@pytest.mark.parametrize(
    "order", [("serde_json",), ("serde_json", "vendor_api"), ("vendor_api", "serde_json")]
)
def test_rust_configured_encoder_crate_reports_boundary_and_broad(order: tuple[str, ...]) -> None:
    content = (
        "pub fn run(value: u32) -> Result<String, serde_json::Error> "
        "{ serde_json::to_string(&value) }\n"
    )
    findings = _rules(content, _configured(*order), "type.broad")
    boundary = _rules(content, _configured(*order), "type.boundary")
    assert [(f.line, f.column) for f in findings] == [(1, 63)]
    assert [(f.line, f.column) for f in boundary] == [(1, 63)]


@pytest.mark.parametrize(
    ("call", "reported"),
    [
        ('std::fs::File::create("x").unwrap(1)', True),
        ('std::fs::File::create("x").expect()', True),
        ('std::fs::File::create("x").expect("a", "b")', True),
        ('std::fs::File::create("x").unwrap()', False),
        ('std::fs::File::create("x").expect("m")', False),
    ],
)
def test_rust_transparent_calls_require_matching_arity(call: str, reported: bool) -> None:
    content = (
        "use std::io::Write;\n"
        "pub fn run() -> Result<(), Box<dyn std::error::Error>> { "
        "let bytes = serde_json::to_vec(&1)?; " + call + ".write_all(&bytes)?; Ok(()) }\n"
    )
    findings = _rules(content, Policy(), "type.broad")
    assert bool(findings) is reported
    assert not findings or findings[0].line == 2


@pytest.mark.parametrize(
    ("call", "reported"),
    [
        ("p.expect(msg())", False),
        ('p.expect("m".trim())', False),
        ('p.expect("m")', False),
        ("p.unwrap()", False),
        ("p.unwrap(1)", True),
        ("p.expect()", True),
        ('p.expect("a", "b")', True),
    ],
)
def test_rust_macro_transparent_calls_count_top_level_arguments(call: str, reported: bool) -> None:
    content = (
        'struct User;\nfn msg() -> &\'static str { "reason" }\n'
        "pub fn run(user: &User) { let p = serde_json::to_string(&user); "
        'println!("{}", ' + call + "); }\n"
    )
    assert bool(_rules(content, Policy(), "type.broad")) is reported


@pytest.mark.parametrize(
    ("body", "reported"),
    [
        ('let _s = format!("{payload}"); println!("{}", payload);', True),
        ('{ let payload = 1; println!("{payload}"); }', True),
        ('payload = String::new(); println!("{payload}");', True),
        ('println!("{payload}");', False),
        ('println!("{payload:?}");', False),
        ('println!(concat!("{}"), "{payload}");', True),
        ('println!("{p}", p = payload);', False),
        ('println!("{}", (payload));', False),
        ('println!("{}", ((payload)));', False),
        ('println!("{}", &mut payload);', False),
    ],
)
def test_rust_inline_capture_rules(body: str, reported: bool) -> None:
    mutable = (
        "let mut payload"
        if body.startswith("payload =") or "&mut payload" in body
        else "let payload"
    )
    content = (
        "struct User;\n"
        "fn send(_value: String) {}\n"
        "pub fn run(user: &User) -> Result<(), Box<dyn std::error::Error>> { "
        + mutable
        + " = serde_json::to_string(&user)?; "
        + body
        + " Ok(()) }\n"
    )
    assert bool(_rules(content, Policy(), "type.broad")) is reported


@pytest.mark.parametrize(
    ("body", "reported"),
    [
        ('println!("{:?}", [payload]);', True),
        ('println!("{}", [payload][0]);', True),
        ('println!("{}", (&payload));', False),
        ('println!("{msg}", msg=(payload));', False),
        ('println!("{}", payload);', False),
    ],
)
def test_rust_macro_arguments_strip_only_reviewed_wrappers(body: str, reported: bool) -> None:
    content = (
        "struct User;\n"
        "pub fn run(user: &User) -> Result<(), Box<dyn std::error::Error>> { "
        "let payload = serde_json::to_string(&user)?; " + body + " Ok(()) }\n"
    )
    assert bool(_rules(content, Policy(), "type.broad")) is reported


@pytest.mark.parametrize(
    ("mutable", "body", "reported"),
    [
        ("", 'println!("{:?}", (payload,));', True),
        ("", 'println!("{msg:?}", msg=(payload,));', True),
        ("mut ", 'println!("{msg:?}", msg=&mut payload);', False),
        ("mut ", 'println!("{}", &mut payload);', False),
        ("", 'println!("{msg}", msg=(payload));', False),
    ],
)
def test_rust_macro_arguments_keep_tuple_and_borrow_shape(
    mutable: str, body: str, reported: bool
) -> None:
    """A one-element tuple is derived data while a complete borrow stays transparent."""
    content = (
        "struct User;\n"
        "pub fn run(user: &User) -> Result<(), Box<dyn std::error::Error>> { "
        "let " + mutable + "payload = serde_json::to_string(&user)?; " + body + " Ok(()) }\n"
    )
    assert bool(_rules(content, Policy(), "type.broad")) is reported


def test_rust_inline_capture_follows_the_declaration_visible_at_the_capture() -> None:
    """An inner capture consumes the latest binding, and a branch binding stays local."""
    shadowed = (
        "pub fn run() -> Result<(), Box<dyn std::error::Error>> { let p = 0; "
        'let p = serde_json::to_string(&1)?; let _s = format!("{p}"); println!("{}", p); '
        "Ok(()) }\n"
    )
    assert len(_rules(shadowed, Policy(), "type.broad")) == 1
    branched = (
        "pub fn run() -> Result<(), Box<dyn std::error::Error>> { "
        "let p = serde_json::to_string(&1)?; "
        'if let Some(p) = Some(1) { let _s = format!("{p}"); } println!("{}", p); Ok(()) }\n'
    )
    assert _rules(branched, Policy(), "type.broad") == []


@pytest.mark.parametrize(
    ("body", "reported"),
    [
        (
            '{ let payload = 1; let _s = format!("{payload}"); } println!("{}", payload);',
            False,
        ),
        (
            'let a = payload; { let payload = 1; let _s = format!("{payload}"); } '
            'println!("{}", a);',
            False,
        ),
        ('{ let payload = 1; println!("{payload}"); }', True),
        ('let _s = format!("{payload}"); println!("{}", payload);', True),
    ],
)
def test_rust_inline_capture_resolves_the_captured_declaration(body: str, reported: bool) -> None:
    content = (
        "struct User;\n"
        "pub fn run(user: &User) -> Result<(), Box<dyn std::error::Error>> { "
        "let payload = serde_json::to_string(&user)?; " + body + " Ok(()) }\n"
    )
    assert bool(_rules(content, Policy(), "type.broad")) is reported


@pytest.mark.parametrize(
    ("encoder", "body", "reported"),
    [
        ("to_string", 'println!("{}", &payload[..1]);', True),
        ("to_vec", 'println!("{}", payload[0]);', True),
        ("to_vec", 'println!("{:?}", payload);', False),
        ("to_string", "vendor::publish!(tag::<Option<u8>, u32>(), payload);", False),
    ],
)
def test_rust_macro_argument_groups_keep_derived_values(
    encoder: str, body: str, reported: bool
) -> None:
    policy = Policy.model_validate_json(
        '{"checkers": {"type.broad": {"encoding": {"outputs": [{"call": '
        '"vendor::publish", "arguments": [1]}]}}}}'
    )
    content = (
        "fn tag<A, B>() -> u32 { 0 }\n"
        "struct User;\n"
        "pub fn run(user: &User) -> Result<(), Box<dyn std::error::Error>> { "
        "let payload = serde_json::" + encoder + "(&user)?; " + body + " Ok(()) }\n"
    )
    assert bool(_rules(content, policy, "type.broad")) is reported


@pytest.mark.parametrize(
    ("body", "reported"),
    [
        ("vendor::publish!(tag::<Vec<Vec<u8>>, u32>(), payload);", False),
        ("vendor::publish!(tag::/* reviewed */<Vec<Vec<u8>>, u32>(), payload);", False),
        ("vendor::publish!(payload, tag::<Vec<Vec<u8>>, u32>());", True),
    ],
)
def test_rust_nested_turbofish_keeps_one_macro_argument(body: str, reported: bool) -> None:
    policy = Policy.model_validate_json(
        '{"checkers": {"type.broad": {"encoding": {"outputs": [{"call": '
        '"vendor::publish", "arguments": [1]}]}}}}'
    )
    content = (
        "fn tag<A, B>() -> u32 { 0 }\n"
        "struct User;\n"
        "pub fn run(user: &User) -> Result<(), Box<dyn std::error::Error>> { "
        "let payload = serde_json::to_string(&user)?; " + body + " Ok(()) }\n"
    )
    assert bool(_rules(content, policy, "type.broad")) is reported


def test_rust_local_module_shadowing_follows_the_path_scope() -> None:
    nested = (
        "mod a { pub mod serde_json { pub fn to_string() -> String { String::new() } } "
        "use serde_json::to_string; pub fn f() { let _encoded = to_string(); } }\n"
        "pub fn run() { a::f(); }\n"
    )
    assert _rules(nested, Policy(), "type.broad") == []
    root = (
        "mod a { pub mod serde_json { pub fn to_string() -> String { String::new() } } }\n"
        "use serde_json::to_string;\n"
        "pub fn run() -> Result<(), Box<dyn std::error::Error>> { "
        "let _encoded = to_string(&1)?; Ok(()) }\n"
    )
    assert [(f.line, f.column) for f in _rules(root, Policy(), "type.broad")] == [(3, 73)]


@pytest.mark.parametrize(
    ("content", "rule", "expected"),
    [
        (
            "mod std { pub mod io { pub fn stdout() -> Vec<u8> { Vec::new() } } }\n"
            "use ::std::io::Write;\n"
            "pub fn run() -> Result<(), Box<dyn ::std::error::Error>> { "
            "let bytes = serde_json::to_vec(&1)?; "
            "::std::io::stdout().write_all(&bytes)?; Ok(()) }\n",
            "type.broad",
            [],
        ),
        (
            "pub fn run() -> String { ::vendor_api::Client::fetch() }\n",
            "type.boundary",
            [(1, 26)],
        ),
        (
            "pub fn run(value: u32) -> Result<(), Box<dyn std::error::Error>> { "
            "let _encoded = ::serde_json::to_string(&value)?; Ok(()) }\n",
            "type.broad",
            [(1, 83)],
        ),
    ],
)
def test_rust_leading_absolute_paths_are_external(
    content: str, rule: str, expected: list[tuple[int, int]]
) -> None:
    findings = _rules(content, _configured("vendor_api"), rule)
    assert [(f.line, f.column) for f in findings] == expected


@pytest.mark.parametrize(
    "annotation",
    [
        "serde_json::Value",
        "::serde_json::Value",
        "sj::Value",
        "serde_json /*note*/ :: Value",
        "Json",
    ],
)
def test_rust_dictionary_paths_match_the_type_rule_identity(annotation: str) -> None:
    """Every spelling of the erased value keeps the type-rule identity.

    A path the file cannot confirm through an inline module carries no type evidence, so the
    callback ingress keeps no boundary finding for any spelling; the broad marker still
    follows every spelling, and the turbofish argument keeps its own report.
    """
    use = "use vendor_api::Client;\nuse serde_json as sj;\nuse serde_json::Value as Json;\n"
    turbofish = use + ("pub fn run() -> usize { Client::fetch::<" + annotation + ">().len() }\n")
    findings = _rules(turbofish, _configured("vendor_api::Client"), "type.boundary")
    assert [(f.rule, f.line, f.column) for f in findings] == [("type.boundary", 4, 25)]
    assert _rules(turbofish, _configured("vendor_api::Client"), "type.broad")
    callback = use + (
        "use std::mem::drop as send;\n"
        "pub fn run() { Client::subscribe(|value: " + annotation + "| { send(value); }); }\n"
    )
    callbacks = _rules(callback, _configured("vendor_api::Client"), "type.boundary")
    assert [(f.line, f.column) for f in callbacks] == []


def test_rust_module_path_reads_follow_the_declaration() -> None:
    content = (
        "fn h() -> i32 { 1 }\n"
        "mod inner { fn h() -> i32 { 2 } pub fn a() { let _value = crate::h(); } }\n"
        "pub fn main() { let _value = inner::a(); }\n"
    )
    findings = _check(content)
    assert [(f.rule, f.line, f.column) for f in findings] == [("unused.function", 2, 16)]


@pytest.mark.parametrize(
    "content",
    [
        "fn h() -> i32 { 1 }\nuse super::h as g;\npub fn run() { g(); }\n",
        "fn h() -> i32 { 1 }\nmod m { pub fn f() { super::super::h(); } }\n"
        "pub fn main() { m::f(); }\n",
    ],
)
def test_rust_paths_beyond_the_file_root_stay_unresolved(content: str) -> None:
    findings = _check(content)
    assert not [f for f in findings if f.rule == "unused.return"]


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (
            "fn h() {}\nmod m { pub fn h() -> i32 { 1 } "
            "mod sub { use super::{h as alias}; pub fn go() { alias(); } } }\n",
            [("unused.function", 1, 4), ("unused.return", 2, 82)],
        ),
        (
            "fn h() {}\nmod m { pub fn h() -> i32 { 1 } }\n"
            "mod sub { use crate::m::h as alias; pub fn go() { alias(); } }\n",
            [("unused.function", 1, 4), ("unused.return", 3, 51)],
        ),
        (
            "mod m { pub fn h() -> i32 { 1 } }\n"
            "mod sub { use crate::m::h as mh; pub fn go() { mh(); } }\n"
            "pub fn main() { sub::go(); }\n",
            [("unused.return", 2, 48)],
        ),
    ],
)
def test_rust_alias_imports_resolve_to_the_declaration(
    content: str, expected: list[tuple[str, int, int]]
) -> None:
    assert [(f.rule, f.line, f.column) for f in _check(content)] == expected


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (
            "fn h() -> i32 { 1 }\npub fn go() { use crate::h as k; k(); }\n",
            [("unused.return", 2, 34)],
        ),
        (
            "fn h() {}\npub fn go() { use crate::h as k; let _v = k(); }\n",
            [],
        ),
        (
            "fn h() -> i32 { 1 }\nuse crate::h as k;\npub fn go() { let k = || (); k(); }\n",
            [],
        ),
        (
            "fn h() -> i32 { 1 }\nuse crate::h as k;\npub fn go() { k(); }\n",
            [("unused.return", 3, 15)],
        ),
        (
            "fn h(h: i32) -> i32 { h }\npub fn go() { crate::h(1); }\n",
            [("unused.return", 2, 15)],
        ),
        (
            "fn h(h: i32) { let _v = h; }\npub fn go() { let _x = crate::h(1); }\n",
            [],
        ),
        (
            "fn h(h: i32) -> i32 { h }\npub fn go(h: i32) { crate::h(h); }\n",
            [("unused.return", 2, 21)],
        ),
        (
            "fn h(h: i32) -> i32 { h }\nuse crate::h as k;\npub fn go() { k(1); }\n",
            [("unused.return", 3, 15)],
        ),
        (
            "fn h() -> i32 { 1 }\nuse crate::h as k;\npub fn go(k: fn()) { k(); }\n",
            [],
        ),
        (
            "fn h() -> i32 { 1 }\nuse crate::h as k;\npub fn go() { fn k() {} k(); }\n",
            [],
        ),
        (
            "fn h() -> i32 { 1 }\nuse crate::h as k;\n"
            "pub fn go() { if let Some(k) = None::<fn()> { k(); } }\n",
            [],
        ),
    ],
)
def test_rust_calls_follow_the_binding_visible_at_the_call_site(
    content: str, expected: list[tuple[str, int, int]]
) -> None:
    findings = [f for f in _check(content) if f.rule == "unused.return"]
    assert [(f.rule, f.line, f.column) for f in findings] == expected


@pytest.mark.parametrize(
    ("body", "reported"),
    [
        ("let f = || -1; f();", True),
        ("let f = || 3 + 4; f();", True),
        ("let f = || { return -1; }; f();", True),
        ("let f = || { return (/*note*/1); }; f();", True),
        ("let f = || (); f();", False),
        ("let f = || { return *&(); }; f();", False),
        ("let value = 1; let f = || value; f();", False),
        ("let f = || if true { 1 } else { 2 }; f();", False),
    ],
)
def test_rust_return_values_cover_value_expressions(body: str, reported: bool) -> None:
    content = "pub fn run() { " + body + " }\n"
    assert bool([f for f in _check(content) if f.rule == "unused.return"]) is reported


def test_rust_return_values_follow_the_resolved_callee() -> None:
    content = (
        "fn h() {}\nmod m { pub fn h() -> i32 { 1 } }\npub fn run() { let g = || h(); g(); }\n"
    )
    assert not [f for f in _check(content) if f.rule == "unused.return"]


@pytest.mark.parametrize(
    ("content", "reported"),
    [
        (
            "fn outer() { fn inner() -> i32 { return 1; } let _v = inner(); }\n"
            "pub fn main() { outer(); }\n",
            False,
        ),
        (
            "struct P;\nimpl P { fn n(&self) -> i32 { 1 } }\n"
            "pub fn main() { let p = P; let g = || p.n(); g(); }\n",
            False,
        ),
        ("pub fn main() { let g = || || 1; g(); }\n", True),
        (
            "fn h() -> i32 { 1 }\npub fn main() { let g = || 1 + h(); g(); }\n",
            True,
        ),
        ("fn h() -> (/* reviewed */) { }\npub fn main() { h(); }\n", False),
        (
            "fn outer() { let _v = 1; let _ = _v; }\npub fn main() { outer(); }\n",
            False,
        ),
        (
            "struct P;\nimpl P { fn n(&self) -> i32 { 1 } }\n"
            "pub fn main() { let p = P; let g = || p.n() + 1; g(); }\n",
            False,
        ),
        (
            "struct P;\nimpl P { fn n<T>(&self) -> T { unimplemented!() } }\n"
            "pub fn run(p: P) { let g = || p.n::<i32>(); g(); }\n",
            False,
        ),
        (
            "fn h() -> i32 { 1 }\nuse crate::h as k;\npub fn go() { let g = || k(); g(); }\n",
            True,
        ),
        ("fn h() -> ((/* note */)) { () }\npub fn go() { h(); }\n", False),
    ],
)
def test_rust_return_evidence_stays_with_the_discarded_call(content: str, reported: bool) -> None:
    findings = [f for f in _check(content) if f.rule == "unused.return"]
    assert bool(findings) is reported


@pytest.mark.parametrize(
    ("body", "reported"),
    [
        ("assert!(first && second == first && second);", False),
        ("assert!((first < second) == (first < second));", True),
        ("assert!(first == second);", False),
        ("assert!((first == first));", True),
        ("assert!(first & second == first & second);", True),
        ("assert!(first | second == first | second);", True),
        ("assert!(first ^ second == first ^ second);", True),
    ],
)
def test_rust_assertion_mirroring_uses_the_outer_operator(body: str, reported: bool) -> None:
    content = "#[test]\nfn checks() { let (first, second) = (true, false); " + body + " }\n"
    findings = _rules(content, Policy(), "test.tautology", path="tests/sample.rs")
    assert bool(findings) is reported


@pytest.mark.parametrize(
    ("body", "reported"),
    [
        (
            "let value = Vec::<Vec<u8>>::new(); "
            "assert_eq!(pick::<Vec<Vec<u8>>, u8>(value.clone()), "
            "pick::<Vec<Vec<u8>>, u8>(value.clone()));",
            True,
        ),
        (
            "let value = 1u8; "
            "assert_eq!(pick::/* reviewed */<u8, u8>(value), "
            "pick::/* reviewed */<u8, u8>(value));",
            True,
        ),
        (
            "let value = Vec::<Vec<u8>>::new(); let other = Vec::<Vec<u8>>::new(); "
            "assert_eq!(pick::<Vec<Vec<u8>>, u8>(value), pick::<Vec<Vec<u8>>, u8>(other));",
            False,
        ),
    ],
)
def test_rust_nested_turbofish_keeps_assertion_operands_whole(body: str, reported: bool) -> None:
    content = "fn pick<A, B>(v: A) -> A { v }\n#[test]\nfn checks() { " + body + " }\n"
    findings = _rules(content, Policy(), "test.tautology", path="tests/sample.rs")
    assert bool(findings) is reported


@pytest.mark.parametrize(
    ("declaration", "call"),
    [
        ("use ::serde_json::to_string as enc;", "enc(&1)?"),
        ("use ::serde_json as ext;", "ext::to_string(&1)?"),
        ("use {::serde_json::to_string as enc};", "enc(&1)?"),
        ("use ::{serde_json::to_string as enc};", "enc(&1)?"),
        ("use ::serde_json::{to_string as enc};", "enc(&1)?"),
    ],
)
def test_rust_absolute_import_items_keep_external_identity(declaration: str, call: str) -> None:
    content = (
        "mod serde_json { pub struct Value; }\n"
        + declaration
        + "\npub fn run() -> Result<(), Box<dyn std::error::Error>> { let _ = "
        + call
        + "; Ok(()) }\n"
    )
    assert [(f.line, f.column) for f in _rules(content, Policy(), "type.broad")] == [(3, 66)]


@pytest.mark.parametrize("annotation", ["serde_json::Value", "sj::Value"])
def test_rust_local_value_type_is_not_the_erased_json_value(annotation: str) -> None:
    """A file-declared type of the erased name stays concrete while the external one erases.

    The broad marker follows the annotation's identity, so a local ``serde_json`` type is not
    erased. An annotation the file cannot confirm through an inline module carries no type
    evidence, so the callback ingress keeps no boundary finding while the turbofish argument
    still raises one.
    """
    policy = Policy(third_party_modules=("vendor_api::Client",))
    local = (
        "mod serde_json { pub struct Value; }\n"
        "use vendor_api::Client;\n"
        "use serde_json as sj;\n"
        "fn send(_value: serde_json::Value) {}\n"
    )
    callback = local + (
        "pub fn run() { Client::subscribe(|value: " + annotation + "| { send(value); }); }\n"
    )
    assert _rules(callback, policy, "type.boundary") == []
    assert _rules(callback, policy, "type.broad") == []
    turbofish = local + ("pub fn run() -> usize { Client::fetch::<" + annotation + ">().len() }\n")
    assert _rules(turbofish, policy, "type.boundary") == []
    assert _rules(turbofish, policy, "type.broad") == []
    external = (
        "use vendor_api::Client;\nuse serde_json as sj;\nuse std::mem::drop as send;\n"
        "pub fn run() { Client::subscribe(|value: " + annotation + "| { send(value); }); }\n"
    )
    assert _rules(external, policy, "type.boundary") == []
    assert [(f.line, f.column) for f in _rules(external, policy, "type.broad")] == [(4, 42)]
    external_turbofish = external + (
        "pub fn fetch() -> usize { Client::fetch::<" + annotation + ">().len() }\n"
    )
    assert [(f.line, f.column) for f in _rules(external_turbofish, policy, "type.boundary")] == [
        (5, 27)
    ]


_MIXED_PATH_LOCAL = (
    "mod vendor_api { pub struct Client; "
    "impl Client { pub fn fetch() -> String { String::new() } } }\n"
)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            "let local = vendor_api::Client::fetch(); "
            "let abs = ::vendor_api::Client::fetch(); (local, abs)",
            [(2, 83)],
        ),
        (
            "(vendor_api::Client::fetch(), ::vendor_api::Client::fetch())",
            [(2, 39), (2, 68)],
        ),
        (
            "let abs = ::vendor_api::Client::fetch(); "
            "let local = vendor_api::Client::fetch(); (local, abs)",
            [(2, 42), (2, 83)],
        ),
    ],
)
def test_rust_same_function_mixed_paths_remain_a_documented_limitation(
    body: str, expected: list[tuple[int, int]]
) -> None:
    """Pin the mixed relative and absolute path limitation of type.boundary.md.

    A configured crate root binds its crate name at the leading :: site and only
    for the statements after it, so a relative path to a same-named local `mod`
    written after that site, or inside the same expression, is still classified
    as external. The single-form cases are covered by
    test_rust_local_module_still_shadows_the_relative_crate_path and
    test_rust_local_and_absolute_paths_keep_their_own_receiver.
    """
    content = _MIXED_PATH_LOCAL + ("pub fn mixed() -> (String, String) { " + body + " }\n")
    findings = _rules(content, _configured("vendor_api"), "type.boundary")
    assert [(f.line, f.column) for f in findings] == expected


def test_rust_cross_function_mixed_paths_stay_accurate() -> None:
    """A relative path in another function is never joined to an external crate."""
    content = _MIXED_PATH_LOCAL + (
        "pub fn f() -> String { vendor_api::Client::fetch() }\n"
        "pub fn g() -> String { ::vendor_api::Client::fetch() }\n"
    )
    findings = _rules(content, _configured("vendor_api"), "type.boundary")
    assert [(f.line, f.column) for f in findings] == [(3, 24)]


@pytest.mark.parametrize(
    ("content", "options", "expected"),
    [
        (
            "pub fn run() { let f = |_, _| 0; let _value = f(1, 2); }\n",
            FunctionSizeOptions(parameters=1),
            [("size.parameters", 1, 24)],
        ),
        (
            "pub fn run() { let f = |x, _| x; let _value = f(1, 2); }\n",
            FunctionSizeOptions(parameters=1),
            [("size.parameters", 1, 24)],
        ),
        (
            "pub fn run() { let _x = {{1}}; }\n",
            FunctionSizeOptions(statements=1),
            [],
        ),
        (
            "fn foo() {}\npub fn run() { while false { foo(); } }\n",
            FunctionSizeOptions(statements=1),
            [("size.statements", 2, 1)],
        ),
        (
            "fn foo() {}\npub fn run(values: [i32; 1]) { for _value in values { foo(); } }\n",
            FunctionSizeOptions(statements=1),
            [("size.statements", 2, 1)],
        ),
        (
            "pub fn run() { let _x = if true { 1 } else { 2 }; }\n",
            FunctionSizeOptions(statements=1),
            [],
        ),
        (
            "fn foo() {}\npub fn run() { if true { foo() } }\n",
            FunctionSizeOptions(statements=1),
            [("size.statements", 2, 1)],
        ),
    ],
)
def test_rust_metric_positions(
    content: str, options: FunctionSizeOptions, expected: list[tuple[str, int, int]]
) -> None:
    findings = _check(content, Policy(checkers=Checkers(function_size=options)))
    assert [
        (f.rule, f.line, f.column)
        for f in findings
        if f.rule in {"size.parameters", "size.statements"}
    ] == expected


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("pub fn f() -> i32 { let x = 1; x }\n", []),
        (
            "pub fn run() { let c = || { let x = 1; x }; let _v = c(); }\n",
            [("size.statements", 1, 1)],
        ),
        ("pub fn f(c: bool) -> i32 { if c { 1 } else { 2 } }\n", []),
        (
            "fn foo() {}\npub fn run() { if true { foo() } }\n",
            [("size.statements", 2, 1)],
        ),
        (
            "pub fn f(c: bool, d: bool) -> i32 { if c { 1 } else if d { 2 } else { 3 } }\n",
            [],
        ),
        (
            "pub fn f(c: bool, d: bool) -> i32 { if c { 1 } else { if d { 2 } else { 3 } } }\n",
            [],
        ),
    ],
)
def test_rust_tail_values_are_not_statements(
    content: str, expected: list[tuple[str, int, int]]
) -> None:
    findings = _rules(
        content,
        Policy(checkers=Checkers(function_size=FunctionSizeOptions(statements=1))),
        "size.statements",
    )
    assert [(f.rule, f.line, f.column) for f in findings] == expected


def test_rust_fifty_statements_stay_within_the_default_limit() -> None:
    declarations = "".join(f"let value{index} = {index}; " for index in range(50))
    within = "fn counted() -> i32 { " + declarations + "value0 }\n"
    assert _rules(within, Policy(), "size.statements") == []
    excess = "fn counted() -> i32 { " + declarations + "let extra = 0; value0 }\n"
    findings = _rules(excess, Policy(), "size.statements")
    assert [(f.line, f.column) for f in findings] == [(1, 1)]
    assert "is 51;" in findings[0].message


@pytest.mark.parametrize(
    ("wrapped", "argument"),
    [("&Wrap<Self>", "&wrapper"), ("&Self", "&wrapper.inner")],
)
def test_rust_generic_wrapper_and_bare_self_keep_field_ownership(
    wrapped: str, argument: str
) -> None:
    """A generic wrapper and a bare ``Self`` annotation keep the member they name.

    ``&Wrap<Self>`` keeps its written outer type, whose member read binds the wrapper, while
    ``&Self`` names the impl type. An annotation naming a type alias carries no evidence, so
    the alias spelling is outside this guard.
    """
    content = (
        "struct P { size: usize }\n"
        "struct Wrap<T> { size: usize, inner: T }\n"
        "type Alias<T> = Wrap<T>;\n"
        "impl P { pub fn get(h: " + wrapped + ") -> usize { h.size } }\n"
        "pub fn run() { let wrapper = Wrap { size: 1, inner: P { size: 2 } }; "
        "let _value = P::get(" + argument + "); let _ = wrapper.inner; }\n"
    )
    expected = {
        "&Wrap<Self>": [("unused.field", 1, 12)],
        "&Self": [("unused.field", 2, 18)],
    }
    findings = [f for f in _check(content) if f.rule == "unused.field"]
    assert [(f.rule, f.line, f.column) for f in findings] == expected[wrapped]


def test_rust_snapshots_cache_import_expansion_and_release_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import gc
    import weakref

    from tree_sitter import Node

    from pluvy.languages.rust import imports as rust_imports
    from pluvy.languages.rust.plugin import RustLanguage
    from pluvy.languages.rust.semantic_syntax import RustSemanticSyntax

    calls: list[int] = []
    original = rust_imports._expand_use

    def counted(argument: Node) -> tuple[rust_imports.UseEntry, ...]:
        calls.append(argument.id)
        return original(argument)

    monkeypatch.setattr(rust_imports, "_expand_use", counted)
    body = "use serde_json::{Value, to_string};\npub fn run(value: Value) {}\n"
    sources = tuple(Source(f"module{index}.rs", body.encode(), Language.RUST) for index in range(3))
    assert {
        (finding.path, finding.rule, finding.line, finding.column)
        for finding in builtin_registry().analyze_sources(sources, Policy())
    } == {(f"module{index}.rs", "type.broad", 2, 19) for index in range(3)} | {
        (f"module{index}.rs", "unused.parameter", 2, 12) for index in range(3)
    }
    assert len(calls) == 3

    parser = RustLanguage().parser
    syntax = RustSemanticSyntax()
    contexts = tuple(parser.parse(source, Policy()) for source in sources)
    evidence = tuple(syntax.import_evidence(context) for context in contexts)
    references = tuple(weakref.ref(context) for context in contexts)
    assert tuple(syntax.import_evidence(context) for context in contexts) == evidence
    del contexts, evidence
    gc.collect()
    assert all(reference() is None for reference in references)


def _counted_expansions(
    counter: list[int], original: Callable[[Node], UseExpansion]
) -> Callable[[Node], UseExpansion]:
    """Wrap one model-level expansion so a test can count every call."""

    def record(argument: Node) -> UseExpansion:
        counter.append(argument.id)
        return original(argument)

    return record


@pytest.mark.parametrize("calls", [1, 10, 100])
def test_rust_alias_lookup_reuses_one_expansion_per_snapshot(
    monkeypatch: pytest.MonkeyPatch, calls: int
) -> None:
    """Each session expands a snapshot's use tree once for every reader of it."""
    from pluvy.languages.rust import consumed_fields as rust_consumed
    from pluvy.languages.rust import imports as rust_imports
    from pluvy.languages.rust import semantic_syntax as rust_semantic
    from pluvy.languages.rust import syntax as rust_syntax
    from pluvy.languages.rust.imports import _expand_use as expand_use

    assert not hasattr(rust_semantic, "_expand_use")
    holders: tuple[ModuleType, ...] = (rust_imports, rust_consumed, rust_syntax)
    counters: list[list[int]] = [[] for _ in holders]
    for counter, module in zip(counters, holders, strict=True):
        monkeypatch.setattr(module, "_expand_use", _counted_expansions(counter, expand_use))
    head = "use crate::h as alias;\npub fn h() -> i32 { 1 }\n"
    tail = "pub fn run() { " + "alias();" * calls + " }\n"
    sources = tuple(
        Source(f"module{index}.rs", (head + tail).encode(), Language.RUST) for index in range(3)
    )
    findings = builtin_registry().analyze_sources(sources, Policy())
    returns = [finding for finding in findings if finding.rule == "unused.return"]
    assert len(returns) == 3 * calls
    assert [len(counter) for counter in counters] == [3] * len(holders)


_LOCAL_SERDE = "mod serde_json { pub fn to_string<T>(_value: &T) -> String { String::new() } }\n"


@pytest.mark.parametrize(
    ("preamble", "body"),
    [
        (
            "mod a { mod serde_json { pub fn to_string<T>(_value: &T) -> String { "
            "String::new() } } }\nuse serde_json::to_string;\n",
            "struct U;\npub fn run(value: &U) { let _encoded = to_string(&value); }\n",
        ),
        (
            "mod a { mod serde_json { pub fn to_string<T>(_value: &T) -> String { "
            "String::new() } } }\n",
            "struct U;\npub fn run(value: &U) { let _encoded = serde_json::to_string(&value); }\n",
        ),
        (
            "mod a { mod serde_json { pub fn to_string<T>(_value: &T) -> String { "
            "String::new() } } }\nuse serde_json as sj;\n",
            "struct U;\npub fn run(value: &U) { let _encoded = sj::to_string(&value); }\n",
        ),
        (
            "mod a { mod serde_json { pub fn to_string<T>(_value: &T) -> String { "
            "String::new() } } }\n",
            "struct U;\npub fn run(value: &U) { "
            "let _encoded = serde_json :: to_string(&value); }\n",
        ),
        (
            "mod a { mod serde_json { pub fn to_string<T>(_value: &T) -> String { "
            "String::new() } } }\n",
            "mod b { use serde_json::to_string; pub fn run(value: &crate::U) { "
            "let _encoded = to_string(&value); } }\nstruct U;\n",
        ),
    ],
)
def test_rust_nested_modules_do_not_shadow_root_paths(preamble: str, body: str) -> None:
    findings = _rules(preamble + body, Policy(), "type.broad")
    assert len(findings) == 1


def test_rust_same_module_declarations_shadow_external_crates() -> None:
    assert (
        _rules(
            _LOCAL_SERDE + "use serde_json::to_string;\nstruct U;\n"
            "pub fn run(value: &U) { let _encoded = to_string(&value); }\n",
            Policy(),
            "type.broad",
        )
        == []
    )
    assert (
        _rules(
            _LOCAL_SERDE + "struct U;\n"
            "pub fn run(value: &U) { let _encoded = serde_json::to_string(&value); }\n",
            Policy(),
            "type.broad",
        )
        == []
    )
    nested_scope = (
        "mod a { " + _LOCAL_SERDE + "use serde_json::to_string; "
        "pub fn run(value: &super::U) { let _encoded = to_string(&value); } }\nstruct U;\n"
    )
    assert _rules(nested_scope, Policy(), "type.broad") == []


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (
            "mod vendor_api { pub struct Client; "
            "impl Client { pub fn fetch() -> String { String::new() } } }\n"
            "pub fn run() -> String { ::vendor_api::Client::fetch() }\n",
            [(2, 26)],
        ),
        (
            "mod a { mod vendor_api { pub struct Client; "
            "impl Client { pub fn fetch() -> String { String::new() } } } }\n"
            "pub fn run() -> String { ::vendor_api::Client::fetch() }\n",
            [(2, 26)],
        ),
    ],
)
def test_rust_leading_absolute_paths_bypass_local_modules(
    content: str, expected: list[tuple[int, int]]
) -> None:
    findings = _rules(content, _configured("vendor_api"), "type.boundary")
    assert [(f.line, f.column) for f in findings] == expected


def test_rust_local_module_still_shadows_the_relative_crate_path() -> None:
    content = (
        "mod vendor_api { pub struct Client; "
        "impl Client { pub fn fetch() -> String { String::new() } } }\n"
        "pub fn run() -> String { vendor_api::Client::fetch() }\n"
    )
    assert _rules(content, _configured("vendor_api"), "type.boundary") == []


def test_rust_local_and_absolute_paths_keep_their_own_receiver() -> None:
    content = (
        "mod vendor_api { pub struct Client; "
        "impl Client { pub fn fetch() -> String { String::new() } } }\n"
        "pub fn local() -> String { vendor_api::Client::fetch() }\n"
        "pub fn external() -> String { ::vendor_api::Client::fetch() }\n"
    )
    findings = _rules(content, _configured("vendor_api"), "type.boundary")
    assert [(f.line, f.column) for f in findings] == [(3, 31)]


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (
            "pub fn f(x: i32) { let x = 5; let _v = x; }\n",
            [("unused.parameter", 1, 10)],
        ),
        (
            "pub fn f(x: Option<i32>, d: i32) { if let Some(x) = Some(d) { let _v = x; } }\n",
            [("unused.parameter", 1, 10)],
        ),
        (
            "pub fn f(x: Option<i32>, d: Option<i32>) { "
            "let Some(x) = d else { return; }; let _v = x; }\n",
            [("unused.parameter", 1, 10)],
        ),
        ("pub fn f(x: i32) { let x = x + 1; let _v = x; }\n", []),
        ("pub fn f(x: Option<i32>) { if let Some(x) = x { let _v = x; } }\n", []),
        (
            "pub fn f(x: Option<i32>) { match x { Some(x) => { let _v = x; } None => {} } }\n",
            [],
        ),
        ("pub fn f(x: [i32; 1]) { for x in x { let _v = x; } }\n", []),
        (
            "pub fn f(mut x: Option<i32>) { while let Some(x) = x { let _v = x; } }\n",
            [],
        ),
        (
            "pub fn run(u: u32) -> Result<(), Box<dyn std::error::Error>> { "
            "let s = serde_json::to_string(&u).unwrap(); "
            'let s = s; println!("{s}"); Ok(()) }\n',
            [],
        ),
        ("pub fn run() { let g = || 1; let g = || g() + 1; let _v = g(); }\n", []),
        (
            "pub fn run() { let g = || 1; let h = || g() + 1; "
            "let g = || 2; let _v = (h(), g()); }\n",
            [],
        ),
        ("pub fn run() { let _v = helper(); fn helper() -> i32 { 1 } }\n", []),
        ("pub fn run() { let _v = LIMIT; const LIMIT: i32 = 1; }\n", []),
        (
            "pub fn f(x: Option<i32>, y: Option<i32>) { "
            "if let Some(x) = x && let Some(y) = y { let _v = (x, y); } }\n",
            [],
        ),
        (
            "pub fn f(x: i32, d: Option<i32>, e: Option<i32>) -> i32 { "
            "if let Some(x) = d && let Some(y) = e { x + y } else { 0 } }\n",
            [("unused.parameter", 1, 10)],
        ),
        (
            "pub fn f(x: i32, d: Option<i32>) -> i32 { "
            "if let Some(x) = d && x > 0 { x } else { 0 } }\n",
            [("unused.parameter", 1, 10)],
        ),
        (
            "pub fn f(x: i32, d: Option<i32>) -> i32 { "
            "if let Some(x) = d && x > 0 { x } else { x } }\n",
            [],
        ),
        (
            "pub fn f(d: Option<i32>) -> i32 { "
            "if let Some(x) = Some(1) && let Some(y) = Some(x) { y } else { 0 } }\n",
            [("unused.parameter", 1, 10)],
        ),
        (
            "pub fn f(d: Option<i32>, e: Option<i32>) -> i32 { "
            "if let Some(x) = d && let Some(y) = e { x + y } else { 0 } }\n"
            "fn x() {}\nfn y() {}\n",
            [("unused.function", 2, 4), ("unused.function", 3, 4)],
        ),
        (
            "pub fn f(d: Option<i32>, e: Option<i32>) -> i32 { "
            "while let Some(x) = d && let Some(y) = e { let _ = x + y; }\n0 }\nfn x() {}\n",
            [("unused.function", 3, 4)],
        ),
        (
            "pub fn f(d: Option<i32>) -> i32 { "
            "if let Some(v) = d && v > 0 { let c = || v; c(); v } else { 0 } }\nfn v() {}\n",
            [("unused.function", 2, 4)],
        ),
        (
            "pub fn f(x: i32, mut d: Option<i32>) -> i32 { "
            "while let Some(x) = d && x > 0 { let _ = x; }\n0 }\n",
            [("unused.parameter", 1, 10)],
        ),
        (
            "pub fn f(x: i32, y: i32) -> i32 { "
            "let y @ Some(x) = Some(1) else { return 0; }; let _ = (x, y); 0 }\n",
            [("unused.parameter", 1, 10), ("unused.parameter", 1, 18)],
        ),
        (
            "pub fn f(x: i32, y: i32) -> i32 { "
            "let y @ Some(x) = Some((x, y)) else { return 0; }; let _ = (x, y); 0 }\n",
            [],
        ),
    ],
)
def test_rust_sequential_bindings_follow_evaluation_order(
    content: str, expected: list[tuple[str, int, int]]
) -> None:
    """A rebinding governs later code only; earlier values and items still resolve."""
    assert [(f.rule, f.line, f.column) for f in _check(content)] == expected


def _fixture_metrics(content: str, node_type: str) -> Metrics:
    """Measure the first function or closure a fixture declares."""
    from pluvy.languages.rust.plugin import RustLanguage

    source = Source("Example.rs", content.encode(), Language.RUST)
    context = RustLanguage().parser.parse(source, Policy())
    metrics = RustMetrics()
    rows = _code_lines(context.root, source, metrics)
    node = next(
        item
        for item in walk(context.root)
        if item.type == node_type and metrics.is_function(item) and metrics.body(item) is not None
    )
    return _measure(node, source, rows, metrics)


def _statements(content: str) -> int:
    """Measure the statement count of the first function a fixture declares."""
    return _fixture_metrics(content, "function_item").statements


def _closure_statements(content: str) -> int:
    """Measure the statement count of the closure a fixture declares."""
    return _fixture_metrics(content, "closure_expression").statements


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("pub fn f(flag: bool) -> i32 { let a = 1; if flag { a } else { 0 } }\n", 1),
        ("pub fn f(a: i32) -> i32 { let b = 1; b + a }\n", 1),
        ('pub fn f(flag: bool) { let a = 1; if flag { println!("{a}") } else {} }\n', 2),
        ("pub fn f(a: i32) { let b = 1; b + a; }\n", 2),
        ('pub fn f(values: [i32; 1]) { for _value in values { println!("{_value}") } }\n', 2),
    ],
    ids=[
        "valued-control-tail",
        "valued-plain-tail",
        "unit-control-tail",
        "unit-semicolon",
        "unit-for",
    ],
)
def test_rust_tail_expression_statement_counts(content: str, expected: int) -> None:
    """A value tail is not a statement, while a unit tail counts once like its semicolon form.

    A function that declares a result keeps its control-flow tail out of the count, and a
    function that returns ``()`` counts that same tail once, matching the semicolon form.
    """
    assert _statements(content) == expected


def test_rust_closure_tail_keeps_the_count_it_had() -> None:
    """A closure body stays a value block, so its control tail keeps counting as before."""
    content = "pub fn f(a: i32) { let g = || { if a > 0 { a } else { 0 } }; let _ = g(); }\n"
    assert _closure_statements(content) == 1


def test_rust_macro_name_lives_in_its_own_namespace() -> None:
    """A macro call reads no same-named function value and discards no result of its own."""
    shadowed = "macro_rules! work { () => {} }\nfn work() {}\npub fn run() { work!(); }\n"
    assert [(f.rule, f.line, f.column) for f in _check(shadowed)] == [("unused.function", 2, 4)]
    returning = "macro_rules! give { () => { 1 }; }\npub fn run() { give!(); }\n"
    assert _check(returning) == ()


def test_rust_phantom_data_field_is_read() -> None:
    """A ``PhantomData`` field owns a type parameter, so it is never reported unused."""
    qualified = "pub struct Wrap { ghost: std::marker::PhantomData<&'static ()> }\n"
    assert _check(qualified) == ()
    imported = "use std::marker::PhantomData;\npub struct Wrap<T> { marker: PhantomData<T> }\n"
    assert _check(imported) == ()


def test_rust_loop_label_is_not_a_value_read() -> None:
    """A label names a loop, so a parameter of the same name keeps its diagnostic."""
    content = "pub fn run(outer: i32) { 'outer: loop { break 'outer; } }\n"
    assert [(f.rule, f.line, f.column) for f in _check(content)] == [("unused.parameter", 1, 12)]


@pytest.mark.parametrize(
    ("macro", "arguments"), [("std::assert_eq!", "(1, 2)"), ("core::assert_ne!", "(1, 2)")]
)
def test_rust_standard_assertion_path_counts_as_an_assertion(macro: str, arguments: str) -> None:
    """A qualified standard assertion keeps a test from being reported as assertion-free."""
    content = "#[test]\nfn checks() { " + macro + arguments + "; }\n"
    assert _check(content, Policy(), path="tests/sample.rs") == ()
