"""Go unresolved assignments resolve package declarations without creating locals."""

import pytest
from test_go_semantic_bindings import _node, _scope_id
from tree_sitter import Node

from pluvy.engine import registry
from pluvy.languages.go.semantic_syntax import GoSemanticSyntax
from pluvy.parsing.treesitter import field
from pluvy.plugins.builtins import builtin_analyzers, tree_parser
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import Symbol
from pluvy.semantics.project import ProjectUsage
from pluvy.source import Language, Source

_VAR_CONST_SOURCE = """package demo

type Key struct { KeyName string }

var packageVarKey Key
var packageVarInit = Key{}
const PackageConst int = 3
const (
\tPackageConstBase = 4
\tPackageConstRepeat
)

func f() {
\tvar localVarKey Key
\tvar localVarInit = Key{}
\t_ = localVarKey
\t_ = localVarInit
\tconst localConst int = 5
\tconst (
\t\tlocalBase = 6
\t\tlocalRepeat
\t)
}
"""

_BLANK_SOURCE = """package demo

func F(items []int, f func() int) {
\t_ = f()
\tfor _, p := range items {
\t\tprintln(p)
\t}
}
"""

_REFRESH_SOURCE = """package main

type Key struct { KeyName string }

func F(m Key, items map[Key]int, ch chan Key) {
\tk = m
\tfor k = range items {
\t\t_ = k
\t}
\tselect {
\tcase k = <-ch:
\t\t_ = k
\t}
}

var k Key
"""


def _go_sources(*files: tuple[str, str]) -> tuple[Source, ...]:
    return tuple(Source(path, code.encode(), Language.GO) for path, code in files)


def _go_indexes(*files: tuple[str, str]) -> tuple[SemanticIndex, ...]:
    parser = tree_parser(Language.GO)
    syntax = GoSemanticSyntax().for_session()
    indexes: list[SemanticIndex] = []
    for path, code in files:
        source = Source(path, code.encode(), Language.GO)
        context = parser.parse(source, Policy())
        index = SemanticIndex(context, syntax)
        context.semantic_index = index
        indexes.append(index)
    ProjectUsage(tuple(indexes)).prepare()
    return tuple(indexes)


def _unused_fields(*files: tuple[str, str]) -> set[str]:
    return {
        finding.message.split("'")[1]
        for finding in registry().analyze_sources(_go_sources(*files), Policy())
        if finding.rule == "unused.field"
    }


def _package_files(
    layout: str,
    imports: str,
    types: str,
    function: str,
    declaration: str,
) -> tuple[tuple[str, str], ...]:
    if layout == "same_file":
        return (("a.go", f"package main\n{imports}\n{types}\n{function}\n{declaration}\n"),)
    return (
        ("a.go", f"package main\n{imports}\n{function}\n"),
        ("b.go", f"package main\n{types}\n{declaration}\n"),
    )


def _symbols(index: SemanticIndex, name: str) -> list[Symbol]:
    return sorted(
        (symbol for symbol in index.symbols() if symbol.name == name),
        key=lambda symbol: symbol.node.start_byte,
    )


def _symbol(index: SemanticIndex, name: str) -> Symbol:
    matches = _symbols(index, name)
    assert len(matches) == 1, [(symbol.kind, symbol.node.start_point.row) for symbol in matches]
    return matches[0]


def _project_symbol(indexes: tuple[SemanticIndex, ...], name: str) -> tuple[Symbol, SemanticIndex]:
    matches = [(symbol, index) for index in indexes for symbol in _symbols(index, name)]
    assert len(matches) == 1, (name, [symbol.kind for symbol, _ in matches])
    return matches[0]


def _identifier(index: SemanticIndex, row: int, name: str) -> Node:
    matches = sorted(
        (
            node
            for node in index.context.nodes
            if node.type == "identifier"
            and node.start_point.row == row
            and index.text(node) == name
        ),
        key=lambda node: node.start_point.column,
    )
    assert len(matches) == 1, (row, name, len(matches))
    return matches[0]


