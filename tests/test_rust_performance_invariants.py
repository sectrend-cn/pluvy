"""Deterministic Rust semantic performance invariants and behavior preservation."""

from dataclasses import dataclass

import pytest
from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.languages.rust.encoding import RustEncodingSyntax
from pluvy.languages.rust.paths import RustPathNames
from pluvy.languages.rust.semantic_syntax import RustSemanticSyntax
from pluvy.parsing.treesitter import field, node_text, walk
from pluvy.plugins.builtins import builtin_registry, tree_parser
from pluvy.policy.models import Policy
from pluvy.semantics.aliases import QualifiedNames
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ImportedName, Symbol
from pluvy.source import Language, Source


@dataclass
class _Calls:
    count: int = 0


def _rust_source(content: str, path: str = "Example.rs") -> Source:
    return Source(path, content.encode(), Language.RUST)


def _diagnostics(source: Source, policy: Policy | None = None) -> list[tuple[str, int, int]]:
    findings = builtin_registry().analyze_sources((source,), policy or Policy())
    return sorted((finding.rule, finding.line, finding.column) for finding in findings)


def _dense_rust_encoding(groups: int) -> Source:
    lines = ["fn dense(input: i64) -> i64 {"]
    for index in range(groups):
        lines.append(f"    let text{index} = serde_json::to_string(&(input + {index}));")
        lines.append(f'    log!("{{text{index}}}");')
    lines.append("    0")
    lines.append("}")
    return _rust_source("\n".join(lines) + "\n", "Density.rs")


def _dense_expected(groups: int) -> list[tuple[str, int, int]]:
    expected = [("size.lines", 1, 1), ("size.statements", 1, 1), ("unused.function", 1, 4)]
    expected.extend(("type.broad", 2 + 2 * index, 16 + len(str(index))) for index in range(groups))
    return sorted(expected)


def test_rust_capture_evidence_traverses_each_snapshot_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pluvy.languages.rust.captures import RustCaptureEvidence, RustMacroCall

    calls = _Calls()
    original = RustCaptureEvidence._collect_scopes

    def counted(self: RustCaptureEvidence, root: Node) -> dict[int, tuple[RustMacroCall, ...]]:
        calls.count += 1
        return original(self, root)

    monkeypatch.setattr(RustCaptureEvidence, "_collect_scopes", counted)
    source = _dense_rust_encoding(30)
    diagnostics = _diagnostics(source, Policy(third_party_modules=("serde_json",)))
    assert calls.count == 1
    assert diagnostics == _dense_expected(30)


def test_rust_format_read_names_include_width_and_precision() -> None:
    from pluvy.languages.rust.captures import _capture_names, _read_names

    assert _read_names("{text:w$.p$}") == frozenset({"text", "w", "p"})
    assert _capture_names("{text:w$.p$}") == frozenset({"text"})


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param(
            'let text = serde_json::to_string(&input); log!("{text:w$.p$}");',
            [(1, 33)],
            id="width-and-precision-are-not-inline-captures",
        ),
        pytest.param(
            'let w = serde_json::to_string(&input); log!("{text:w$.p$}"); println!("{w}");',
            [],
            id="width-name-binding-is-not-captured",
        ),
        pytest.param(
            'let text = serde_json::to_string(&input); log!("{text}");',
            [(1, 33)],
            id="inline-capture-reaches-non-print-macro",
        ),
        pytest.param(
            'let text = serde_json::to_string(&input); format!("{text}", text = text);',
            [(1, 33)],
            id="named-argument-covers-format-capture",
        ),
        pytest.param(
            'let text = serde_json::to_string(&input); format!("{text}", text = 1);'
            ' println!("{text}");',
            [],
            id="named-argument-leaves-the-binding-for-print",
        ),
        pytest.param(
            'let text = serde_json::to_string(&input); println!("{text}");',
            [],
            id="print-macro-is-not-an-internal-capture",
        ),
    ],
)
def test_rust_internal_capture_uses_only_inline_capture_names(
    body: str, expected: list[tuple[int, int]]
) -> None:
    content = f"fn run(input: i64) {{ {body} }}\n"
    source = _rust_source(content)
    policy = Policy(third_party_modules=("serde_json",))
    findings = builtin_registry().analyze_sources((source,), policy)
    broad = [(finding.line, finding.column) for finding in findings if finding.rule == "type.broad"]
    assert broad == expected
    assert any(finding.rule == "unused.function" for finding in findings)


