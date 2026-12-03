"""Regression evidence for Rust lexical ownership and conservative call resolution."""

import pytest

from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.policy.models import Policy
from pluvy.source import Language, Source


def _check(
    content: str, policy: Policy | None = None, path: str = "Sample.rs"
) -> tuple[Finding, ...]:
    return check(Source(path, content.encode(), Language.RUST), policy or Policy())


def _locations(content: str, policy: Policy | None = None) -> tuple[tuple[str, int, int], ...]:
    """Report every finding by rule and exact position, without filtering by name."""
    return tuple((f.rule, f.line, f.column) for f in _check(content, policy))


_SELF_READS = (
    "struct P { x: i64 }\n"
    "impl P { fn get(&self) -> i64 { self.x } "
    "fn consume(&self) { let _value = self.get(); } }\n"
    "fn main() { let p = P { x: 1 }; p.consume(); }\n"
)
_SUM = (
    "struct P { x: i64, y: i64 }\n"
    "impl P { fn get(&self) -> i64 { self.x } "
    "fn sum(&self) -> i64 { self.x + self.y + self.get() } }\n"
    "fn main() { let p = P { x: 1, y: 2 }; let _value = p.sum() + 1; }\n"
)
_NEW = (
    "struct P { x: i64 }\n"
    "impl P { fn new() -> Self { Self { x: 1 } } fn get(&self) -> i64 { self.x } }\n"
    "fn main() { let p = P::new(); let _got = p.get(); }\n"
)
_NEW_ARG = (
    "struct P { x: i64 }\nimpl P { fn new(x: i64) -> Self { Self { x } } }\n"
    "fn main() { let p = P::new(1); let _value = p.x; }\n"
)
_SAME = (
    "struct P { x: i64 }\nimpl P { fn same(&self, other: &Self) -> bool { self.x == other.x } }\n"
    "fn main() { let (a, b) = (P { x: 1 }, P { x: 1 }); let _value = a.same(&b); }\n"
)
_CLONE = (
    "struct P { x: i64 }\nimpl Clone for P { fn clone(&self) -> Self { P { x: self.x } } }\n"
    "fn main() { let p = P { x: 1 }; let _cloned = p.clone(); }\n"
)
_FOR_CALL = (
    "struct P { x: i64 }\nfn consume(p: &P) -> i64 { p.x }\n"
    "fn main() { for p in items() { let _value = consume(&p); } }\n"
    "pub fn items() -> Vec<P> { Vec::new() }\n"
)
_COMPOUND = (
    "struct P { x: i64, total: i64 }\n"
    "impl P { fn add(&mut self, v: i64) { self.total += v; self.x += 1; } }\n"
    "fn main() { let mut p = P { x: 0, total: 0 }; p.add(1); let _value = p.x + p.total; }\n"
)
_DERIVED = "#[derive(Debug, Clone)]\nstruct P { x: i64, y: i64 }\n"
_DESTRUCTURE = (
    "struct P { x: i64, y: i64 }\npub fn read(p: P) -> i64 { let P { x, y } = p; x + y }\n"
)
_MATCH = "pub fn pick(o: Option<i32>) -> i32 { match o { Some(v) => v, None => 0 } }\n"
_MATCH_TUPLE = (
    "pub fn pick(o: Option<(i32, i32)>) -> i32 { match o { Some((a, b)) => a + b, None => 0 } }\n"
)
_MATCH_GUARD = (
    "pub fn pick(o: Option<i32>) -> i32 { match o { Some(v) if v > 0 => v, Some(v) => -v, "
    "None => 0 } }\n"
)
_MATCH_RESULT = (
    "pub fn pick(o: Result<i32, String>) -> i32 { "
    "match o { Ok(v) => v, Err(e) => e.len() as i32 } }\n"
)
_IF_LET = "pub fn pick(o: Option<i32>) -> i32 { if let Some(v) = o { v } else { 0 } }\n"
_LET_ELSE = "pub fn pick(o: Option<i32>) -> i32 { let Some(v) = o else { return 0; }; v }\n"
_SPLIT = "pub fn split() -> i32 { let (a, b) = (1, 2); let [c, d] = [3, 4]; a + b + c + d }\n"
_ITERATE = (
    "pub fn iterate(items: Vec<i32>) -> i32 { let mut total = 0; "
    "for item in &items { total += item; } total }\n"
)
_ITERATE_SLICE = (
    "pub fn iterate(items: &[i32]) -> i32 { let mut total = 0; "
    "for item in items { total += item; } total }\n"
)
_SHADOW = "pub fn shadow(x: i32) -> i32 { let x = x + 1; let x = x * 2; x }\n"
_CAPTURE = "pub fn closures() { let x = 1; let f = |y| x + y; let _value = f(2); }\n"
_SHADOW_PARAM = "pub fn closures() { let x = 1; let f = |x| x + 1; let _value = f(x); }\n"
_TUPLE_PARAM = (
    "pub fn closures() { let f = |a: i32, b: (i32, i32)| { let (c, d) = b; a + c + d }; "
    "let _value = f(1, (2, 3)); }\n"
)
_NESTED_FN = "pub fn nested() { fn inner(x: i32) -> i32 { x * 2 } let _value = inner(1); }\n"
_CHAIN_STRING = (
    'pub fn chain() { let s = String::from("a b"); let _value = s.trim().to_lowercase()'
    '.replace("a", "b"); }\n'
)
_CHAIN_VEC = (
    "pub fn chain() { let v: Vec<String> = Vec::new(); for s in &v { let _v = s.len(); } }\n"
)
_CHAIN_BOX = (
    "pub fn chain() { let b: Box<Point> = Box::new(Point { x: 1 }); let _value = b.x; }\n"
    "struct Point { x: i64 }\n"
)
_CHAIN_REF = (
    "pub fn chain() { let r: &Point = &Point { x: 1 }; let _value = r.x; }\n"
    "struct Point { x: i64 }\n"
)
_REFS = (
    "pub fn refs(p: &mut Point) { p.x += 1; let q = &mut *p; q.x = 2; }\nstruct Point { x: i64 }\n"
)
_INDEX = "pub fn main() { let mut v: Vec<i32> = Vec::new(); v.push(1); v[0] = 2; let _v = v[0]; }\n"
_UNIT_CALL = "pub fn unit() { helper(); }\nfn helper() {}\nfn main() { helper(); }\n"
_UNIT_PUB = "fn unit() { helper(); }\nfn helper() {}\npub fn run() { unit(); helper(); }\n"
_EARLY = "pub fn early(x: i32) -> i32 { if x < 0 { return -x; } x }\n"
_EARLY_MATCH = "pub fn early(x: i32) -> i32 { let y = match x { 0 => return 1, _ => x }; y }\n"
_TRY = (
    "pub fn main() -> Result<(), ()> { let r: Result<i32, ()> = Ok(1); let _value = r?; Ok(()) }\n"
)
_TRY_UNIT = (
    "pub fn main() -> Result<(), ()> { let _value = fallible()?; Ok(()) }\n"
    "fn fallible() -> Result<i32, ()> { Ok(1) }\n"
)
_OK_OR = 'pub fn main() { let _value = Some(1).ok_or("none").unwrap_or(0); }\n'
_ITERATOR = (
    "pub fn main() { let v = vec![1, 2, 3]; let _total = v.iter().map(|x| x * 2).sum::<i32>(); }\n"
)
_MOD_PUB = "mod inner { pub fn helper() {} }\nfn main() { inner::helper(); }\n"
_MOD_PRIVATE = "mod inner { fn helper() {} pub fn run() { helper(); } }\n"
_FORMAT_FIELD = (
    'fn main() { let p = Point { x: 1 }; let _value = format!("{}", p.x); }\n'
    "struct Point { x: i64 }\n"
)
_ASSERT_FIELD = (
    "fn main() { let p = Point { x: 1 }; assert_eq!(p.x, 1); }\nstruct Point { x: i64 }\n"
)
_NESTED_FIELD = (
    "struct Wrapper { inner: Inner }\nimpl Wrapper { fn get(&self) -> i64 { self.inner.value } }\n"
    "struct Inner { value: i64 }\npub fn read(w: &Wrapper) -> i64 { w.get() }\n"
)
_TRAIT_DYN = (
    "trait Greeter { fn greet(&self) -> String; }\nstruct En;\n"
    'impl Greeter for En { fn greet(&self) -> String { String::from("hi") } }\n'
    "pub fn use_it(g: &dyn Greeter) -> String { g.greet() }\n"
)
_TRAIT_DEFAULT = (
    'trait Greeter { fn greet(&self) -> String { String::from("hi") } }\n'
    "pub fn use_it<G: Greeter>(g: &G) -> String { g.greet() }\n"
)
_GENERIC_BOUND = "pub fn generic<T: Clone>(value: T) -> T { value.clone() }\n"
_GENERIC_CALL = "fn generic<T>(value: T) -> T { value }\npub fn call() -> i32 { generic(1) }\n"
_ASSOC = (
    "pub fn assoc() -> i64 { let point = Point::zero(); let _value = point.x; 1 }\n"
    "struct Point { x: i64 }\nimpl Point { fn zero() -> Self { Self { x: 0 } } }\n"
)
_DEFAULT = (
    "pub fn assoc() -> i32 { let point = <Point as Default>::default(); let _value = point.x; 1 }\n"
    "#[derive(Default)]\nstruct Point { x: i64 }\n"
)
_CAST = "pub fn main() { let x: i64 = 1; let y = x as i32; let _value = y; }\n"
_TO_STRING = 'pub fn main() { let s = "a".to_string(); let _value = s.as_str(); }\n'
_STATIC_STR = 'pub fn main() { let s: &\'static str = "a"; let _value = s.len(); }\n'
_PARSE = 'pub fn main() { let n = "1".parse::<i32>().unwrap(); let _value = n; }\n'
_TUPLE = 'pub fn main() { let t = (1, "a"); let _first = t.0; let _second = t.1; }\n'
_ARRAY = "pub fn main() { let a = [1, 2]; let _first = a[0]; let _len = a.len(); }\n"
_OPTION = "pub fn main() { let o = Some(1); if o.is_some() { let _value = o.unwrap(); } }\n"
_CONSTANTS = "pub fn main() { let _max = u32::MAX; let _min = i32::MIN; }\n"
_IF_VALUE = "pub fn main() { let x = 5; let y = if x > 3 { 1 } else { 2 }; let _value = y; }\n"
_MATCH_VALUE = "pub fn main() { let x = 5; let y = match x { 1..=3 => 1, _ => 2 }; let _y = y; }\n"
_WHILE = "pub fn main() { let mut i = 0; while i < 3 { i += 1; } let _value = i; }\n"
_LABEL = "pub fn main() { 'outer: loop { break 'outer; } }\n"
_ASYNC = "pub async fn run() { let _value = fetch().await; }\nasync fn fetch() -> i32 { 1 }\n"
_ANON = "pub fn main() { let _closure = |x: i32| -> i32 { x }; }\n"
_HANDLER = (
    "pub fn handler(req: Request) -> Response { Response { status: req.status } }\n"
    "pub fn status(response: &Response) -> u16 { response.status }\n"
    "struct Request { status: u16 }\nstruct Response { status: u16 }\n"
)


