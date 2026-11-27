"""Rust grammar integration through the public analysis and CLI seams."""

import subprocess
from pathlib import Path

import pytest

from pluvy.cli import main
from pluvy.diagnostics import Finding, Report
from pluvy.engine import check
from pluvy.languages.rust.test_syntax import RustTestSyntax
from pluvy.plugins.builtins import builtin_deletion_gate, builtin_registry
from pluvy.policy.models import (
    Boundary,
    Checkers,
    FunctionSizeOptions,
    ImportOptions,
    ObjectModelOptions,
    Policy,
)
from pluvy.source import Language, Source

_TYPE_RULES = ("type.broad", "type.assertion", "type.suppression")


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
        ("fn erased(value: Box<dyn Any>) {}", "type.broad"),
        ("fn erased(value: Box<dyn std::any::Any>) {}", "type.broad"),
        ("fn erased(value: &dyn core::any::Any + Send) {}", "type.broad"),
        ("fn erased(value: serde_json::Value) {}", "type.broad"),
        ("use serde_json::Value;\nfn erased(value: Value) {}", "type.broad"),
        ("use serde_json::Value as Json;\nfn erased(value: Json) {}", "type.broad"),
        ("use serde_json::Value;\nfn erased(value: Option<Value>) {}", "type.broad"),
        (
            "fn erased(value: serde_json::Value) { if let serde_json::Value::Null = value {} }",
            "type.broad",
        ),
        ("fn cast(input: &str) { let raw = input as *const u8; }", "type.assertion"),
        ("fn cast(input: &str) { let raw = input as *mut u8; }", "type.assertion"),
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
    fn dead(&self, value: i32) -> i64 { value }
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


def test_rust_mirrored_identity_comparisons_are_dispatch() -> None:
    for expression in [
        'language == "rust"',
        "self.language == Lang::RUST",
        "match language { Lang::PYTHON => 1, Lang::RUST => 2, _ => 0 }",
    ]:
        content = "fn select(language: i32) -> i32 { " + expression + " }"
        assert _rules(content, Policy(), "architecture.dispatch"), expression


@pytest.mark.parametrize("expression", ["count == 3", 'name == "rust"', "self.kind == Kind::Plain"])
def test_rust_other_comparisons_are_not_dispatch(expression: str) -> None:
    content = "fn select(name: &str, count: i32) -> bool { " + expression + " }"
    assert _rules(content, Policy(), "architecture.dispatch") == []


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
            "fn f() { let g = |a, b, c| a; }",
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
            FunctionSizeOptions(statements=2),
            "size.statements",
            3,
        ),
        (
            "fn f(x: i32) { let a = 1; let b = 2; }",
            FunctionSizeOptions(statements=2),
            "size.statements",
            0,
        ),
        (
            "fn f() -> i32 { let a = unsafe { 1 + 2 }; a }",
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
            "fn f(r: Result<i32, ()>) -> i32 { r? + 1 }",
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
    content = "fn run() { let f = |x| if x > 0 { 1 } else { 0 }; }"
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(complexity=1)))
    findings = _rules(content, policy, "size.complexity")
    assert [(f.line, f.column) for f in findings] == [(1, content.index("|x|") + 1)]


def test_rust_comments_do_not_count_as_function_lines() -> None:
    content = "fn run() {\n// rationale\n/* longer\ncomment */\n}\n"
    policy = Policy(checkers=Checkers(function_size=FunctionSizeOptions(lines=2)))
    assert not [f for f in _check(content, policy) if f.rule.startswith("size.")]