def _target(index: SemanticIndex, container_type: str, name: str = "k") -> Node:
    matches = [
        node
        for node in index.context.nodes
        if node.type == "identifier"
        and index.text(node) == name
        and (parent := node.parent) is not None
        and parent.type == "expression_list"
        and (container := parent.parent) is not None
        and container.type == container_type
        and index.syntax.assignment(container)[0] == parent
    ]
    assert len(matches) == 1, (container_type, name, len(matches))
    return matches[0]


def _assigned_target(index: SemanticIndex, name: str) -> Node:
    matches: list[Node] = []
    for node in index.context.nodes:
        if node.type != "assignment_statement":
            continue
        left, _ = index.syntax.assignment(node)
        if left is None:
            continue
        matches.extend(
            target
            for target in index.syntax.assignment_targets(left)
            if target.type == "identifier" and index.text(target) == name
        )
    assert len(matches) == 1, (name, len(matches))
    return matches[0]


def _resolved(index: SemanticIndex, node: Node) -> Symbol:
    symbol = index.resolve(node)
    assert symbol is not None
    return symbol


def _annotation_text(index: SemanticIndex, symbol: Symbol) -> str:
    annotation = symbol.annotation
    assert annotation is not None
    return index.text(annotation)


def _assert_package_assignment(indexes: tuple[SemanticIndex, ...], container_type: str) -> Symbol:
    symbols = [symbol for index in indexes for symbol in _symbols(index, "k")]
    assert len(symbols) == 1
    symbol = symbols[0]
    assert symbol.kind == "variable"
    owner = next(index for index in indexes if any(item is symbol for item in index.symbols()))
    assert owner.scopes[symbol.scope].node.type == "source_file"
    target = _target(indexes[0], container_type)
    assert _resolved(indexes[0], target).node.id == symbol.node.id
    assert sum(write.id == target.id for write in symbol.writes) == 1
    assert len(symbol.writes) == 2
    assert [item for item in indexes[0].symbols() if item.name == "k" and item is not symbol] == []
    return symbol


@pytest.mark.parametrize("layout", ["same_file", "cross_file"])
def test_plain_assignment_binds_late_and_cross_file_package_variable(layout: str) -> None:
    files = _package_files(
        layout,
        "",
        "type Key struct { KeyName string }",
        "func F(m Key) {\n\tk = m\n}",
        "var k Key",
    )
    indexes = _go_indexes(*files)
    symbol = _assert_package_assignment(indexes, "assignment_statement")
    assert symbol.reads == []


@pytest.mark.parametrize("encoding", ["json", "xml"])
@pytest.mark.parametrize("layout", ["same_file", "cross_file"])
def test_range_assignment_uses_late_and_cross_file_package_variable(
    encoding: str, layout: str
) -> None:
    imports = f'import (\n\t"encoding/{encoding}"\n\t"os"\n)'
    function = (
        "func F(items map[Key]Item) {\n"
        f"\tenc := {encoding}.NewEncoder(os.Stdout)\n"
        "\tfor k = range items {\n"
        "\t\tenc.Encode(k)\n"
        "\t}\n"
        "}"
    )
    files = _package_files(
        layout,
        imports,
        "type Key struct { KeyName string }\ntype Item struct { Public string }",
        function,
        "var k Key",
    )
    indexes = _go_indexes(*files)
    symbol = _assert_package_assignment(indexes, "range_clause")
    assert len(symbol.reads) == 1
    assert _unused_fields(*files) == {"Public"}