@pytest.mark.parametrize(
    "content",
    [
        _SELF_READS,
        _SUM,
        "struct P { x: i64 }\nimpl P { fn get(&self) -> i64 { self.x } }\n"
        "pub fn use_it(p: &P) -> i64 { p.get() }\n",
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
            "pub fn iterate(items: Vec<Point>) -> i64 { let mut total = 0; "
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
        "pub fn chain() { let v: Vec<Point> = Vec::new(); for p in v { let _value = p.x; } }\n"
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
    assert _check(content) == ()


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (
            "struct P { x: i64 }\nimpl P { fn get(&self) -> i64 { 1 } }\n",
            (("unused.field", 1, 12), ("unused.function", 2, 13)),
        ),
        (
            "struct P { x: i64 }\nimpl P { fn set(&mut self, v: i64) { self.x = v; } "
            "fn get(&self) -> i64 { 1 } }\n",
            (("unused.field", 1, 12), ("unused.function", 2, 13), ("unused.function", 2, 55)),
        ),
        (
            "struct P { x: i64, y: i64 }\nfn read(p: &P) -> i64 { let P { x, .. } = *p; x }\n",
            (("unused.field", 1, 20), ("unused.function", 2, 4)),
        ),
        (
            "struct P { x: i64 }\nfn write(p: &mut P) { p.x = 1; }\n",
            (("unused.field", 1, 12), ("unused.function", 2, 4)),
        ),
        (
            "fn helper() {}\nmod other { fn helper() {} }\nfn main() { helper(); }\n",
            (("unused.function", 2, 16),),
        ),
        (
            "fn helper() {}\nstruct Other;\nimpl Other { fn helper(&self) {} }\n"
            "fn main() { helper(); }\n",
            (("unused.function", 3, 17),),
        ),
    ],
)
def test_rust_unresolved_declarations_are_reported_exactly(
    content: str, expected: tuple[tuple[str, int, int], ...]
) -> None:
    assert _locations(content) == expected


