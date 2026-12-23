"""Per-file hoisted-shadow evidence for JavaScript family guarded projections."""

import pytest
from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.languages.go.projection import GoProjection
from pluvy.languages.go.semantic_syntax import GoSemanticSyntax
from pluvy.languages.java.projection import JavaProjection
from pluvy.languages.java.semantic_syntax import JavaSemanticSyntax
from pluvy.languages.javascript.projection import (
    JavaScriptProjection,
    JavaScriptProjectionEvidence,
)
from pluvy.languages.javascript.semantic_syntax import JavaScriptSemanticSyntax
from pluvy.languages.projection_syntax import GrammarProjection
from pluvy.languages.python.projection import PythonProjection
from pluvy.languages.python.semantic_syntax import PythonSemanticSyntax
from pluvy.languages.rust.projection import RustProjection
from pluvy.languages.rust.semantic_syntax import RustSemanticSyntax
from pluvy.languages.typescript.semantic_syntax import TypeScriptSemanticSyntax
from pluvy.parsing.treesitter import walk
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import SemanticSyntax, Symbol
from pluvy.semantics.projection.contracts import Primitive
from pluvy.semantics.projection.rules import GuardedProjectionRule
from pluvy.source import Language, Source

_LANGUAGES = (Language.JAVASCRIPT, Language.TYPESCRIPT, Language.TSX)
_DEFAULT_POLICY = Policy()
_SUFFIXES = {
    Language.PYTHON: ".py",
    Language.GO: ".go",
    Language.JAVA: ".java",
    Language.JAVASCRIPT: ".js",
    Language.TYPESCRIPT: ".ts",
    Language.TSX: ".tsx",
    Language.RUST: ".rs",
}
_SYNTAX_TYPES: dict[Language, type[SemanticSyntax]] = {
    Language.PYTHON: PythonSemanticSyntax,
    Language.GO: GoSemanticSyntax,
    Language.JAVA: JavaSemanticSyntax,
    Language.JAVASCRIPT: JavaScriptSemanticSyntax,
    Language.TYPESCRIPT: TypeScriptSemanticSyntax,
    Language.TSX: TypeScriptSemanticSyntax,
    Language.RUST: RustSemanticSyntax,
}
_HOISTED_VAR_CASES = (
    pytest.param(
        "function f(){ if (x.a === undefined) {} var undefined = 1; }",
        id="declaration_after_guard",
    ),
    pytest.param(
        "function f(){ { var undefined = 1; } if (x.a === undefined) {} }",
        id="nested_block_before_guard",
    ),
    pytest.param(
        "function f(){ if (true) { var undefined = 1; } if (x.a === undefined) {} }",
        id="if_body_before_guard",
    ),
    pytest.param(
        "function f(){ for(;;){ var undefined = 1; break; } if (x.a === undefined) {} }",
        id="for_body_before_guard",
    ),
    pytest.param(
        "function f(){ var {undefined} = obj; if (x.a === undefined) {} }",
        id="destructured_declaration",
    ),
    pytest.param(
        "function f(){ var undefined; if (x.a === undefined) {} }",
        id="declaration_without_initializer",
    ),
    pytest.param(
        "var undefined = 1;\nfunction f(){ if (x.a === undefined) {} }",
        id="root_declaration_nested_function_guard",
    ),
    pytest.param(
        "var undefined = 1; if (x.a === undefined) {}",
        id="root_declaration_root_guard",
    ),
    pytest.param(
        "const f = () => { var undefined = 1; if (x.a === undefined) {} };",
        id="arrow_function_body",
    ),
    pytest.param(
        "class C { m(){ var undefined = 1; if (x.a === undefined) {} } }",
        id="class_method_body",
    ),
)
_VAR_SCOPE_CASES = (
    pytest.param(
        "function g(){ var undefined = 1; }\nfunction f(){ if (x.a === undefined) {} }",
        id="sibling_function",
    ),
    pytest.param(
        "function f(){ if (x.a === undefined) {} function inner(){ var undefined = 1; } }",
        id="inner_function",
    ),
    pytest.param(
        "const g = () => { var undefined = 1; };\nfunction f(){ if (x.a === undefined) {} }",
        id="sibling_arrow_function",
    ),
)
_BLOCK_LEXICAL_CASES = (
    pytest.param(
        "function f(){ { let undefined = 1; } if (x.a === undefined) {} }",
        id="let_in_nested_block_before_guard",
    ),
    pytest.param(
        "function f(){ if (true) { const undefined = 1; } if (x.a === undefined) {} }",
        id="const_in_if_body_before_guard",
    ),
    pytest.param(
        "function f(){ for(;;){ let undefined = 1; break; } if (x.a === undefined) {} }",
        id="let_in_for_body_before_guard",
    ),
    pytest.param(
        "function f(){ if (x.a === undefined) {} { let undefined = 1; } }",
        id="let_in_block_after_guard",
    ),
)
_SAME_SCOPE_LEXICAL_CASES = (
    pytest.param(
        "function f(){ let undefined = 1; if (x.a === undefined) {} }",
        id="let_before_guard",
    ),
    pytest.param(
        "function f(){ if (x.a === undefined) {} let undefined = 1; }",
        id="let_after_guard",
    ),
    pytest.param(
        "function f(){ const undefined = 1; if (x.a === undefined) {} }",
        id="const_before_guard",
    ),
    pytest.param(
        "function f(){ if (x.a === undefined) {} const undefined = 1; }",
        id="const_after_guard",
    ),
)
_PARAMETER_CASES = (
    pytest.param(
        "function f(undefined){ if (x.a === undefined) {} }",
        id="function_parameter",
    ),
    pytest.param(
        "function f(){ try{}catch(undefined){ if (x.a === undefined) {} } }",
        id="catch_parameter",
    ),
)
_SINGLE_PROJECTION_CASES = (
    pytest.param(PythonProjection(), Language.PYTHON, "value = 1\n", id="python"),
    pytest.param(GoProjection(), Language.GO, "package p\n", id="go"),
    pytest.param(JavaProjection(), Language.JAVA, "class C {}\n", id="java"),
    pytest.param(RustProjection(), Language.RUST, "fn main() {}\n", id="rust"),
)