@pytest.mark.parametrize(
    "body",
    [
        "assert_eq!(value, value);",
        "assert!(true);",
        "assert_ne!(compute(1, 2), compute(1, 2));",
        'assert_eq!(value, value, "same");',
    ],
)
def test_rust_mirrored_assertions_are_tautologies(body: str) -> None:
    content = "#[test]\nfn checks() { let value = 1; " + body + " }"
    findings = _rules(content, Policy(), "test.tautology", path="tests/sample.rs")
    assert len(findings) == 1
    assert "Assertion in checks cannot fail" in findings[0].message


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
        "#[test]\nfn checks() { let value = compute(); }",
        "#[test]\nfn checks() { if ready() { work(); } }",
        "#[test]\n#[should_panic]\nfn checks() { boom(); }",
        "#[tokio::test]\nasync fn checks() { assert!(ready()); }",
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
struct Source { a: i32, b: i32, c: i32 }
struct Target { a: i32, b: i32, c: i32 }
fn project(source: &Source) -> Target {
    let mut target = Target { a: 0, b: 0, c: 0 };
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
struct Source { a: i32, b: i32, c: i32 }
struct Target { a: i32, b: i32, c: i32 }
fn project(source: &Source) -> Target {
    let mut target = Target { a: 0, b: 0, c: 0 };
    if source.a != None { target.a = source.a; }
    if source.b != None { target.b = source.b; }
    if source.c != None { target.c = source.c; } else { target.c = 1; }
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
        "pub fn run() -> String { let raw = Client::fetch()?; store(raw); raw }"
    )
    assert [(f.line, f.column) for f in _rules(content, policy, "type.boundary")] == [(2, 30)]


@pytest.mark.parametrize(
    "body",
    [
        'println!("{}", serde_json::to_string(&user).unwrap());',
        'let payload = serde_json::to_string(&user)?; println!("{}", payload);',
        'let payload = serde_json::to_string(&user)?; eprintln!("{}", payload);',
        "let bytes = serde_json::to_vec(&user)?; std::io::stdout().write_all(&bytes)?;",
        "let bytes = serde_json::to_vec(&user)?; std::fs::write(path, bytes)?;",
        "let payload = serde_json::to_string(&user)?; vendor::publish!(payload);",
        "let record = Envelope { body: serde_json::to_string(&user)? }; "
        'println!("{}", record.body);',
        "let value = serde_json::from_str::<User>(&raw)?; use_value(value);",
    ],
)
def test_rust_encoding_reaching_outputs_is_clean(body: str) -> None:
    content = (
        "struct User; struct Envelope { body: String }\n"
        "pub fn run(user: &User, path: &str, raw: &str) { " + body + " }\n"
    )
    policy = Policy.model_validate_json(
        '{"checkers": {"type.broad": {"encoding": {"outputs": '
        '[{"call": "vendor::publish", "arguments": [0]}]}}}}'
    )
    assert _rules(content, policy, "type.broad") == []


@pytest.mark.parametrize(
    "body",
    [
        "let payload = serde_json::to_string(&user)?; send(payload);",
        'let payload = serde_json::to_string(&user)?; println!("{}", payload); send(payload);',
        "let bytes = serde_json::to_vec(&user)?; std::fs::write(bytes, path)?;",
        "let value = serde_json::to_value(&user)?; inspect(value);",
    ],
)
def test_rust_encoding_kept_internal_is_reported(body: str) -> None:
    content = "struct User;\npub fn run(user: &User, path: &str) { " + body + " }\n"
    findings = _rules(content, Policy(), "type.broad")
    assert len(findings) == 1
    assert "erases their contract" in findings[0].message


def test_rust_approved_next_line_directive_is_honored() -> None:
    content = (
        "fn first(value: Box<dyn Any>) {}\n"
        "// pluvy: ignore-next-line type.broad -- Reviewed erasure for the audit log.\n"
        "fn second(value: Box<dyn Any>) {}\n"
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
    content = b"pub fn erased(value: Box<dyn Any>) {}"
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
    source.write_text("pub fn erased(value: Box<dyn Any>) {}\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "rust fixture")
    source.write_text(directive + "pub fn erased(value: Box<dyn Any>) {}\n")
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