@pytest.mark.parametrize(
    "body",
    [
        "let value = 0; let _value = value + 1;",
        "for value in 0..3 { let _value = value; }",
        "match 1 { 1 => { let value = 1; let _value = value; } _ => {} }",
        "if let Some(value) = Some(1) { let _value = value; }",
        "let (value, _) = (1, 2); let _value = value;",
    ],
)
def test_rust_locals_do_not_count_as_field_reads(body: str) -> None:
    content = "struct P { value: i64 }\npub fn run() { " + body + " }\n"
    findings = [f for f in _check(content) if f.rule == "unused.field"]
    assert [(f.line, f.column) for f in findings] == [(1, 12)]


def test_rust_closure_capture_does_not_read_a_same_named_field() -> None:
    content = """
struct P { x: i64 }
fn run(p: &P) {
    let x = 1;
    let f = || x + 1;
    let _value = f();
}
"""
    findings = [f for f in _check(content) if f.rule == "unused.field"]
    assert [(f.line, f.column) for f in findings] == [(2, 12)]


def test_rust_macro_member_tokens_make_same_named_members_uncertain() -> None:
    content = (
        "struct P { x: i64 }\nimpl P { fn get(&self) -> i64 { self.x } }\n"
        'pub fn run(q: &Q) { println!("{}", q.get()); }\n'
        "struct Q;\nimpl Q { fn get(&self) -> i64 { 0 } }\n"
    )
    assert [f for f in _check(content) if f.rule.startswith("unused.")] == []