def _parameter_symbol(index: SemanticIndex, name: str) -> Symbol:
    node = next(
        node
        for node in walk(index.context.root)
        if node.type == "identifier"
        and node.parent is not None
        and node.parent.type == "parameter"
        and node_text(node) == name
    )
    symbol = index.resolve(node)
    assert symbol is not None
    return symbol


def test_rust_encoding_captures_keep_source_order_and_predicate() -> None:
    content = (
        "fn run(a: &str, b: &str) {\n"
        '    println!("{a}");\n'
        '    log!("{b}");\n'
        '    format!("{a}");\n'
        "}\n"
    )
    source = _rust_source(content)
    parser = tree_parser(Language.RUST)
    index = SemanticIndex(parser.parse(source, Policy()), RustSemanticSyntax())
    encoding = RustEncodingSyntax()
    captured_a = encoding._captures(index, _parameter_symbol(index, "a"))
    captured_b = encoding._captures(index, _parameter_symbol(index, "b"))
    assert tuple(name for name, _ in captured_a) == ("println", "format")
    assert tuple(name for name, _ in captured_b) == ("log",)
    assert [macro.start_byte for _, macro in captured_a] == sorted(
        macro.start_byte for _, macro in captured_a
    )


def test_rust_capture_evidence_owner_is_reused_per_snapshot() -> None:
    from pluvy.languages.rust.captures import CaptureEvidenceOwner

    source = _rust_source('fn run() { log!("value"); }\n')
    root = tree_parser(Language.RUST).tree(source).root_node
    session = RustSemanticSyntax().for_session()
    assert isinstance(session, CaptureEvidenceOwner)
    evidence = session.capture_evidence(root)
    assert session.capture_evidence(root) is evidence
    other = _rust_source('fn other() { log!("other"); }\n')
    other_root = tree_parser(Language.RUST).tree(other).root_node
    other_evidence = session.capture_evidence(other_root)
    assert evidence is not other_evidence


_MODULE_ITEM_CONTAINER = (
    "mod m {\n"
    "    enum E { A }\n"
    "    struct S { f: i64 }\n"
    "    fn value() -> i64 { 1 }\n"
    "    const VALUE: i8 = 1;\n"
    "    struct T(u8);\n"
    "    fn T() -> i64 { 0 }\n"
    "    mod inner { pub fn deep() -> i64 { 2 } }\n"
    "}\n"
)


def test_rust_module_items_preserve_source_order_for_same_named_items() -> None:
    from pluvy.languages.rust.modules import RustModuleItems

    source = _rust_source(_MODULE_ITEM_CONTAINER)
    root = tree_parser(Language.RUST).tree(source).root_node
    module = next(node for node in walk(root) if node.type == "mod_item")
    items = RustModuleItems()
    same = items.named(module, "T")
    assert tuple(item.type for item in same) == ("struct_item", "function_item")
    assert tuple(node_text(item) for item in same) == ("struct T(u8);", "fn T() -> i64 { 0 }")
    assert items.named(module, "missing") == ()


def _module_path_source(count: int) -> Source:
    lines = ["mod m {"]
    for index in range(count):
        lines.append(f"    pub fn v{index}() -> i64 {{ {index} }}")
    lines.extend(("    pub fn used() -> i64 { self::v0() }", "}", "fn run() -> i64 {"))
    for index in range(count):
        lines.append(f"    let _a{index} = crate::m::v{index}();")
    lines.extend(("    crate::m::missing()", "}", ""))
    return _rust_source("\n".join(lines), "Dense.rs")