@pytest.mark.parametrize("encoding", ["json", "xml"])
@pytest.mark.parametrize("layout", ["same_file", "cross_file"])
def test_receive_assignment_uses_late_and_cross_file_package_variable(
    encoding: str, layout: str
) -> None:
    imports = f'import (\n\t"encoding/{encoding}"\n\t"os"\n)'
    function = (
        "func F(ch chan Key) {\n"
        f"\tenc := {encoding}.NewEncoder(os.Stdout)\n"
        "\tselect {\n"
        "\tcase k = <-ch:\n"
        "\t\tenc.Encode(k)\n"
        "\t}\n"
        "}"
    )
    files = _package_files(
        layout,
        imports,
        "type Key struct { KeyName string }\ntype Item struct { Public string }",
        function,
        "var k Key",
    )
    indexes = _go_indexes(*files)
    symbol = _assert_package_assignment(indexes, "receive_statement")
    assert len(symbol.reads) == 1
    assert _unused_fields(*files) == {"Public"}


@pytest.mark.parametrize(
    ("signature", "body", "expected"),
    [
        ("", "a, b := 1, 2\n\t_ = a\n\t_ = b", {"a": False, "b": False}),
        (
            "items map[Key]Item",
            "for key, value := range items {\n\t\t_ = key\n\t\t_ = value\n\t}",
            {"key": False, "value": True},
        ),
        (
            "ch chan Item",
            "select {\n\tcase received, ok := <-ch:\n\t\t_ = received\n\t\t_ = ok\n\t}",
            {"received": True, "ok": False},
        ),
    ],
)
def test_multi_target_short_declarations_bind_each_target(
    signature: str, body: str, expected: dict[str, bool]
) -> None:
    index = _go_indexes(
        (
            "app.go",
            f"""package demo

type Key struct {{ KeyName string }}
type Item struct {{ Public string }}

func f({signature}) {{
\t{body}
}}
""",
        )
    )[0]
    item_scope = _symbol(index, "Item").class_scope
    assert item_scope is not None
    for name, element in expected.items():
        symbol = _symbol(index, name)
        assert symbol.kind == "variable"
        assert len(symbol.writes) == 1
        assert len(symbol.reads) == 1
        assert symbol.class_scope is (item_scope if element else None)


@pytest.mark.parametrize(
    ("name", "annotation", "scope_type"),
    [
        ("packageVarKey", "Key", "source_file"),
        ("packageVarInit", None, "source_file"),
        ("PackageConst", "int", "source_file"),
        ("PackageConstBase", None, "source_file"),
        ("PackageConstRepeat", None, "source_file"),
        ("localVarKey", "Key", "function_declaration"),
        ("localVarInit", None, "function_declaration"),
        ("localConst", "int", "function_declaration"),
        ("localBase", None, "function_declaration"),
        ("localRepeat", None, "function_declaration"),
    ],
)
def test_var_and_const_declarations_keep_binding_and_annotations(
    name: str, annotation: str | None, scope_type: str
) -> None:
    index = _go_indexes(("app.go", _VAR_CONST_SOURCE))[0]
    symbol = _symbol(index, name)
    assert symbol.kind == "variable"
    assert index.scopes[symbol.scope].node.type == scope_type
    if annotation is None:
        assert symbol.annotation is None
    else:
        assert _annotation_text(index, symbol) == annotation


@pytest.mark.parametrize(
    "body",
    [
        "missing = Key{}\n\tenc.Encode(missing)",
        "for missing = range items {\n\t\tenc.Encode(missing)\n\t}",
        "select {\n\tcase missing = <-ch:\n\t\tenc.Encode(missing)\n\t}",
    ],
)
def test_undeclared_assignment_targets_stay_unbound(body: str) -> None:
    code = f"""package main

import (
\t"encoding/json"
\t"os"
)

type Key struct {{ KeyName string }}
type Item struct {{ Public string }}

func F(items map[Key]Item, ch chan Key) {{
\tenc := json.NewEncoder(os.Stdout)
\t{body}
}}
"""
    index = _go_indexes(("app.go", code))[0]
    assert _symbols(index, "missing") == []
    assert not any(
        index.text(write) == "missing" for symbol in index.symbols() for write in symbol.writes
    )
    assert _unused_fields(("app.go", code)) == {"KeyName", "Public"}


