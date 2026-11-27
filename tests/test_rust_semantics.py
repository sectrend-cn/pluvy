"""Regression evidence for Rust lexical ownership and conservative call resolution."""

import re

import pytest

from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.policy.models import Policy
from pluvy.source import Language, Source


def _check(
    content: str, policy: Policy | None = None, path: str = "Sample.rs"
) -> tuple[Finding, ...]:
    return check(Source(path, content.encode(), Language.RUST), policy or Policy())


def _members(content: str) -> tuple[Finding, ...]:
    """Drop uncalled top-level functions so snippets focus on members, parameters and results."""
    top_level = set(re.findall(r"(?m)^(?:pub(?:\([^)]*\))? )?(?:async )?fn (\w+)", content))
    return tuple(
        f
        for f in _check(content)
        if f.rule not in {"unused.function", "unused.return"}
        or f.rule == "unused.function"
        and f.message.split("'")[1] not in top_level
    )


_SELF_READS = (
    "struct P { x: i64 }\n"
    "impl P { fn get(&self) -> i64 { self.x } fn use(&self) { self.get(); } }\n"
    "fn main() { let p = P { x: 1 }; p.use(); }\n"
)
_SUM = (
    "struct P { x: i64, y: i64 }\n"
    "impl P { fn get(&self) -> i64 { self.x } "
    "fn sum(&self) -> i64 { self.x + self.y + self.get() } }\n"
    "fn main() { let p = P { x: 1, y: 2 }; let _ = p.sum() + 1; }\n"
)
_NEW = (
    "struct P { x: i64 }\n"
    "impl P { fn new() -> Self { Self { x: 1 } } fn get(&self) -> i64 { self.x } }\n"
    "fn main() { let p = P::new(); let _ = p.get(); }\n"
)
_NEW_ARG = (
    "struct P { x: i64 }\nimpl P { fn new(x: i64) -> Self { Self { x } } }\n"
    "fn main() { let p = P::new(1); let _ = p.x; }\n"
)
_SAME = (
    "struct P { x: i64 }\nimpl P { fn same(&self, other: &Self) -> bool { self.x == other.x } }\n"
    "fn main() { let (a, b) = (P { x: 1 }, P { x: 1 }); let _ = a.same(&b); }\n"
)
_CLONE = (
    "struct P { x: i64 }\nimpl Clone for P { fn clone(&self) -> Self { P { x: self.x } } }\n"
    "fn main() { let p = P { x: 1 }; let _ = p.clone(); }\n"
)
_FOR_CALL = (
    "struct P { x: i64 }\nfn consume(p: &P) -> i64 { p.x }\n"
    "fn main() { for p in items() { let _ = consume(&p); } }\nfn items() -> Vec<P> { Vec::new() }\n"
)
_COMPOUND = (
    "struct P { x: i64, total: i64 }\n"
    "impl P { fn add(&mut self, v: i64) { self.total += v; self.x += 1; } }\n"
    "fn main() { let mut p = P { x: 0, total: 0 }; p.add(1); let _ = p.x + p.total; }\n"
)
_DERIVED = "#[derive(Debug, Clone)]\nstruct P { x: i64, y: i64 }\n"
_DESTRUCTURE = "struct P { x: i64, y: i64 }\nfn read(p: P) -> i64 { let P { x, y } = p; x + y }\n"
_MATCH = "fn pick(o: Option<i32>) -> i32 { match o { Some(v) => v, None => 0 } }\n"
_MATCH_TUPLE = (
    "fn pick(o: Option<(i32, i32)>) -> i32 { match o { Some((a, b)) => a + b, None => 0 } }\n"
)
_MATCH_GUARD = (
    "fn pick(o: Option<i32>) -> i32 { match o { Some(v) if v > 0 => v, Some(v) => -v, "
    "None => 0 } }\n"
)
_MATCH_RESULT = (
    "fn pick(o: Result<i32, String>) -> i32 { match o { Ok(v) => v, Err(e) => e.len() as i32 } }\n"
)
_IF_LET = "fn pick(o: Option<i32>) -> i32 { if let Some(v) = o { v } else { 0 } }\n"
_LET_ELSE = "fn pick(o: Option<i32>) -> i32 { let Some(v) = o else { return 0; }; v }\n"
_SPLIT = "fn split() -> i32 { let (a, b) = (1, 2); let [c, d] = [3, 4]; a + b + c + d }\n"
_ITERATE = (
    "fn iterate(items: Vec<i32>) -> i32 { let mut total = 0; for item in &items { total += item; } "
    "total }\n"
)
_ITERATE_SLICE = (
    "fn iterate(items: &[i32]) -> i32 { let mut total = 0; for item in items { total += item; } "
    "total }\n"
)
_SHADOW = "fn shadow(x: i32) -> i32 { let x = x + 1; let x = x * 2; x }\n"
_CAPTURE = "fn closures() { let x = 1; let f = |y| x + y; let _ = f(2); }\n"
_SHADOW_PARAM = "fn closures() { let x = 1; let f = |x| x + 1; let _ = f(x); }\n"
_TUPLE_PARAM = (
    "fn closures() { let f = |a: i32, b: (i32, i32)| { let (c, d) = b; a + c + d }; "
    "let _ = f(1, (2, 3)); }\n"
)
_NESTED_FN = "fn nested() { fn inner(x: i32) -> i32 { x * 2 } let _ = inner(1); }\n"
_CHAIN_STRING = (
    'fn chain() { let s = String::from("a b"); let _ = s.trim().to_lowercase()'
    '.replace("a", "b"); }\n'
)
_CHAIN_VEC = "fn chain() { let v: Vec<String> = Vec::new(); for s in &v { let _ = s.len(); } }\n"
_CHAIN_BOX = (
    "fn chain() { let b: Box<Point> = Box::new(Point { x: 1 }); let _ = b.x; }\n"
    "struct Point { x: i64 }\n"
)
_CHAIN_REF = (
    "fn chain() { let r: &Point = &Point { x: 1 }; let _ = r.x; }\nstruct Point { x: i64 }\n"
)
_REFS = "fn refs(p: &mut Point) { p.x += 1; let q = &mut *p; q.x = 2; }\nstruct Point { x: i64 }\n"
_INDEX = "fn main() { let mut v: Vec<i32> = Vec::new(); v.push(1); v[0] = 2; let _ = v[0]; }\n"
_UNIT_CALL = "fn unit() { helper(); }\nfn helper() {}\nfn main() { let _ = helper(); }\n"
_UNIT_PUB = "fn unit() { helper(); }\nfn helper() {}\npub fn run() { helper(); }\n"
_EARLY = "fn early(x: i32) -> i32 { if x < 0 { return -x; } x }\n"
_EARLY_MATCH = "fn early(x: i32) -> i32 { let y = match x { 0 => return 1, _ => x }; y }\n"
_TRY = "fn main() { let r: Result<i32, ()> = Ok(1); let _ = r?; }\n"
_TRY_UNIT = (
    "fn main() -> Result<(), ()> { let _ = fallible()?; Ok(()) }\n"
    "fn fallible() -> Result<i32, ()> { Ok(1) }\n"
)
_OK_OR = 'fn main() { let _ = Some(1).ok_or("none").unwrap_or(0); }\n'
_ITERATOR = "fn main() { let v = vec![1, 2, 3]; let _ = v.iter().map(|x| x * 2).sum::<i32>(); }\n"
_MOD_PUB = "mod inner { pub fn helper() {} }\nfn main() { inner::helper(); }\n"
_MOD_PRIVATE = "mod inner { fn helper() {} pub fn run() { helper(); } }\n"
_MOD_SHADOW = "fn helper() {}\nmod other { fn helper() {} }\nfn main() { helper(); }\n"
_FORMAT_FIELD = (
    'fn main() { let p = Point { x: 1 }; let _ = format!("{}", p.x); }\nstruct Point { x: i64 }\n'
)
_ASSERT_FIELD = (
    "fn main() { let p = Point { x: 1 }; assert_eq!(p.x, 1); }\nstruct Point { x: i64 }\n"
)
_NESTED_FIELD = (
    "struct Wrapper { inner: Inner }\nimpl Wrapper { fn get(&self) -> i64 { self.inner.value } }\n"
    "struct Inner { value: i64 }\nfn read(w: &Wrapper) -> i64 { w.get() }\n"
)
_TRAIT_DYN = (
    "trait Greeter { fn greet(&self) -> String; }\nstruct En;\n"
    'impl Greeter for En { fn greet(&self) -> String { String::from("hi") } }\n'
    "fn use_it(g: &dyn Greeter) -> String { g.greet() }\n"
)
_TRAIT_DEFAULT = (
    'trait Greeter { fn greet(&self) -> String { String::from("hi") } }\n'
    "fn use_it<G: Greeter>(g: &G) -> String { g.greet() }\n"
)
_GENERIC_BOUND = "fn generic<T: Clone>(value: T) -> T { value.clone() }\n"
_GENERIC_CALL = "fn generic<T>(value: T) -> T { value }\npub fn call() -> i32 { generic(1) }\n"
_ASSOC = (
    "fn assoc() -> i64 { let point = Point::zero(); let _ = point.x; 1 }\nstruct Point { x: i64 }\n"
    "impl Point { fn zero() -> Self { Self { x: 0 } } }\n"
)
_DEFAULT = (
    "fn assoc() -> i32 { let point = <Point as Default>::default(); let _ = point.x; 1 }\n"
    "#[derive(Default)]\nstruct Point { x: i64 }\n"
)
_CAST = "fn main() { let x: i64 = 1; let y = x as i32; let _ = y; }\n"
_TO_STRING = 'fn main() { let s = "a".to_string(); let _ = s.as_str(); }\n'
_STATIC_STR = 'fn main() { let s: &\'static str = "a"; let _ = s.len(); }\n'
_PARSE = 'fn main() { let n = "1".parse::<i32>().unwrap(); let _ = n; }\n'
_TUPLE = 'fn main() { let t = (1, "a"); let _ = t.0; let _ = t.1; }\n'
_ARRAY = "fn main() { let a = [1, 2]; let _ = a[0]; let _ = a.len(); }\n"
_OPTION = "fn main() { let o = Some(1); if o.is_some() { let _ = o.unwrap(); } }\n"
_CONSTANTS = "fn main() { let _ = u32::MAX; let _ = i32::MIN; }\n"
_IF_VALUE = "fn main() { let x = 5; let y = if x > 3 { 1 } else { 2 }; let _ = y; }\n"
_MATCH_VALUE = "fn main() { let x = 5; let y = match x { 1..=3 => 1, _ => 2 }; let _ = y; }\n"
_WHILE = "fn main() { let mut i = 0; while i < 3 { i += 1; } let _ = i; }\n"
_LABEL = "fn main() { 'outer: loop { break 'outer; } }\n"
_ASYNC = "async fn run() { let _ = fetch().await; }\nasync fn fetch() -> i32 { 1 }\n"
_ANON = "fn main() { let _ = |x: i32| -> i32 { x }; }\n"
_HANDLER = (
    "pub fn handler(req: Request) -> Response { Response { status: req.status } }\n"
    "fn status(response: &Response) -> u16 { response.status }\n"
    "struct Request { status: u16 }\nstruct Response { status: u16 }\n"
)