def test_rust_module_uses_keeps_root_only_signature_and_unresolved() -> None:
    from pluvy.languages.rust.modules import _module_uses

    source = _module_path_source(50)
    root = tree_parser(Language.RUST).tree(source).root_node
    uses = _module_uses(root)
    assert uses.unresolved == frozenset({"missing"})
    assert uses.external is False


def test_rust_module_item_index_builds_once_per_container(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pluvy.languages.rust.modules import RustModuleItems, _module_uses

    calls: list[int] = []
    original = RustModuleItems._build_index

    def counted(self: RustModuleItems, container: Node) -> dict[str, tuple[Node, ...]]:
        calls.append(container.id)
        return original(self, container)

    monkeypatch.setattr(RustModuleItems, "_build_index", counted)
    source = _module_path_source(50)
    root = tree_parser(Language.RUST).tree(source).root_node
    module = next(node for node in walk(root) if node.type == "mod_item")
    uses = _module_uses(root)
    assert uses.unresolved == frozenset({"missing"})
    assert set(calls) == {root.id, module.id}
    assert len(calls) == 2


def test_rust_module_item_index_is_shared_across_readers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pluvy.languages.rust.modules import RustModuleItems

    calls: list[int] = []
    original = RustModuleItems._build_index

    def counted(self: RustModuleItems, container: Node) -> dict[str, tuple[Node, ...]]:
        calls.append(container.id)
        return original(self, container)

    monkeypatch.setattr(RustModuleItems, "_build_index", counted)
    diagnostics = _diagnostics(_module_path_source(50))
    assert diagnostics == [("size.lines", 54, 1), ("unused.function", 54, 4)]
    assert len(calls) == len(set(calls))
    assert len(calls) == 2


_ALIAS_TARGETS = frozenset({"c::go", "Y", "alias0", "k::ptr::null::<i64>"})
_IMPORT_CALLEE_EXPECTATIONS: dict[str, str] = {
    "c::go": "Example::a::b::go",
    "Y": "crate::x::Y",
    "alias0": "crate::items::I0",
    "k::ptr::null::<i64>": "core::ptr::null",
    "crate::x::Y::make": "crate::x::Y::make",
    "crate::deep::inner": "crate::deep::inner",
    "self::N": "N",
    "super::top": "super::top",
    "serde_json::to_string": "serde_json::to_string",
}


def _import_density_source(calls: int) -> Source:
    lines = [
        "use crate::x::Y;",
        "use a::b as c;",
        "use a::*;",
        "extern crate core as k;",
    ]
    lines.extend(f"use crate::items::I{index} as alias{index};" for index in range(36))
    items = " ".join(f"pub fn I{index}() -> i64 {{ {index} }}" for index in range(36))
    lines.extend(
        (
            "mod x { pub fn Y() -> i64 { 0 } pub fn make() -> i64 { 1 } }",
            "mod a { pub mod b { pub fn go() -> i64 { 2 } } }",
            f"mod items {{ {items} }}",
            "mod deep { pub fn N() -> i64 { 4 } pub fn inner() -> i64 "
            "{ self::N() + super::top() } }",
            "fn top() -> i64 { 5 }",
            "fn run() -> i64 {",
        )
    )
    targets = ("c::go()", "Y()", "alias0()", "k::ptr::null::<i64>() as i64")
    lines.extend(f"    let _v{index} = {targets[index % len(targets)]};" for index in range(calls))
    lines.extend(
        (
            "    let _p = crate::x::Y::make();",
            "    let _q = crate::deep::inner();",
            "    let _s = serde_json::to_string(&1);",
            "    0",
            "}",
        )
    )
    return _rust_source("\n".join(lines) + "\n")


def _qualified_alias_calls(
    index: SemanticIndex, names: QualifiedNames, encoding: RustEncodingSyntax
) -> tuple[int, dict[str, str]]:
    alias_calls = 0
    results: dict[str, str] = {}
    for node in walk(index.context.root):
        if node.type != "call_expression":
            continue
        callee = field(node, "function")
        if callee is None:
            continue
        text = node_text(callee)
        results[text] = encoding.qualified(callee, names)
        if text in _ALIAS_TARGETS:
            alias_calls += 1
    return alias_calls, results


def test_rust_imported_aliases_resolve_without_re_reading_imports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _Calls()
    original = RustSemanticSyntax.imports

    def counted(self: RustSemanticSyntax, context: TreeContext) -> tuple[ImportedName, ...]:
        calls.count += 1
        return original(self, context)

    monkeypatch.setattr(RustSemanticSyntax, "imports", counted)
    source = _import_density_source(100)
    policy = Policy(third_party_modules=("serde_json",))
    parser = tree_parser(Language.RUST)
    index = SemanticIndex(parser.parse(source, policy), RustSemanticSyntax())
    baseline = calls.count
    names = QualifiedNames(index, RustPathNames())
    alias_calls, results = _qualified_alias_calls(index, names, RustEncodingSyntax())
    assert baseline == 1
    assert calls.count == baseline
    assert alias_calls == 100
    assert results == _IMPORT_CALLEE_EXPECTATIONS


def _assert_session_caches_empty(syntax: RustSemanticSyntax) -> None:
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


class _ConfiguredRustSyntax(RustSemanticSyntax):
    def __init__(self, marker: str) -> None:
        super().__init__()
        self.marker = marker

    def builtin_converter(self, name: str) -> bool:
        return name == self.marker or super().builtin_converter(name)


def test_rust_for_session_keeps_subclass_and_instance_configuration() -> None:
    composed = _ConfiguredRustSyntax("custom")
    first = composed.for_session()
    second = composed.for_session()
    assert first is not composed and second is not composed
    assert first is not second
    assert isinstance(first, _ConfiguredRustSyntax)
    assert isinstance(second, _ConfiguredRustSyntax)
    assert first.marker == "custom" and second.marker == "custom"
    assert first.builtin_converter("custom") and second.builtin_converter("custom")
    assert not RustSemanticSyntax().builtin_converter("custom")
    _assert_session_caches_empty(composed)
    _assert_distinct_caches(composed, first)
    _assert_distinct_caches(composed, second)
    _assert_distinct_caches(first, second)


_SESSION_SOURCE = (
    "mod m { pub fn value() -> i64 { 1 } }\n"
    "use crate::m::value as alias;\n"
    "fn run(input: i64) -> i64 {\n"
    "    let text = serde_json::to_string(&input);\n"
    '    log!("{text}");\n'
    "    alias()\n"
    "}\n"
)


def test_rust_sessions_keep_composed_stateless_and_caches_isolated() -> None:
    parser = tree_parser(Language.RUST)
    policy = Policy(third_party_modules=("serde_json",))
    source = _rust_source(_SESSION_SOURCE)
    composed = RustSemanticSyntax()
    binding = SemanticBinding(parser, composed)
    first = AnalysisSession(policy)
    first.prepare((source,), {Language.RUST: binding})
    second = AnalysisSession(policy)
    second.prepare((source,), {Language.RUST: binding})
    first_syntax = first.context(source, parser).require_index().syntax
    second_syntax = second.context(source, parser).require_index().syntax
    assert isinstance(first_syntax, RustSemanticSyntax)
    assert isinstance(second_syntax, RustSemanticSyntax)
    assert first_syntax is not composed and second_syntax is not composed
    assert first_syntax is not second_syntax
    _assert_session_caches_empty(composed)
    _assert_distinct_caches(composed, first_syntax)
    _assert_distinct_caches(composed, second_syntax)
    _assert_distinct_caches(first_syntax, second_syntax)
    root = first.context(source, parser).require_index().context.root
    first_capture = first_syntax.capture_evidence(root)
    second_capture = second_syntax.capture_evidence(root)
    assert first_capture is not second_capture
    first_items = first_syntax.module_items(root)
    second_items = second_syntax.module_items(root)
    assert first_items is not second_items
    first_names = first_syntax.scope_names(root)
    second_names = second_syntax.scope_names(root)
    assert first_names is not second_names
    assert first_syntax.capture_evidence(root) is first_capture
    assert first_syntax.module_items(root) is first_items
    assert first_syntax.scope_names(root) is first_names
    _assert_session_caches_empty(composed)


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        pytest.param(
            'fn run(input: i64) { let text = serde_json::to_string(&input); log!("{text}"); }\n',
            [("type.broad", 1, 33), ("unused.function", 1, 4)],
            id="internal-inline-capture",
        ),
        pytest.param(
            "fn run(input: i64) { let w = serde_json::to_string(&input); "
            'log!("{text:w$.p$}"); println!("{w}"); }\n',
            [("unused.function", 1, 4)],
            id="internal-width-name-not-capture",
        ),
        pytest.param(
            "fn run(input: i64, other: &str) { let text = serde_json::to_string(&input); "
            'format!("{text}", text = other); println!("{text}"); }\n',
            [("unused.function", 1, 4)],
            id="internal-named-argument-override",
        ),
        pytest.param(
            "fn run(input: i64) { let text = serde_json::to_string(&input); "
            'format!("{text}"); println!("{text}"); }\n',
            [("type.broad", 1, 33), ("unused.function", 1, 4)],
            id="internal-format-capture",
        ),
        pytest.param(
            "fn run(input: i64) { let text = serde_json::to_string(&input); "
            'println!("{text}"); }\n',
            [("unused.function", 1, 4)],
            id="internal-print-macro",
        ),
        pytest.param(
            "fn run(input: i64) { let text = serde_json::to_string(&input); "
            'fn inner() { log!("{text}"); } println!("{text}"); }\n',
            [("unused.function", 1, 4), ("unused.function", 1, 67)],
            id="internal-nested-function-isolated",
        ),
        pytest.param(
            'fn run(input: i64) { log!("{text}"); '
            'let text = serde_json::to_string(&input); println!("{text}"); }\n',
            [("unused.function", 1, 4)],
            id="internal-macro-before-let",
        ),
        pytest.param(
            "mod a {\n"
            "    pub enum Both { A }\n"
            "    pub fn Both() -> i64 { 1 }\n"
            "    pub fn use_self() { let _: self::Both = self::Both::A; }\n"
            "}\n"
            "fn Both() -> i64 { 2 }\n"
            "pub fn run() { let _: crate::a::Both = crate::a::Both::A; }\n",
            [("unused.function", 6, 4)],
            id="paths-crate-self-namespaces",
        ),
        pytest.param(
            "mod a {\n"
            "    pub fn value() -> i64 { 1 }\n"
            "    pub mod b { pub fn run() -> i64 { super::value() } }\n"
            "}\n"
            "pub fn run() -> i64 { crate::a::b::run() }\n",
            [],
            id="paths-super",
        ),
        pytest.param(
            "mod a {\n"
            "    pub fn value() -> i64 { 1 }\n"
            "    pub mod b { pub fn value() -> i64 { 2 } "
            "pub fn run() -> i64 { self::value() + super::value() } }\n"
            "}\n"
            "pub fn run() -> i64 { crate::a::b::run() }\n",
            [],
            id="paths-self-super-same-name",
        ),
        pytest.param(
            "mod inner { pub fn value() -> i64 { 1 } }\n"
            "fn value() -> i64 { 2 }\n"
            "use crate::inner as alias;\n"
            "pub fn run() -> i64 { alias::value() }\n",
            [("unused.function", 2, 4)],
            id="use-reexport-alias",
        ),
        pytest.param(
            "mod inner { pub fn value() -> i64 { 1 } }\n"
            "fn value() -> i64 { 2 }\n"
            "use crate::inner::value as renamed;\n"
            "pub fn run() -> i64 { renamed() }\n",
            [("unused.function", 2, 4)],
            id="use-import-alias",
        ),
        pytest.param(
            "mod external;\nfn value() -> i64 { 2 }\npub fn run() -> i64 { external::value() }\n",
            [],
            id="mod-external-declaration",
        ),
        pytest.param(
            "struct S;\n"
            "impl S { fn hidden() -> i64 { 1 } }\n"
            "fn hidden() -> i64 { 2 }\n"
            "pub fn run() -> i64 { hidden() }\n",
            [("unused.function", 2, 13)],
            id="impl-member-is-not-bare",
        ),
        pytest.param(
            "trait T { fn hidden() -> i64 { 1 } }\n"
            "struct S;\n"
            "impl T for S {}\n"
            "fn hidden() -> i64 { 2 }\n"
            "pub fn run() -> i64 { hidden() }\n",
            [],
            id="trait-member-is-not-bare",
        ),
        pytest.param(
            "fn value() -> i64 { 1 }\n"
            "pub fn run(pair: (i64, i64)) -> i64 {\n"
            "    let (left, right) = pair;\n"
            "    let value = left;\n"
            "    { let value = right; let _ = value; }\n"
            "    value\n"
            "}\n",
            [("unused.function", 1, 4)],
            id="tuple-pattern-and-shadowing",
        ),
        pytest.param(
            "fn helper() -> i64 { 1 }\n"
            "pub fn run() -> i64 { let value = 1; { let value = 2; let _ = value; } value }\n",
            [("unused.function", 1, 4)],
            id="nested-block-shadowing",
        ),
    ],
)
def test_rust_semantic_equivalence_findings(
    content: str, expected: list[tuple[str, int, int]]
) -> None:
    source = _rust_source(content)
    assert not tree_parser(Language.RUST).tree(source).root_node.has_error
    assert _diagnostics(source) == sorted(expected)


