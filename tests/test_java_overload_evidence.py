"""Verify literal argument binding proofs for same-name Java methods declared by enclosing types."""

import pytest
from tree_sitter import Node

from pluvy.analysis.session import AnalysisSession
from pluvy.languages.java.overload_evidence import JavaOverloadEvidence
from pluvy.languages.java.plugin import JavaLanguage
from pluvy.parsing.treesitter import field, walk
from pluvy.policy.models import Policy
from pluvy.source import Language, Source

_BIND = True
_REJECT = False


def _argument_nodes(invocation: Node) -> tuple[Node, ...]:
    """Return the call's argument expressions; a call without arguments is a test defect."""
    argument_list = field(invocation, "arguments")
    assert argument_list is not None
    return tuple(argument_list.named_children)


def _may_bind(parameters: str, arguments: str, **options: str) -> bool | None:
    """Report whether the declaration may bind the call's arguments; None when nothing matches."""
    code = (
        "class Sample {\n"
        f"  {options.get('modifiers', 'static')} void target({parameters}) {{}}\n"
        f"  void call() {{ target({arguments}); }}\n"
        "}\n"
    )
    session = AnalysisSession(Policy())
    source = Source("Sample.java", code.encode(), Language.JAVA)
    context = session.context(source, JavaLanguage().parser)
    invocation = next(node for node in walk(context.root) if node.type == "method_invocation")
    nodes = _argument_nodes(invocation)
    bodies = tuple(node for node in walk(context.root) if node.type == "class_body")
    declared = JavaOverloadEvidence.declared("target", bodies, len(nodes))
    if not declared:
        return None
    (evidence,) = declared
    return evidence.may_bind(nodes)


def _container_kind(body: str) -> tuple[JavaOverloadEvidence, ...]:
    """Collect evidence from interface, enum and record bodies declaring the same method."""
    code = (
        "interface Contract {\n"
        "  static void target(String a, Object b, Object c) {}\n"
        "}\n"
        "enum Kind {\n"
        "  A;\n"
        "  static void target(String a, Object b, Object c) {}\n"
        "}\n"
        "record Pair(int x) {\n"
        "  static void target(String a, Object b, Object c) {}\n"
        "}\n"
        f"{body}\n"
    )
    session = AnalysisSession(Policy())
    source = Source("Sample.java", code.encode(), Language.JAVA)
    context = session.context(source, JavaLanguage().parser)
    containers = tuple(
        node
        for node in walk(context.root)
        if node.type in {"interface_body", "enum_body_declarations", "class_body"}
    )
    return JavaOverloadEvidence.declared("target", containers, 3)


@pytest.mark.parametrize(
    ("parameters", "argument", "expected"),
    [
        # Reference families: literals each parameter receives by invocation conversion.
        ("String a", '"s"', _BIND),
        ("String a", "null", _BIND),
        ("String a", "'c'", _REJECT),
        ("String a", "1", _REJECT),
        ("String a", "1L", _REJECT),
        ("String a", "1.0", _REJECT),
        ("String a", "1.0f", _REJECT),
        ("String a", "true", _REJECT),
        ("java.lang.String a", '"s"', _BIND),
        ("java.lang.String a", "1", _REJECT),
        ("CharSequence a", '"s"', _BIND),
        ("CharSequence a", "1", _REJECT),
        ("Boolean a", "true", _BIND),
        ("Boolean a", "null", _BIND),
        ("Boolean a", '"s"', _REJECT),
        ("Boolean a", "1", _REJECT),
        ("Character a", "'c'", _BIND),
        ("Character a", "1", _REJECT),
        ("Character a", '"s"', _REJECT),
        ("Integer a", "1", _BIND),
        ("Integer a", "1L", _REJECT),
        ("Integer a", "'c'", _REJECT),
        ("Integer a", "1.0", _REJECT),
        ("Long a", "1L", _BIND),
        ("Long a", "1", _REJECT),
        ("Long a", "0x10L", _BIND),
        ("Float a", "1.0f", _BIND),
        ("Float a", "1.5e3f", _BIND),
        ("Float a", "1.0", _REJECT),
        ("Float a", "1", _REJECT),
        ("Double a", "1.0", _BIND),
        ("Double a", "0x1.8p1", _BIND),
        ("Double a", "1.0f", _REJECT),
        ("Double a", "1", _REJECT),
        ("Short a", "1", _REJECT),
        ("Short a", "null", _BIND),
        ("Byte a", "1", _REJECT),
        ("Number a", "1", _BIND),
        ("Number a", "1.0f", _BIND),
        ("Number a", "'c'", _REJECT),
        ("Number a", "true", _REJECT),
        ("Number a", '"s"', _REJECT),
        # Unknown reference types receive every literal.
        ("Object a", "true", _BIND),
        ("Object a", '"s"', _BIND),
        ("Object a", "null", _BIND),
        ("List<String> a", "1", _BIND),
        ("java.util.Map<String, Integer> a", "true", _BIND),
        ("T a", "1", _BIND),
        ("T a", '"s"', _BIND),
        # Primitives receive only literals that widen to them.
        ("int a", "1", _BIND),
        ("int a", "'c'", _BIND),
        ("int a", "1L", _REJECT),
        ("int a", "1.0", _REJECT),
        ("int a", "1.0f", _REJECT),
        ("int a", "true", _REJECT),
        ("int a", "null", _REJECT),
        ("long a", "1", _BIND),
        ("long a", "1L", _BIND),
        ("long a", "1.0", _REJECT),
        ("short a", "1", _REJECT),
        ("short a", "'c'", _REJECT),
        ("byte a", "1", _REJECT),
        ("char a", "'c'", _BIND),
        ("char a", "1", _REJECT),
        ("float a", "1", _BIND),
        ("float a", "1.0f", _BIND),
        ("float a", "1.0", _REJECT),
        ("double a", "1.0", _BIND),
        ("double a", "1.0f", _BIND),
        ("double a", "1", _BIND),
        ("boolean a", "true", _BIND),
        ("boolean a", "false", _BIND),
        ("boolean a", "1", _REJECT),
        ("boolean a", '"s"', _REJECT),
        ("boolean a", "null", _REJECT),
        # Arrays receive only null.
        ("int[] a", "null", _BIND),
        ("int[] a", "1", _REJECT),
        ("int[] a", '"s"', _REJECT),
        ("String[] a", '"s"', _REJECT),
        ("String[] a", "null", _BIND),
        ("List<? extends T>[] a", "true", _REJECT),
        # Non-literal arguments never exclude a declaration.
        ("String a", "value", _BIND),
        ("String a", "read()", _BIND),
        ("String a", "(String) value", _BIND),
        ("String a", "new Object()", _BIND),
        ("String a", "this.value", _BIND),
        ("String a", 'flag ? "a" : "b"', _BIND),
        ("String a", "1 + 1", _BIND),
        ("int a", "value", _BIND),
        ("int a", "null_value()", _BIND),
        # Parenthesized literals keep their kind.
        ("String a", "(1)", _REJECT),
        ("String a", '(("s"))', _BIND),
    ],
)
def test_literal_argument_binding_follows_invocation_conversion(
    parameters: str, argument: str, expected: bool
) -> None:
    assert _may_bind(parameters, argument) is expected