@pytest.mark.parametrize(
    "content",
    [
        _SELF_READS,
        _SUM,
        "struct P { x: i64 }\nimpl P { fn get(&self) -> i64 { self.x } }\n"
        "fn use_it(p: &P) -> i64 { p.get() }\n",
        _NEW,
        _NEW_ARG,
        _SAME,
        _CLONE,
        _FOR_CALL,
        _COMPOUND,
        _DERIVED,
        _DESTRUCTURE,
        _MATCH,
        _MATCH_TUPLE,
        _MATCH_GUARD,
        _MATCH_RESULT,
        _IF_LET,
        _LET_ELSE,
        _SPLIT,
        _ITERATE,
        _ITERATE_SLICE,
        (
            "fn iterate(items: Vec<Point>) -> i64 { let mut total = 0; "
            "for p in items { total += p.x; } total }\n"
            "struct Point { x: i64 }\n"
        ),
        _SHADOW,
        _CAPTURE,
        _SHADOW_PARAM,
        _TUPLE_PARAM,
        _NESTED_FN,
        _CHAIN_STRING,
        _CHAIN_VEC,
        "fn chain() { let v: Vec<Point> = Vec::new(); for p in v { let _ = p.x; } }\n"
        "struct Point { x: i64 }\n",
        _CHAIN_BOX,
        _CHAIN_REF,
        _REFS,
        _INDEX,
        _UNIT_CALL,
        _UNIT_PUB,
        _EARLY,
        _EARLY_MATCH,
        _TRY,
        _TRY_UNIT,
        _OK_OR,
        _ITERATOR,
        _MOD_PUB,
        _MOD_PRIVATE,
        _MOD_SHADOW,
        _FORMAT_FIELD,
        _ASSERT_FIELD,
        _NESTED_FIELD,
        _TRAIT_DYN,
        _TRAIT_DEFAULT,
        _GENERIC_BOUND,
        _GENERIC_CALL,
        _ASSOC,
        _DEFAULT,
        _CAST,
        _TO_STRING,
        _STATIC_STR,
        _PARSE,
        _TUPLE,
        _ARRAY,
        _OPTION,
        _CONSTANTS,
        _IF_VALUE,
        _MATCH_VALUE,
        _WHILE,
        _LABEL,
        _ASYNC,
        _ANON,
        _HANDLER,
    ],
)
def test_rust_resolved_uses_and_external_entry_points(content: str) -> None:
    assert _members(content) == ()