def test_blank_identifier_assignment_keeps_bindings_and_diagnostics() -> None:
    index = _go_indexes(("app.go", _BLANK_SOURCE))[0]
    underscores = _symbols(index, "_")
    assert len(underscores) == 1
    assert underscores[0].kind == "variable"
    assert index.scopes[underscores[0].scope].node.type == "range_clause"
    row = next(row for row, line in enumerate(_BLANK_SOURCE.splitlines()) if "println(p)" in line)
    loop_symbol = _symbol(index, "p")
    assert _resolved(index, _identifier(index, row, "p")).node.id == loop_symbol.node.id
    assert len(loop_symbol.reads) == 1
    sources = _go_sources(("app.go", _BLANK_SOURCE))
    assert [finding.rule for finding in registry().analyze_sources(sources, Policy())] == []


def test_repeated_refresh_keeps_symbol_identity_and_write_count() -> None:
    index = _go_indexes(("app.go", _REFRESH_SOURCE))[0]
    first = _symbol(index, "k")
    write_ids = [write.id for write in first.writes]
    assert len(write_ids) == 4
    for _ in range(2):
        index.refresh()
    again = _symbol(index, "k")
    assert again is first
    assert again.node.id == first.node.id
    assert [write.id for write in again.writes] == write_ids


def _multi_name_var_files(encoding: str, layout: str) -> tuple[tuple[str, str], ...]:
    imports = f'import (\n\t"encoding/{encoding}"\n\t"os"\n)'
    types = "type Item struct { Public string }"
    if layout == "local":
        function = (
            "func F() {\n"
            f"\tenc := {encoding}.NewEncoder(os.Stdout)\n"
            "\tvar y, x Item\n"
            "\t_ = y\n"
            "\tx = Item{}\n"
            "\tenc.Encode(x)\n"
            "}"
        )
        return (("a.go", f"package main\n{imports}\n{types}\n{function}\n"),)
    function = (
        "func F() {\n"
        f"\tenc := {encoding}.NewEncoder(os.Stdout)\n"
        "\t_ = y\n"
        "\tx = Item{}\n"
        "\tenc.Encode(x)\n"
        "}"
    )
    return _package_files(layout, imports, types, function, "var y, x Item")


@pytest.mark.parametrize("encoding", ["json", "xml"])
@pytest.mark.parametrize("layout", ["local", "same_file", "cross_file"])
def test_multi_name_var_declaration_binds_each_name(encoding: str, layout: str) -> None:
    files = _multi_name_var_files(encoding, layout)
    indexes = _go_indexes(*files)
    assert _unused_fields(*files) == set()
    for name in ("y", "x"):
        symbol, owner = _project_symbol(indexes, name)
        assert symbol.kind == "variable"
        assert _annotation_text(owner, symbol) == "Item"
    symbol_x, _ = _project_symbol(indexes, "x")
    target = _assigned_target(indexes[0], "x")
    assert _resolved(indexes[0], target).node.id == symbol_x.node.id
    assert sum(write.id == target.id for write in symbol_x.writes) == 1
    assert len(symbol_x.writes) == 2


def test_multi_name_const_declaration_binds_each_name() -> None:
    index = _go_indexes(
        (
            "app.go",
            """package demo

func f() {
\tconst a, b = 1, 2
\t_ = a
\t_ = b
}
""",
        )
    )[0]
    for name in ("a", "b"):
        symbol = _symbol(index, name)
        assert symbol.kind == "variable"
        assert len(symbol.writes) == 1


@pytest.mark.parametrize("encoding", ["json", "xml"])
def test_multi_name_var_initializer_does_not_type_any_target(encoding: str) -> None:
    code = f"""package main
import (
\t"encoding/{encoding}"
\t"os"
)
type Item struct {{ Public string }}
func pair() (Item, int) {{ return Item{{}}, 1 }}
func F() {{
\tenc := {encoding}.NewEncoder(os.Stdout)
\tvar _, x = pair()
\tenc.Encode(x)
}}
"""
    files = (("app.go", code),)
    assert _unused_fields(*files) == {"Public"}
    index = _go_indexes(*files)[0]
    symbol = _symbol(index, "x")
    assert symbol.value is None
    assert symbol.class_scope is None