def test_rust_static_and_const_bindings_are_not_reported() -> None:
    content = "static COUNTER: u32 = 0;\nconst MAX: usize = 10;\nfn main() { let _max = MAX; }\n"
    assert _check(content) == ()


def test_rust_enum_variant_fields_are_not_struct_fields() -> None:
    content = (
        "enum Shape { Circle(f64), Rectangle { w: f64, h: f64 } }\n"
        "pub fn area(s: &Shape) -> f64 { match s { Shape::Circle(r) => r * r, "
        "Shape::Rectangle { w, h } => w * h } }\n"
    )
    assert _check(content) == ()


def test_rust_unannotated_tail_call_is_not_a_proven_result() -> None:
    content = "fn helper() {}\nfn run() { helper() }\npub fn main() { run(); }\n"
    assert not [f for f in _check(content) if f.rule == "unused.return"]
    discarded = "fn helper() {}\nfn run() { helper(); }\npub fn main() { run(); }\n"
    assert not [f for f in _check(discarded) if f.rule == "unused.return"]


def test_rust_annotated_result_discarded_is_a_warning() -> None:
    content = "fn make() -> i32 { 1 }\npub fn main() { make(); }"
    findings = [f for f in _check(content) if f.rule == "unused.return"]
    assert [(f.line, f.severity) for f in findings] == [(2, "warning")]


def test_rust_contract_parameters_are_checked_per_implementation() -> None:
    content = """
trait Visitor { fn visit(&self, value: i32); }
struct A;
impl Visitor for A { fn visit(&self, value: i32) { let _value = value; } }
struct B;
impl Visitor for B { fn visit(&self, value: i32) {} }
pub fn run(v: &dyn Visitor) { v.visit(1); }
"""
    findings = [f for f in _check(content) if f.rule == "unused.parameter"]
    assert [(f.line, f.column, f.message.split("'")[1]) for f in findings] == [(6, 38, "value")]