@pytest.mark.parametrize(
    "content",
    [
        "struct P { x: i64 }\nimpl P { fn get(&self) -> i64 { 1 } }\n",
        "struct P { x: i64 }\nimpl P { fn set(&mut self, v: i64) { self.x = v; } "
        "fn get(&self) -> i64 { 1 } }\n",
        "struct P { x: i64, y: i64 }\nfn read(p: &P) -> i64 { let P { x, .. } = *p; x }\n",
        "struct P { x: i64 }\nfn write(p: &mut P) { p.x = 1; }\n",
    ],
)
def test_rust_fields_without_reads_are_reported_once(content: str) -> None:
    findings = [f for f in _check(content) if f.rule == "unused.field"]
    assert len(findings) == 1


def test_rust_pattern_bound_field_is_read_but_sibling_is_not() -> None:
    content = "struct P { x: i64, y: i64 }\nfn read(p: P) -> i64 { let P { x, .. } = p; x }\n"
    findings = [f for f in _check(content) if f.rule == "unused.field"]
    assert [(f.line, f.column) for f in findings] == [(1, content.index("y:") + 1)]


@pytest.mark.parametrize(
    "body",
    [
        "let value = 0; let _ = value + 1;",
        "for value in 0..3 { let _ = value; }",
        "match 1 { 1 => { let value = 1; let _ = value; } _ => {} }",
        "if let Some(value) = Some(1) { let _ = value; }",
        "let (value, _) = (1, 2); let _ = value;",
    ],
)
def test_rust_locals_do_not_count_as_field_reads(body: str) -> None:
    content = "struct P { value: i64 }\nfn run() { " + body + " }"
    findings = [f for f in _check(content) if f.rule == "unused.field"]
    assert [(f.line, f.column) for f in findings] == [(1, content.index("value:") + 1)]


