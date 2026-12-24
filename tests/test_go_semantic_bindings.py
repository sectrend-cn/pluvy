"""Go short declarations, range, receive and named results bind in statement order."""

import pytest
from tree_sitter import Node

from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.engine import registry
from pluvy.languages.go.plugin import GoLanguage
from pluvy.languages.go.semantic_syntax import GoSemanticSyntax
from pluvy.parsing.treesitter import field
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import Symbol
from pluvy.source import Language, Source


def _go_index(content: str) -> SemanticIndex:
    source = Source("app.go", content.encode(), Language.GO)
    binding = SemanticBinding(GoLanguage().parser, GoSemanticSyntax())
    session = AnalysisSession(Policy())
    session.prepare((source,), {Language.GO: binding})
    return session.context(source, binding.parser).require_index()


def _finding_messages(rule: str, content: str) -> set[str]:
    sources = (Source("app.go", content.encode(), Language.GO),)
    return {
        finding.message
        for finding in registry().analyze_sources(sources, Policy())
        if finding.rule == rule
    }


def _finding_count(rule: str, content: str) -> int:
    sources = (Source("app.go", content.encode(), Language.GO),)
    return sum(
        1 for finding in registry().analyze_sources(sources, Policy()) if finding.rule == rule
    )


def _finding_locations(rule: str, content: str, policy: Policy) -> list[tuple[int, int]]:
    sources = (Source("app.go", content.encode(), Language.GO),)
    return [
        (finding.line, finding.column)
        for finding in registry().analyze_sources(sources, policy)
        if finding.rule == rule
    ]


def _unused_fields(content: str) -> set[str]:
    return {message.split("'")[1] for message in _finding_messages("unused.field", content)}


def _symbols(index: SemanticIndex, name: str) -> list[Symbol]:
    return sorted(
        (symbol for symbol in index.symbols() if symbol.name == name),
        key=lambda symbol: symbol.node.start_byte,
    )


def _symbol(index: SemanticIndex, name: str) -> Symbol:
    matches = _symbols(index, name)
    assert len(matches) == 1, [(symbol.kind, symbol.node.start_point.row) for symbol in matches]
    return matches[0]


def _identifier(index: SemanticIndex, row: int, name: str, occurrence: int = 0) -> Node:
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
    assert len(matches) > occurrence, (row, name, occurrence, len(matches))
    return matches[occurrence]


def _resolved(index: SemanticIndex, node: Node) -> Symbol:
    symbol = index.resolve(node)
    assert symbol is not None
    return symbol


def _node(index: SemanticIndex, node_type: str) -> Node:
    matches = [node for node in index.context.nodes if node.type == node_type]
    assert len(matches) == 1, (node_type, len(matches))
    return matches[0]


def _scope_id(index: SemanticIndex, node: Node) -> int:
    matches = [scope_id for scope_id, scope in enumerate(index.scopes) if scope.node.id == node.id]
    assert len(matches) == 1, (node.type, len(matches))
    return matches[0]


def _within(index: SemanticIndex, scope: int, ancestor: int) -> bool:
    current: int | None = scope
    while current is not None:
        if current == ancestor:
            return True
        current = index.scopes[current].parent
    return False


def _rows(nodes: list[Node]) -> list[int]:
    return [node.start_point.row for node in nodes]


def _annotation_text(index: SemanticIndex, symbol: Symbol) -> str:
    annotation = symbol.annotation
    assert annotation is not None
    return index.text(annotation)


@pytest.mark.parametrize("encoding", ["json", "xml"])
def test_range_binding_prevents_encoder_consuming_receiver_fields(encoding: str) -> None:
    code = f"""package main
import (
	"encoding/{encoding}"
	"os"
)
type Item struct {{ Name string }}
type Payload struct {{
	Public string
	Items []Item
}}
func (p *Payload) EncodeAll() {{
	enc := {encoding}.NewEncoder(os.Stdout)
	for _, p := range p.Items {{
		enc.Encode(p)
	}}
}}
"""
    assert _unused_fields(code) == {"Public"}


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("for i := range data {\n\t\tfmt.Println(i)\n\t}", 1),
        ("for i, _ := range data {\n\t\tfmt.Println(i)\n\t}", 1),
        ("fmt.Println(data)", 0),
    ],
)
def test_range_target_does_not_forward_marshaled_payload(statement: str, expected: int) -> None:
    code = f"""package main
import (
\t"encoding/json"
\t"fmt"
)
func F() {{
\tdata, _ := json.Marshal(42)
\t{statement}
}}
"""
    assert _finding_count("type.broad", code) == expected