@pytest.mark.parametrize(
    ("parameters", "argument", "expected"),
    [
        ("String m, Object o, int... rest", '"s"', _REJECT),
        ("String m, Object o, int... rest", "1", _BIND),
        ("String m, Object o, int... rest", "'c'", _BIND),
        ("String m, Object o, int... rest", "null", _BIND),
        ("String m, Object o, int... rest", "true", _REJECT),
        ("String m, Object o, final int... rest", '"s"', _REJECT),
        ("String m, Object o, String... rest", '"s"', _BIND),
        ("String m, Object o, String... rest", "1", _REJECT),
        ("String m, Object o, String... rest", "null", _BIND),
        ("String m, Object o, Object... rest", "true", _BIND),
        ("String m, Object o, Object... rest", "null", _BIND),
        ("String m, Object o, int[]... rest", "null", _BIND),
        ("String m, Object o, int[]... rest", "1", _REJECT),
        ("String m, Object o, int[]... rest", '"s"', _REJECT),
        ("String m, Object o, double... rest", "1.0f", _BIND),
        ("String m, Object o, double... rest", "true", _REJECT),
    ],
)
def test_spread_parameter_binds_like_its_element_plus_null(
    parameters: str, argument: str, expected: bool
) -> None:
    assert _may_bind(parameters, f'"m", 1, {argument}') is expected


def test_every_position_is_checked() -> None:
    parameters = "String m, Object o, int... rest"
    assert _may_bind(parameters, '"m", 1, 1') is _BIND
    assert _may_bind(parameters, '"m", "x", 1') is _BIND
    assert _may_bind(parameters, '1, "o", 1') is _REJECT


def test_instance_declarations_and_other_arity_or_name_filters() -> None:
    assert _may_bind("String a, Object b, Object c", '"s", 1, 2', modifiers="public") is _BIND
    assert _may_bind("String a, Object b, Object c", "1, 1, 2", modifiers="public") is _REJECT
    assert _may_bind("String a, Object b", '"s", 1, 2') is None
    assert _may_bind("String a, Object b, Object c, Object d", '"s", 1, 2') is None


def test_declares_matches_any_arity_while_declared_filters_arity() -> None:
    session = AnalysisSession(Policy())
    code = "class Sample {\n  void target(int a) {}\n  void target(String a, int b) {}\n}\n"
    source = Source("Sample.java", code.encode(), Language.JAVA)
    context = session.context(source, JavaLanguage().parser)
    (body,) = tuple(node for node in walk(context.root) if node.type == "class_body")
    assert JavaOverloadEvidence.declares("target", body)
    assert not JavaOverloadEvidence.declares("other", body)
    declared = JavaOverloadEvidence.declared("target", (body,), 2)
    assert tuple(len(evidence.parameters) for evidence in declared) == (2,)
    assert JavaOverloadEvidence.declared("target", (body,), 3) == ()


def test_interface_enum_and_record_bodies_own_declarations() -> None:
    body = "class Sample { static void target(String a, Object b, Object c) {} }"
    declared = _container_kind(body)
    assert len(declared) == 4
    assert all(len(evidence.parameters) == 3 for evidence in declared)