def test_rust_closure_capture_does_not_read_a_same_named_field() -> None:
    content = """
struct P { x: i64 }
fn run(p: &P) {
    let x = 1;
    let f = || x + 1;
    let _ = f();
}
"""
    findings = [f for f in _check(content) if f.rule == "unused.field"]
    assert [(f.line, f.column) for f in findings] == [(2, 12)]


def test_rust_macro_member_tokens_make_same_named_members_uncertain() -> None:
    content = (
        "struct P { x: i64 }\nimpl P { fn get(&self) -> i64 { self.x } }\n"
        'fn run(q: &Q) { println!("{}", q.get()); }\nstruct Q;\n'
    )
    assert _members(content) == ()


def test_rust_static_and_const_bindings_are_not_reported() -> None:
    content = "static COUNTER: u32 = 0;\nconst MAX: usize = 10;\nfn main() { let _ = MAX; }\n"
    assert _check(content) == ()


def test_rust_enum_variant_fields_are_not_struct_fields() -> None:
    content = (
        "enum Shape { Circle(f64), Rectangle { w: f64, h: f64 } }\n"
        "fn area(s: &Shape) -> f64 { match s { Shape::Circle(r) => r * r, "
        "Shape::Rectangle { w, h } => w * h } }\n"
    )
    assert _members(content) == ()


def test_rust_unannotated_tail_call_is_not_a_proven_result() -> None:
    content = "fn helper() {}\nfn run() { helper() }\npub fn main() { run(); }\n"
    assert not [f for f in _check(content) if f.rule == "unused.return"]


def test_rust_annotated_result_discarded_is_a_warning() -> None:
    content = "fn make() -> i32 { 1 }\npub fn main() { make(); }"
    findings = [f for f in _check(content) if f.rule == "unused.return"]
    assert [(f.line, f.severity) for f in findings] == [(2, "warning")]


def test_rust_trait_method_families_count_as_reads_for_every_implementation() -> None:
    content = """
trait Visitor { fn visit(&self, value: i32); }
struct A;
impl Visitor for A { fn visit(&self, value: i32) { let _ = value; } }
struct B;
impl Visitor for B { fn visit(&self, value: i32) { let _ = value; } }
fn run(v: &dyn Visitor) { v.visit(1); }
"""
    assert _members(content) == ()