@pytest.mark.parametrize("encoding", ["json", "xml"])
def test_receive_binding_does_not_inherit_outer_encoder(encoding: str) -> None:
    code = f"""package main
import (
	"encoding/{encoding}"
	"os"
)
type Payload struct {{ Public string }}
type Fake struct {{}}
func (f *Fake) Encode(v Payload) error {{ return nil }}
func run(ch chan *Fake) {{
	enc := {encoding}.NewEncoder(os.Stdout)
	select {{
	case enc := <-ch:
		enc.Encode(Payload{{}})
	}}
	_ = enc
}}
"""
    assert _unused_fields(code) == {"Public"}


@pytest.mark.parametrize("encoding", ["json", "xml"])
@pytest.mark.parametrize(
    ("type_declarations", "signature", "body", "expected"),
    [
        ("", "items []Item", "for i := range items { enc.Encode(i) }", {"Public"}),
        ("", "ch chan Item", "select { case _, ok := <-ch: enc.Encode(ok) }", {"Public"}),
        ("", "items []Item", "for _, v := range items { enc.Encode(v) }", set()),
        ("", "ch chan Item", "select { case v := <-ch: enc.Encode(v) }", set()),
        (
            "type Key struct { KeyName string }\n",
            "items map[Key]Item",
            "for k := range items { enc.Encode(k) }",
            {"KeyName", "Public"},
        ),
    ],
)
def test_range_and_receive_targets_keep_only_element_evidence(
    encoding: str, type_declarations: str, signature: str, body: str, expected: set[str]
) -> None:
    code = f"""package main
import (
\t"encoding/{encoding}"
\t"os"
)
{type_declarations}type Item struct {{ Public string }}
func F({signature}) {{
\tenc := {encoding}.NewEncoder(os.Stdout)
\t{body}
}}
"""
    assert _unused_fields(code) == expected


@pytest.mark.parametrize(
    ("signature", "body", "name", "element"),
    [
        ("items []Item", "for i := range items {\n\t\t_ = i\n\t}", "i", False),
        ("ch chan Item", "select {\n\tcase _, ok := <-ch:\n\t\t_ = ok\n\t}", "ok", False),
        ("items map[Key]Item", "for k := range items {\n\t\t_ = k\n\t}", "k", False),
        ("items []Item", "for _, v := range items {\n\t\t_ = v\n\t}", "v", True),
        ("ch chan Item", "select {\n\tcase v := <-ch:\n\t\t_ = v\n\t}", "v", True),
    ],
)
def test_iteration_bindings_retain_only_element_class_scope(
    signature: str, body: str, name: str, element: bool
) -> None:
    index = _go_index(
        f"""package demo

type Key struct {{ KeyName string }}
type Item struct {{ Public string }}

func f({signature}) {{
\t{body}
}}
"""
    )
    target = _symbol(index, name)
    assert target.kind == "variable"
    assert target.value is None
    if element:
        item_scope = _symbol(index, "Item").class_scope
        assert item_scope is not None
        assert target.class_scope is item_scope
    else:
        assert target.class_scope is None


def test_range_index_does_not_inherit_third_party_result_boundary() -> None:
    code = """package demo
import "strings"
func F(s string) {
\tfor i := range strings.Fields(s) {
\t\tprintln(i)
\t}
}
"""
    findings = _finding_locations("type.boundary", code, Policy(third_party_modules=("strings",)))
    assert findings == [(4, 17)]