def _context(code: str, language: Language = Language.JAVASCRIPT) -> TreeContext:
    path = f"sample{_SUFFIXES[language]}"
    return tree_parser(language).parse(Source(path, code.encode(), language), _DEFAULT_POLICY)


def _indexed(
    code: str, language: Language = Language.JAVASCRIPT
) -> tuple[TreeContext, SemanticIndex]:
    context = _context(code, language)
    index = SemanticIndex(context, _SYNTAX_TYPES[language]())
    context.semantic_index = index
    return context, index


def _guard_nodes(context: TreeContext) -> tuple[Node, ...]:
    return tuple(
        node
        for node in walk(context.root)
        if node.type == "undefined"
        and node.parent is not None
        and node.parent.type == "binary_expression"
    )


def _outcome(code: str, language: Language = Language.JAVASCRIPT) -> Primitive | None:
    _, index = _indexed(code, language)
    guards = _guard_nodes(index.context)
    assert len(guards) == 1
    return JavaScriptProjection().for_file(index).primitive(guards[0], index)


def _guarded_functions(count: int) -> str:
    statement = "if (source.value !== undefined) target.value = source.value;"
    return "\n".join(f"function f{index}() {{ {statement} }}" for index in range(count))


def _projected_code(shadowed: bool) -> str:
    statements = "\n".join(
        f"if (source?.{name} !== undefined) target.{name} = source.{name};" for name in "abc"
    )
    prefix = "{ var undefined = 1; }\n" if shadowed else ""
    return f"function project(source, target) {{\n{prefix}{statements}\nreturn target;\n}}"


def _guarded_findings(source: Source, policy: Policy = _DEFAULT_POLICY) -> tuple[Finding, ...]:
    return tuple(
        finding
        for finding in check(source, policy)
        if finding.rule == "structure.guarded_projection"
    )


@pytest.mark.parametrize("guards", [3, 12, 30])
def test_symbols_and_for_file_are_read_once_per_file(
    monkeypatch: pytest.MonkeyPatch, guards: int
) -> None:
    context, _ = _indexed(_guarded_functions(guards))
    assert len(_guard_nodes(context)) == guards
    counts = {"symbols": 0, "for_file": 0}
    original_symbols = SemanticIndex.symbols
    original_for_file = JavaScriptProjection.for_file

    def counted_symbols(self: SemanticIndex) -> tuple[Symbol, ...]:
        counts["symbols"] += 1
        return original_symbols(self)

    def counted_for_file(
        self: JavaScriptProjection, source_index: SemanticIndex
    ) -> JavaScriptProjectionEvidence:
        counts["for_file"] += 1
        return original_for_file(self, source_index)

    monkeypatch.setattr(SemanticIndex, "symbols", counted_symbols)
    monkeypatch.setattr(JavaScriptProjection, "for_file", counted_for_file)
    assert GuardedProjectionRule(JavaScriptProjection()).check(context) == ()
    assert counts == {"symbols": 1, "for_file": 1}