_SEMANTIC_PATHS = {
    Language.JAVASCRIPT: "app.js",
    Language.TYPESCRIPT: "app.ts",
    Language.PYTHON: "app.py",
}
_USAGE_RULES = frozenset({"unused.function", "unused.return"})
_RETURN_RULES = frozenset({"unused.return"})
_RV3_CONTROL = """class Item { render() { return 1; } }
class Other { render() { console.log(1); } }
var x = [new Item()];
x[0] = new Other();
x[0].render();
"""
_RV3_CODE = _RV3_CONTROL.replace("x[0] = new Other();\n", "x[0] = new Other();\nvar x;\n")


def _language_index(language: Language, code: str) -> SemanticIndex:
    binding = next(
        analyzer.semantic_binding
        for analyzer in builtin_analyzers()
        if analyzer.definition.language is language
    )
    assert binding is not None
    source = Source(_SEMANTIC_PATHS[language], code.encode(), language)
    context = tree_parser(language).parse(source, Policy())
    index = SemanticIndex(context, binding.syntax.for_session())
    context.semantic_index = index
    ProjectUsage((index,)).prepare()
    return index


def _language_findings(
    language: Language, code: str, rules: frozenset[str]
) -> list[tuple[str, int]]:
    source = Source(_SEMANTIC_PATHS[language], code.encode(), language)
    return [
        (finding.rule, finding.line)
        for finding in registry().analyze_sources((source,), Policy())
        if finding.rule in rules
    ]


@pytest.mark.parametrize(
    "language",
    [
        pytest.param(Language.JAVASCRIPT, id="javascript"),
        pytest.param(Language.TYPESCRIPT, id="typescript"),
    ],
)
def test_valueless_declaration_keeps_withdrawn_element_conflict(language: Language) -> None:
    """Valueless declarations and reassignments in other languages share the assignment write path
    exercised above."""
    findings = _language_findings(language, _RV3_CODE, _USAGE_RULES)
    assert findings == _language_findings(language, _RV3_CONTROL, _USAGE_RULES)
    assert findings == []
    index = _language_index(language, _RV3_CODE)
    assert _symbol(index, "x").class_scope is None


@pytest.mark.parametrize(
    ("language", "code", "declaration_type"),
    [
        pytest.param(
            Language.JAVASCRIPT,
            """class Item { render() { return 1; } }
function x() {}
x = new Item();
x.render();
""",
            "function_declaration",
            id="javascript",
        ),
        pytest.param(
            Language.PYTHON,
            """class Item:
    def render(self) -> int:
        return 1

def x() -> None:
    pass

x = Item()
x.render()
""",
            "function_definition",
            id="python",
        ),
    ],
)
def test_function_reassignment_recomputes_assignment_class_scope(
    language: Language, code: str, declaration_type: str
) -> None:
    findings = _language_findings(language, code, _RETURN_RULES)
    assert len(findings) == 1
    index = _language_index(language, code)
    symbol = _symbol(index, "x")
    assert symbol.value is not None
    assert symbol.value.type == declaration_type
    item_scope = _symbol(index, "Item").class_scope
    assert item_scope is not None
    assert symbol.class_scope is item_scope


def _within_node(node: Node, root: Node) -> bool:
    current: Node | None = node
    while current is not None and current.id != root.id:
        current = current.parent
    return current is not None


_ROLE_FIELDS = {"guard": "alias", "value": "value", "init": "initializer", "rhs": "right"}


def _role_root(switch: Node, role: str) -> Node:
    if role == "clause":
        return next(child for child in switch.named_children if child.type == "type_case")
    parent = field(switch, "initializer") if role == "rhs" else switch
    assert parent is not None
    root = field(parent, _ROLE_FIELDS[role])
    assert root is not None
    return root


def _in_role(switch: Node, node: Node, role: str) -> bool:
    if role == "before":
        return node.end_byte <= switch.start_byte
    if role == "after":
        return node.start_byte >= switch.end_byte
    return _within_node(node, _role_root(switch, role))