@pytest.mark.parametrize("encoding", ["json", "xml"])
def test_labeled_short_declaration_binds_following_statements(encoding: str) -> None:
    code = f"""package main
import (
\t"encoding/{encoding}"
\t"os"
)
type Item struct {{ Public string }}
func F() {{
\tenc := {encoding}.NewEncoder(os.Stdout)
\tgoto L
L: v := Item{{}}
\tenc.Encode(v)
}}
"""
    assert _unused_fields(code) == set()


def test_labeled_short_declaration_read_binds_once() -> None:
    index = _go_index(
        """package demo

func f() {
\tgoto L
L: v := 1
\tprintln(v)
}
"""
    )
    symbol = _symbol(index, "v")
    assert symbol.kind == "variable"
    assert len(symbol.reads) == 1
    assert _rows(symbol.reads) == [5]
    assert _resolved(index, _identifier(index, 5, "v")).node.id == symbol.node.id


def test_range_right_hand_side_resolves_outer_and_body_resolves_loop_binding() -> None:
    index = _go_index(
        """package demo

type Item struct { Name string }

type Payload struct { Items []Item }

func (p *Payload) Drain() {
\tfor _, p := range p.Items {
\t\t_ = p
\t}
}
"""
    )
    receiver = next(symbol for symbol in _symbols(index, "p") if symbol.node.start_point.row == 6)
    loop = next(symbol for symbol in _symbols(index, "p") if symbol.node.start_point.row == 7)
    assert receiver.kind == "variable" and loop.kind == "variable"
    assert _resolved(index, _identifier(index, 7, "p", 1)).node.id == receiver.node.id
    assert _resolved(index, _identifier(index, 8, "p")).node.id == loop.node.id
    assert _rows(receiver.reads) == [7]
    assert _rows(loop.reads) == [8]
    range_clause = _node(index, "range_clause")
    for_statement = _node(index, "for_statement")
    assert index.scopes[loop.scope].node.id == range_clause.id
    for_scope = _scope_id(index, for_statement)
    assert _within(index, loop.scope, for_scope)
    assert index.scopes[loop.scope].parent == for_scope
    targets, iterable = index.syntax.iteration(for_statement)
    assert [index.text(target) for target in targets] == ["p"]
    assert iterable is not None and index.text(iterable) == "p.Items"


def test_uses_before_short_declaration_resolve_to_outer_binding() -> None:
    index = _go_index(
        """package demo

func f(x int, z int) {
\tprintln(x)
\t{
\t\tx := x + 1
\t\tz := z + 1
\t\tprintln(x)
\t\tprintln(z)
\t}
}
"""
    )
    x_symbols = _symbols(index, "x")
    assert sorted(symbol.kind for symbol in x_symbols) == ["parameter", "variable"]
    parameter_x, new_x = x_symbols
    z_symbols = _symbols(index, "z")
    assert sorted(symbol.kind for symbol in z_symbols) == ["parameter", "variable"]
    parameter_z, new_z = z_symbols
    assert new_x.scope != parameter_x.scope and new_z.scope != parameter_z.scope
    assert _resolved(index, _identifier(index, 3, "x")).node.id == parameter_x.node.id
    assert _resolved(index, _identifier(index, 5, "x", 1)).node.id == parameter_x.node.id
    assert _resolved(index, _identifier(index, 6, "z", 1)).node.id == parameter_z.node.id
    assert _resolved(index, _identifier(index, 7, "x")).node.id == new_x.node.id
    assert _resolved(index, _identifier(index, 8, "z")).node.id == new_z.node.id
    assert _rows(parameter_x.reads) == [3, 5]
    assert _rows(parameter_z.reads) == [6]
    assert _rows(new_x.reads) == [7]
    assert _rows(new_z.reads) == [8]