def test_shared_projection_returns_distinct_per_file_evidence() -> None:
    projection = JavaScriptProjection()
    context_a, index_a = _indexed(_projected_code(True))
    context_b, index_b = _indexed(_projected_code(False))
    evidence_a = projection.for_file(index_a)
    evidence_b = projection.for_file(index_b)
    assert isinstance(evidence_a, JavaScriptProjectionEvidence)
    assert evidence_a is not evidence_b
    outcomes_a = tuple(evidence_a.primitive(node, index_a) for node in _guard_nodes(context_a))
    outcomes_b = tuple(evidence_b.primitive(node, index_b) for node in _guard_nodes(context_b))
    assert outcomes_a == (None, None, None)
    assert outcomes_b == (Primitive("absent", "undefined"),) * 3


def test_sequential_checks_keep_evidence_independent() -> None:
    shadow_code = _projected_code(True)
    clean_code = _projected_code(False)
    rule = GuardedProjectionRule(JavaScriptProjection())
    context_a, _ = _indexed(shadow_code)
    context_b, _ = _indexed(clean_code)
    context_alone, _ = _indexed(clean_code)
    assert rule.check(context_a) == ()
    after_a = rule.check(context_b)
    alone = rule.check(context_alone)
    assert len(after_a) == 1
    assert after_a == alone
    reverse_context_b, _ = _indexed(clean_code)
    reverse_context_a, _ = _indexed(shadow_code)
    assert rule.check(reverse_context_b) == alone
    assert rule.check(reverse_context_a) == ()


def test_engine_checks_remain_independent_across_files() -> None:
    shadow = Source(
        f"shadow{_SUFFIXES[Language.JAVASCRIPT]}",
        _projected_code(True).encode(),
        Language.JAVASCRIPT,
    )
    clean = Source(
        f"clean{_SUFFIXES[Language.JAVASCRIPT]}",
        _projected_code(False).encode(),
        Language.JAVASCRIPT,
    )
    clean_findings = _guarded_findings(clean)
    assert _guarded_findings(shadow) == ()
    assert len(clean_findings) == 1
    assert _guarded_findings(clean) == clean_findings
    assert _guarded_findings(shadow) == ()


@pytest.mark.parametrize(("projection", "language", "code"), _SINGLE_PROJECTION_CASES)
def test_grammar_projection_for_file_returns_itself(
    projection: GrammarProjection, language: Language, code: str
) -> None:
    index = SemanticIndex(_context(code, language), _SYNTAX_TYPES[language]())
    assert projection.for_file(index) is projection
    assert isinstance(projection, GrammarProjection)


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize("code", _HOISTED_VAR_CASES)
def test_var_hoisting_shadows_undefined(language: Language, code: str) -> None:
    assert _outcome(code, language) is None


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize("code", _VAR_SCOPE_CASES)
def test_var_does_not_shadow_across_function_boundaries(language: Language, code: str) -> None:
    assert _outcome(code, language) == Primitive("absent", "undefined")


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize("code", _BLOCK_LEXICAL_CASES)
def test_block_scoped_lexical_declarations_do_not_hoist(language: Language, code: str) -> None:
    assert _outcome(code, language) == Primitive("absent", "undefined")


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize("code", _SAME_SCOPE_LEXICAL_CASES)
def test_same_scope_lexical_declarations_shadow_undefined(language: Language, code: str) -> None:
    assert _outcome(code, language) is None


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize("code", _PARAMETER_CASES)
def test_parameter_and_catch_bindings_shadow_undefined(language: Language, code: str) -> None:
    assert _outcome(code, language) is None


@pytest.mark.parametrize("language", _LANGUAGES)
def test_undeclared_undefined_is_absent(language: Language) -> None:
    assert _outcome("function f(){ if (x.a === undefined) {} }", language) == Primitive(
        "absent", "undefined"
    )


@pytest.mark.parametrize("language", _LANGUAGES)
def test_sibling_block_var_suppresses_end_to_end_projection(language: Language) -> None:
    shadowed = Source(f"shadow{_SUFFIXES[language]}", _projected_code(True).encode(), language)
    clean = Source(f"clean{_SUFFIXES[language]}", _projected_code(False).encode(), language)
    assert _guarded_findings(shadowed) == ()
    findings = _guarded_findings(clean)
    assert len(findings) == 1
    assert "3 guarded field projections from source into target" in findings[0].message