def _role_identifier(index: SemanticIndex, name: str, role: str) -> Node:
    switch = _node(index, "type_switch_statement")
    nodes = [
        node
        for node in index.context.nodes
        if node.type == "identifier" and index.text(node) == name and _in_role(switch, node, role)
    ]
    assert len(nodes) == 1, (name, role, len(nodes))
    return nodes[0]


def _type_switch_source(signature: str, body: str) -> str:
    return (
        'package main\n\nimport "encoding/json"\n\n'
        "type Payload struct { Public string }\ntype Fake struct{}\n\n"
        f"{signature} {{\n{body}}}\n"
    )


def _type_switch_index(signature: str, body: str) -> SemanticIndex:
    return _go_indexes(("app.go", _type_switch_source(signature, body)))[0]


def test_type_switch_guard_declares_variable_in_switch_scope() -> None:
    index = _type_switch_index(
        "func Send(enc *json.Encoder, p Payload, value any)",
        "\tswitch enc := value.(type) {\n\tcase Fake:\n\t\tenc.Encode(p)\n\t}\n",
    )
    switch_node = _node(index, "type_switch_statement")
    switch_scope = _scope_id(index, switch_node)
    guard_target = _role_identifier(index, "enc", "guard")
    guard = _resolved(index, guard_target)
    parameter = next(
        symbol for symbol in index.symbols() if symbol.name == "enc" and symbol.kind == "parameter"
    )
    assert (guard.kind, guard.node.id) == ("variable", guard_target.id)
    assert guard is not parameter
    guard_scope = index.scopes[guard.scope].node
    assert guard_scope.type == "expression_list"
    assert guard_scope.parent is not None and guard_scope.parent.id == switch_node.id
    assert guard.scope != switch_scope
    assert index.scopes[guard.scope].parent == switch_scope
    assert _resolved(index, _identifier(index, 10, "enc")) is guard


def test_type_switch_asserted_value_and_following_access_resolve_outer_parameter() -> None:
    index = _type_switch_index(
        "func Send(enc *json.Encoder, p Payload)",
        "\tswitch enc := enc.(type) {\n\tcase Fake:\n\t\t_ = enc\n\t}\n\t_ = enc\n",
    )
    value = _role_identifier(index, "enc", "value")
    parameter = _resolved(index, value)
    guard_target = _role_identifier(index, "enc", "guard")
    guard = _resolved(index, guard_target)
    assert parameter.kind == "parameter"
    assert parameter.writes == []
    assert guard.kind == "variable"
    assert guard is not parameter
    assert _resolved(index, _identifier(index, 10, "enc")) is guard
    assert _resolved(index, _identifier(index, 12, "enc")) is parameter


def test_type_switch_initializer_binding_stays_inside_switch() -> None:
    index = _type_switch_index(
        "func f() any { return nil }\n\nfunc Send(enc *json.Encoder, p Payload)",
        "\tswitch x := f(); guard := x.(type) {\n\tcase Fake:\n\t\t_ = x\n\t\t_ = guard\n\t}\n"
        "\t_ = enc\n\t_ = x\n",
    )
    switch_node = _node(index, "type_switch_statement")
    switch_scope = _scope_id(index, switch_node)
    initializer = _resolved(index, _target(index, "short_var_declaration", "x"))
    value = _role_identifier(index, "x", "value")
    guard = _resolved(index, _role_identifier(index, "guard", "guard"))
    guard_scope = index.scopes[guard.scope].node
    assert initializer.kind == "variable"
    assert index.scopes[initializer.scope].node.id == switch_node.id
    assert _resolved(index, value) is initializer
    assert _resolved(index, _identifier(index, 12, "x")) is initializer
    assert guard.kind == "variable"
    assert guard is not initializer
    assert _resolved(index, _identifier(index, 13, "guard")) is guard
    assert guard_scope.type == "expression_list"
    assert guard_scope.parent is not None and guard_scope.parent.id == switch_node.id
    assert guard.scope != switch_scope
    assert index.scopes[guard.scope].parent == switch_scope
    parameter = _symbol(index, "enc")
    assert parameter.kind == "parameter"
    assert _resolved(index, _identifier(index, 15, "enc")) is parameter
    assert index.resolve(_identifier(index, 16, "x")) is None