def test_range_and_receive_assignments_write_existing_symbols_idempotently() -> None:
    index = _go_index(
        """package demo

func f(items []int, ch chan int) {
\ti := 0
\tx := 0
\tfor i = range items {
\t\t_ = i
\t}
\tselect {
\tcase x = <-ch:
\t\t_ = x
\t}
}
"""
    )
    i_symbol = _symbol(index, "i")
    x_symbol = _symbol(index, "x")
    assert _rows(i_symbol.writes) == [3, 5]
    assert _rows(x_symbol.writes) == [4, 9]
    assert _rows(i_symbol.reads) == [6]
    assert _rows(x_symbol.reads) == [10]
    assert _resolved(index, _identifier(index, 6, "i")).node.id == i_symbol.node.id
    assert _resolved(index, _identifier(index, 10, "x")).node.id == x_symbol.node.id
    assert _resolved(index, _identifier(index, 5, "i")).node.id == i_symbol.node.id
    assert _resolved(index, _identifier(index, 9, "x")).node.id == x_symbol.node.id
    assert index.syntax.iteration(_node(index, "for_statement")) == ((), None)
    index.refresh()
    assert _rows(_symbol(index, "i").writes) == [3, 5]
    assert _rows(_symbol(index, "x").writes) == [4, 9]
    assert _symbol(index, "i").node.id == i_symbol.node.id
    assert _symbol(index, "x").node.id == x_symbol.node.id


def test_named_results_bind_as_typed_variables() -> None:
    code = """package demo

func f(items []int, ch chan int) (sum int, err error) {
\t_ = sum
\tsum = 1
\tfor sum = range items {
\t\t_ = sum
\t}
\tselect {
\tcase sum = <-ch:
\t\t_ = sum
\t}
\t_ = err
\treturn
}
"""
    index = _go_index(code)
    named = [symbol for symbol in index.symbols() if symbol.name in {"sum", "err"}]
    assert len(named) == 2
    sum_symbol = _symbol(index, "sum")
    err_symbol = _symbol(index, "err")
    assert sum_symbol.kind == "variable"
    assert err_symbol.kind == "variable"
    assert _annotation_text(index, sum_symbol) == "int"
    assert _annotation_text(index, err_symbol) == "error"
    assert _rows(sum_symbol.writes) == [4, 5, 9]
    assert _rows(sum_symbol.reads) == [3, 6, 10]
    assert _rows(err_symbol.reads) == [12]
    for write in sum_symbol.writes:
        assert _resolved(index, write).node.id == sum_symbol.node.id
    assert _finding_messages("unused.parameter", code) == set()
    unnamed = _go_index(
        """package demo

func g() (int, error) {
\treturn 0, nil
}
"""
    )
    function = _node(unnamed, "function_declaration")
    assert unnamed.scopes[_scope_id(unnamed, function)].symbols == {}


def test_unread_named_results_do_not_report_unused_parameters() -> None:
    code = """package demo

func f() (sum int, err error) {
\treturn 1, nil
}
"""
    index = _go_index(code)
    for name, type_name in (("sum", "int"), ("err", "error")):
        symbol = _symbol(index, name)
        assert symbol.kind == "variable"
        assert _annotation_text(index, symbol) == type_name
    assert _finding_messages("unused.parameter", code) == set()


def test_range_loop_binding_does_not_leak_after_loop() -> None:
    index = _go_index(
        """package demo

type Item struct { Name string }

type Payload struct { Items []Item }

func (p *Payload) Drain() {
\tfor _, p := range p.Items {
\t\t_ = p
\t}
\t_ = p.Items
}
"""
    )
    receiver = next(symbol for symbol in _symbols(index, "p") if symbol.node.start_point.row == 6)
    loop = next(symbol for symbol in _symbols(index, "p") if symbol.node.start_point.row == 7)
    after = _identifier(index, 10, "p")
    assert _resolved(index, after).node.id == receiver.node.id
    assert _resolved(index, after).node.id != loop.node.id
    assert index.locations[after.id] == receiver.scope


def test_receive_case_binding_does_not_leak_after_select() -> None:
    index = _go_index(
        """package demo

func f(ch chan int) {
\tx := 0
\tselect {
\tcase x := <-ch:
\t\t_ = x
\t}
\t_ = x
}
"""
    )
    outer = next(symbol for symbol in _symbols(index, "x") if symbol.node.start_point.row == 3)
    case_binding = next(
        symbol for symbol in _symbols(index, "x") if symbol.node.start_point.row == 5
    )
    assert case_binding.kind == "variable" and case_binding.scope != outer.scope
    assert index.scopes[case_binding.scope].node.id == _node(index, "receive_statement").id
    assert _resolved(index, _identifier(index, 6, "x")).node.id == case_binding.node.id
    after = _identifier(index, 8, "x")
    assert _resolved(index, after).node.id == outer.node.id
    assert _resolved(index, after).node.id != case_binding.node.id
    assert index.locations[after.id] == outer.scope