_RUST_ANNOTATION_MODULE = "mod serde_json { pub struct Value; pub struct A; pub struct B; }\n"
_RUST_ENCODER_MODULE = (
    "mod serde_json { pub struct Value; pub struct A; pub struct B; "
    "pub fn to_string<T>(_: T) -> String { String::new() } }\n"
)
_RUST_TRANSMUTE_MODULE = (
    "mod std { pub struct A; pub struct B; "
    "pub mod mem { pub fn transmute<T, U>(_: T) -> U { unimplemented!() } } }\n"
)


def _nested_use(root: str, order: str) -> str:
    entries = "A, ::{B}" if order == "A" else "::{B}, A"
    return f"use {root}::{{{entries}}};\n"


def _nested_case(module: str, root: str, order: str, body: str) -> str:
    return module + _nested_use(root, order) + body


@pytest.mark.parametrize(
    ("module", "root", "order", "body", "expected"),
    [
        pytest.param(
            _RUST_ANNOTATION_MODULE,
            "serde_json",
            "A",
            "pub fn f(x: serde_json::Value) {}\n",
            [("unused.parameter", 3, 10)],
            id="annotation-a-first",
        ),
        pytest.param(
            _RUST_ANNOTATION_MODULE,
            "serde_json",
            "B",
            "pub fn f(x: serde_json::Value) {}\n",
            [("type.broad", 3, 13), ("unused.parameter", 3, 10)],
            id="annotation-b-first",
        ),
        pytest.param(
            _RUST_ENCODER_MODULE,
            "serde_json",
            "A",
            "pub fn f() { serde_json::to_string(1); }\n",
            [],
            id="encoder-a-first",
        ),
        pytest.param(
            _RUST_ENCODER_MODULE,
            "serde_json",
            "B",
            "pub fn f() { serde_json::to_string(1); }\n",
            [("type.broad", 3, 14)],
            id="encoder-b-first",
        ),
        pytest.param(
            _RUST_TRANSMUTE_MODULE,
            "std",
            "A",
            "pub fn f() { std::mem::transmute(1u8); }\n",
            [],
            id="transmute-a-first",
        ),
        pytest.param(
            _RUST_TRANSMUTE_MODULE,
            "std",
            "B",
            "pub fn f() { std::mem::transmute(1u8); }\n",
            [("type.assertion", 3, 14)],
            id="transmute-b-first",
        ),
    ],
)
def test_rust_nested_import_order_keeps_head_diagnostics(
    module: str,
    root: str,
    order: str,
    body: str,
    expected: list[tuple[str, int, int]],
) -> None:
    source = _rust_source(_nested_case(module, root, order, body), "lib.rs")
    assert _diagnostics(source) == sorted(expected)