def test_fully_shadowed_type_switch_guard_reports_outer_parameter() -> None:
    code = _type_switch_source(
        "func Send(enc *json.Encoder, p Payload, value any)",
        "\tswitch enc := value.(type) {\n\tcase Fake:\n\t\tenc.Encode(p)\n\t}\n",
    )
    findings = registry().analyze_sources((Source("app.go", code.encode(), Language.GO),), Policy())
    unused = [finding for finding in findings if finding.rule == "unused.parameter"]
    assert len(unused) == 1
    assert unused[0].line == 8
    assert "'enc'" in unused[0].message


_TYPE_SWITCH_BINDING_CASES = (
    (
        "func Send(enc *json.Encoder, p Payload, value any)",
        "switch _ = enc.Encode(p); enc := value.(type) { case Fake: _ = enc }",
        (("enc", "init", "param"), ("enc", "guard", "guard"), ("enc", "clause", "guard")),
    ),
    (
        "func Send(enc *json.Encoder, p Payload, value any)",
        "switch enc.Encode(p); enc := value.(type) { case Fake: _ = enc }",
        (("enc", "init", "param"), ("enc", "guard", "guard"), ("enc", "clause", "guard")),
    ),
    (
        "func F(enc any, v any)",
        "switch n := 1; enc := enc.(type) { case string: println(n, enc) }",
        (
            ("enc", "value", "param"),
            ("n", "init", "init"),
            ("enc", "guard", "guard"),
            ("enc", "clause", "guard"),
            ("n", "clause", "init"),
        ),
    ),
    (
        "func F()",
        "x := 1; switch x := x + 1; v := x.(type) { case int: _ = v }; _ = x",
        (
            ("x", "before", "outer"),
            ("x", "rhs", "outer"),
            ("x", "value", "init"),
            ("x", "after", "outer"),
        ),
    ),
    (
        "func f() any { return nil }\nfunc h(a, b any) any { return nil }\n"
        "func Send(enc *json.Encoder, p Payload)",
        "switch x := f(); enc := h(x, enc).(type) { case Fake: enc.Encode(p) }",
        (
            ("x", "value", "init"),
            ("enc", "value", "param"),
            ("enc", "guard", "guard"),
            ("enc", "clause", "guard"),
        ),
    ),
)


@pytest.mark.parametrize(
    ("sig", "body", "checks"),
    _TYPE_SWITCH_BINDING_CASES,
    ids=("rv1", "rv2", "rv3", "outer-x", "asserted-call"),
)
def test_type_switch_initializer_evaluates_outside_guard_scope(
    sig: str, body: str, checks: tuple[tuple[str, str, str], ...]
) -> None:
    code = _type_switch_source(sig, f"\t{body}\n")
    index = _go_indexes(("app.go", code))[0]
    for name, role, expected in checks:
        identifier = _role_identifier(index, name, role)
        symbol = _resolved(index, identifier)
        scope = index.scopes[symbol.scope].node.type
        if expected == "guard":
            assert (symbol.kind, scope) == ("variable", "expression_list")
            if role == "guard":
                assert symbol.node.id == identifier.id
        elif expected == "param":
            assert symbol.kind == "parameter"
        elif expected == "init":
            assert (symbol.kind, scope) == ("variable", "type_switch_statement")
        else:
            assert expected == "outer"
            assert (symbol.kind, scope) == ("variable", "short_var_declaration")
    findings = registry().analyze_sources((Source("app.go", code.encode(), Language.GO),), Policy())
    assert not any(
        finding.rule == "unused.parameter" and "'enc'" in finding.message for finding in findings
    )