def test_classic_for_initializer_governs_condition_update_and_body_without_leaking() -> None:
    index = _go_index(
        """package demo

func f(n int) {
\ti := 10
\tfor i := 0; i < n; i++ {
\t\t_ = i
\t}
\t_ = i
}
"""
    )
    outer = next(symbol for symbol in _symbols(index, "i") if symbol.node.start_point.row == 3)
    inner = next(symbol for symbol in _symbols(index, "i") if symbol.node.start_point.row == 4)
    assert outer.kind == "variable" and inner.kind == "variable"
    assert inner.scope != outer.scope
    for occurrence in range(3):
        assert _resolved(index, _identifier(index, 4, "i", occurrence)).node.id == inner.node.id
    body = _identifier(index, 5, "i")
    assert _resolved(index, body).node.id == inner.node.id
    assert _within(index, index.locations[body.id], inner.scope)
    after = _identifier(index, 7, "i")
    assert _resolved(index, after).node.id == outer.node.id
    assert _resolved(index, after).node.id != inner.node.id
    for_scope = _scope_id(index, _node(index, "for_statement"))
    assert index.scopes[inner.scope].parent == for_scope


def test_redeclared_short_variables_form_successive_generations() -> None:
    index = _go_index(
        """package demo

func first() int { return 1 }
func second() (int, int) { return 2, 3 }
func g(v int) {}
func f() {
\tx := first()
\tg(x)
\tx, err := second()
\tg(x)
\t_ = err
}
"""
    )
    x_generations = _symbols(index, "x")
    assert len(x_generations) == 2
    first_x, second_x = x_generations
    assert first_x.scope != second_x.scope
    assert index.scopes[second_x.scope].parent == first_x.scope
    assert _resolved(index, _identifier(index, 6, "x")).node.id == first_x.node.id
    assert _resolved(index, _identifier(index, 7, "x")).node.id == first_x.node.id
    assert _resolved(index, _identifier(index, 8, "x")).node.id == second_x.node.id
    assert _resolved(index, _identifier(index, 9, "x")).node.id == second_x.node.id


def _declared_initializer(symbol: Symbol) -> Node:
    parent = symbol.node.parent
    assert parent is not None
    declaration = parent.parent if parent.type == "expression_list" else parent
    assert declaration is not None
    value = field(declaration, "right") or field(declaration, "value")
    assert value is not None
    return value


@pytest.mark.parametrize("encoding", ["json", "xml"])
@pytest.mark.parametrize("declaration", ["x := Item{}", "var x = Item{}"])
@pytest.mark.parametrize(
    ("signature", "statement"),
    [
        ("items []Item", "for _, x = range items {\n\t\tenc.Encode(x)\n\t}"),
        ("ch chan Item", "select {\n\tcase x = <-ch:\n\t\tenc.Encode(x)\n\t}"),
    ],
)
def test_valueless_assignment_keeps_initializer_and_type_evidence(
    encoding: str, declaration: str, signature: str, statement: str
) -> None:
    code = f"""package demo
import (
\t"encoding/{encoding}"
\t"os"
)
type Item struct {{ Public string }}
func F({signature}) {{
\tenc := {encoding}.NewEncoder(os.Stdout)
\t{declaration}
\t{statement}
}}
"""
    assert _unused_fields(code) == set()
    index = _go_index(code)
    symbol = _symbol(index, "x")
    initializer = _declared_initializer(symbol)
    value = symbol.value
    assert value is not None
    assert value.id == initializer.id
    assert index.text(value) == "Item{}"
    item_scope = _symbol(index, "Item").class_scope
    assert item_scope is not None
    assert symbol.class_scope is item_scope
    assert len(symbol.writes) == 2