@pytest.mark.parametrize(
    ("content", "third_party", "expected"),
    [
        pytest.param(
            "use a::b as c;\npub fn f() { c::run(); }\n",
            (),
            [],
            id="alias-import",
        ),
        pytest.param(
            "mod x { pub struct Y; pub struct Z; }\n"
            "use crate::x::{Y, Z};\n"
            "pub fn f(y: Y, z: Z) {}\n",
            (),
            [("unused.parameter", 3, 10), ("unused.parameter", 3, 16)],
            id="scoped-use-list",
        ),
        pytest.param(
            "extern crate core as k;\npub fn f(x: k::mem::MaybeUninit<u8>) {}\n",
            (),
            [("unused.parameter", 2, 10)],
            id="extern-crate-alias",
        ),
        pytest.param(
            "use serde_json::Value;\npub fn f(value: Value) {}\n",
            ("serde_json",),
            [("type.broad", 2, 17), ("unused.parameter", 2, 10)],
            id="configured-crate-root",
        ),
        pytest.param(
            "use ::serde_json::{A, ::{B}};\npub fn f(x: serde_json::Value) {}\n",
            (),
            [("type.broad", 2, 13), ("unused.parameter", 2, 10)],
            id="absolute-nested-import",
        ),
        pytest.param(
            "mod x { pub struct Y; }\nuse crate::x::Y;\npub fn f(x: Y) {}\n",
            (),
            [("unused.parameter", 3, 10)],
            id="single-import",
        ),
        pytest.param(
            "mod x { pub struct Y; }\nuse crate::x::*;\npub fn f(x: Y) {}\n",
            (),
            [("unused.parameter", 3, 10)],
            id="wildcard-import",
        ),
    ],
)
def test_rust_import_binding_controls_keep_head_diagnostics(
    content: str, third_party: tuple[str, ...], expected: list[tuple[str, int, int]]
) -> None:
    source = _rust_source(content, "lib.rs")
    policy = Policy(third_party_modules=third_party)
    assert _diagnostics(source, policy) == sorted(expected)