@pytest.mark.parametrize("encoding", ["json", "xml"])
@pytest.mark.parametrize(
    ("signature", "statement"),
    [
        ("items []Item", "for _, x = range items {\n\t\tenc.Encode(x)\n\t}"),
        ("ch chan Item", "select {\n\tcase x = <-ch:\n\t\tenc.Encode(x)\n\t}"),
    ],
)
def test_annotated_declaration_keeps_type_after_valueless_write(
    encoding: str, signature: str, statement: str
) -> None:
    code = f"""package demo
import (
\t"encoding/{encoding}"
\t"os"
)
type Item struct {{ Public string }}
func F({signature}) {{
\tenc := {encoding}.NewEncoder(os.Stdout)
\tvar x Item
\t{statement}
}}
"""
    assert _unused_fields(code) == set()


@pytest.mark.parametrize("encoding", ["json", "xml"])
@pytest.mark.parametrize("declaration", ["x := Item{}", "var x = Item{}"])
def test_encode_before_valueless_range_keeps_consumed_fields(
    encoding: str, declaration: str
) -> None:
    code = f"""package demo
import (
\t"encoding/{encoding}"
\t"os"
)
type Item struct {{ Public string }}
func F(items []Item) {{
\tenc := {encoding}.NewEncoder(os.Stdout)
\t{declaration}
\tenc.Encode(x)
\tfor _, x = range items {{
\t\t_ = x
\t}}
}}
"""
    assert _unused_fields(code) == set()


@pytest.mark.parametrize("encoding", ["json", "xml"])
@pytest.mark.parametrize("targets", ["_, /* value */ x", "_ /* value */, x"])
def test_comments_between_range_targets_keep_element_evidence(encoding: str, targets: str) -> None:
    code = f"""package demo
import (
\t"encoding/{encoding}"
\t"os"
)
type Item struct {{ Public string }}
func F(items []Item) {{
\tenc := {encoding}.NewEncoder(os.Stdout)
\tfor {targets} := range items {{
\t\tenc.Encode(x)
\t}}
}}
"""
    assert _unused_fields(code) == set()


@pytest.mark.parametrize("encoding", ["json", "xml"])
def test_commented_receiver_range_prototype_keeps_only_public_unused(encoding: str) -> None:
    code = f"""package main
import (
\t"encoding/{encoding}"
\t"os"
)
type Item struct {{ Name string }}
type Payload struct {{
\tPublic string
\tItems []Item
}}
func (p *Payload) EncodeAll() {{
\tenc := {encoding}.NewEncoder(os.Stdout)
\tfor _, /* value */ p := range p.Items {{
\t\tenc.Encode(p)
\t}}
}}
"""
    assert _unused_fields(code) == {"Public"}


_RV1_TEMPLATES = (
    pytest.param(
        """package main
import (
\t"encoding/{encoding}"
\t"os"
)
type Item struct {{ Public string }}
var x = Item{{}}
func F() {{
\tenc := {encoding}.NewEncoder(os.Stdout)
\tvar x int
\tenc.Encode(x)
}}
""",
        id="package",
    ),
    pytest.param(
        """package main
import (
\t"encoding/{encoding}"
\t"os"
)
type Item struct {{ Public string }}
func F() {{
\tenc := {encoding}.NewEncoder(os.Stdout)
\tx := Item{{}}
\t_ = x
\t{{
\t\tvar x int
\t\tenc.Encode(x)
\t}}
}}
""",
        id="nested-block",
    ),
)


@pytest.mark.parametrize("encoding", ["json", "xml"])
@pytest.mark.parametrize("template", _RV1_TEMPLATES)
def test_annotated_inner_var_clears_merged_value_and_class_scope(
    encoding: str, template: str
) -> None:
    code = template.format(encoding=encoding)
    assert _unused_fields(code) == {"Public"}
    index = _go_index(code)
    symbol = _symbol(index, "x")
    assert symbol.value is None
    assert _annotation_text(index, symbol) == "int"
    assert symbol.class_scope is None