def _nested_import_index(order: str) -> tuple[SemanticIndex, RustSemanticSyntax]:
    content = _nested_case(
        _RUST_ANNOTATION_MODULE,
        "serde_json",
        order,
        "pub fn f(x: serde_json::Value) {}\n",
    )
    source = _rust_source(content, "lib.rs")
    syntax = RustSemanticSyntax().for_session()
    context = tree_parser(Language.RUST).parse(source, Policy())
    return SemanticIndex(context, syntax), syntax


@pytest.mark.parametrize(
    ("order", "expected_module"),
    [("A", "lib::serde_json"), ("B", "serde_json")],
)
def test_rust_imported_entry_owner_keeps_first_nested_module(
    order: str, expected_module: str
) -> None:
    from pluvy.languages.rust.paths import ImportedEntryOwner

    index, syntax = _nested_import_index(order)
    assert isinstance(syntax, ImportedEntryOwner)
    entries = tuple(entry for entry in index.import_entries() if entry.name == "serde_json")
    assert len(entries) == 2
    node_id = entries[0].node.id
    assert all(entry.node.id == node_id for entry in entries)
    assert tuple(entry.module for entry in entries) == (
        expected_module,
        "serde_json" if order == "A" else "lib::serde_json",
    )
    selected = syntax.imported_entry(index, node_id, "serde_json")
    assert selected is not None
    assert selected.module == expected_module
    evidence = syntax.import_evidence(index.context)
    assert evidence.primary[node_id].module == expected_module
    assert sum(1 for entry in evidence.entries if entry.node.id == node_id) == 2
