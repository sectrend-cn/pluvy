"""Contract tests for core test syntax through the production evidence composition."""

import pytest

from pluvy.analysis.context import TreeContext
from pluvy.analysis.contracts import ContextParser
from pluvy.analysis.session import AnalysisSession
from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.languages.go.plugin import GoLanguage
from pluvy.languages.go.test_syntax import GoTestSyntax
from pluvy.languages.java.external_test_syntax import JavaExternalTestSyntax
from pluvy.languages.java.plugin import JavaLanguage
from pluvy.languages.java.test_syntax import JavaTestSyntax
from pluvy.languages.javascript.external_test_syntax import JavaScriptExternalTestSyntax
from pluvy.languages.javascript.plugin import JavaScriptLanguage
from pluvy.languages.javascript.test_syntax import JavaScriptTestSyntax
from pluvy.languages.python.external_test_syntax import PythonExternalTestSyntax
from pluvy.languages.python.plugin import PythonLanguage
from pluvy.languages.python.test_syntax import PythonTestSyntax
from pluvy.policy.models import Policy
from pluvy.semantics.testing.contracts import (
    ExternalTestSyntax,
)
from pluvy.semantics.testing.contracts import (
    TestDeclaration as _TestDeclaration,
)
from pluvy.semantics.testing.contracts import (
    TestSyntax as _TestSyntax,
)
from pluvy.semantics.testing.evidence import TestEvidence as _TestEvidence
from pluvy.source import Language, Source

_SYNTAXES: dict[Language, tuple[ContextParser, _TestSyntax, ExternalTestSyntax | None]] = {
    Language.PYTHON: (
        PythonLanguage().parser,
        PythonTestSyntax(),
        PythonExternalTestSyntax(),
    ),
    Language.GO: (GoLanguage().parser, GoTestSyntax(), None),
    Language.JAVASCRIPT: (
        JavaScriptLanguage().parser,
        JavaScriptTestSyntax(),
        JavaScriptExternalTestSyntax(),
    ),
    Language.JAVA: (JavaLanguage().parser, JavaTestSyntax(), JavaExternalTestSyntax()),
}


def _evidence(language: Language, path: str, code: str) -> tuple[TreeContext, _TestEvidence]:
    parser, core, external = _SYNTAXES[language]
    context = AnalysisSession(Policy()).context(Source(path, code.encode(), language), parser)
    return context, _TestEvidence(core, external)


def _declarations(context: TreeContext, evidence: _TestEvidence) -> tuple[_TestDeclaration, ...]:
    return evidence.declarations(context, evidence.core.declarations(context.root))


def _assertion_kinds(context: TreeContext, evidence: _TestEvidence) -> tuple[str, ...]:
    return tuple(
        assertion.kind
        for declaration in _declarations(context, evidence)
        for assertion in evidence.assertions(context, declaration)
    )


def _control_types(context: TreeContext, evidence: _TestEvidence) -> tuple[str, ...]:
    return tuple(
        node.type
        for declaration in _declarations(context, evidence)
        for node in evidence.control_statements(declaration)
    )


def _findings(code: str, language: Language, path: str) -> tuple[Finding, ...]:
    source = Source(path, code.encode(), language)
    return tuple(finding for finding in check(source, Policy()) if finding.rule.startswith("test."))


def test_python_import_statements_are_failure_capable_but_not_assertions() -> None:
    code = (
        "def test_imports():\n"
        "    import json\n"
        "    from json import loads\n"
        "    from __future__ import annotations\n"
    )
    context, evidence = _evidence(Language.PYTHON, "tests/test_sample.py", code)
    (declaration,) = _declarations(context, evidence)
    assert evidence.assertions(context, declaration) == ()
    assert _control_types(context, evidence) == (
        "import_statement",
        "import_from_statement",
        "future_import_statement",
    )


@pytest.mark.parametrize(
    ("parameters", "calls"),
    [
        ("t *testing.T", ('t.Errorf("bad")',)),
        ("tt *testing.T", ('tt.Error("bad")',)),
        ("t1, t2 *testing.T", ('t1.Error("bad")', 't2.Error("bad")')),
        ("b *testing.B", ('b.Fatal("bad")',)),
        ("f *testing.F", ('f.Fatal("bad")',)),
        ("tb testing.TB", ('tb.Error("bad")',)),
    ],
)
def test_go_testing_parameter_receivers_are_assertions(
    parameters: str, calls: tuple[str, ...]
) -> None:
    body = "".join(f"    {call}\n" for call in calls)
    code = f'package sample\n\nimport "testing"\n\nfunc TestX({parameters}) {{\n{body}}}\n'
    context, evidence = _evidence(Language.GO, "sample_test.go", code)
    assert _assertion_kinds(context, evidence) == ("fatal",) * len(calls)
    assert _findings(code, Language.GO, "sample_test.go") == ()


@pytest.mark.parametrize(
    ("parameters", "statement"),
    [
        (
            "t *testing.T",
            't.Run("sub", func(t *testing.T) {\n        t.Error("bad")\n    })',
        ),
        (
            "t *testing.T",
            't.Run("sub", func(st *testing.T) {\n        st.Error("bad")\n    })',
        ),
        (
            "b *testing.B",
            'b.Run("sub", func(st *testing.B) {\n        st.Fatal("bad")\n    })',
        ),
        (
            "f *testing.F",
            'f.Fuzz(func(st *testing.T, data []byte) {\n        st.Error("bad")\n    })',
        ),
    ],
)
def test_go_function_literal_testing_parameters_count_as_assertions(
    parameters: str, statement: str
) -> None:
    code = (
        f'package sample\n\nimport "testing"\n\nfunc TestX({parameters}) {{\n    {statement}\n}}\n'
    )
    context, evidence = _evidence(Language.GO, "sample_test.go", code)
    assert _assertion_kinds(context, evidence) == ("fatal",)
    assert _findings(code, Language.GO, "sample_test.go") == ()


def test_go_non_testing_error_call_is_ignored_beside_an_assertion() -> None:
    code = (
        "package sample\n\n"
        'import "testing"\n\n'
        "func TestX(t *testing.T) {\n"
        "    var err error\n"
        "    _ = err.Error()\n"
        '    t.Errorf("bad")\n'
        "}\n"
    )
    context, evidence = _evidence(Language.GO, "sample_test.go", code)
    assert _assertion_kinds(context, evidence) == ("fatal",)
    assert _findings(code, Language.GO, "sample_test.go") == ()


@pytest.mark.parametrize(
    "statement",
    [
        "assert.Equal(t, a, b)",
        "requireNoError(t, err)",
        'getT().Fatal("bad")',
        's.field.Fatal("bad")',
    ],
)
def test_go_unrecognized_calls_still_suppress_empty_body_signal(statement: str) -> None:
    code = (
        f'package sample\n\nimport "testing"\n\nfunc TestX(t *testing.T) {{\n    {statement}\n}}\n'
    )
    context, evidence = _evidence(Language.GO, "sample_test.go", code)
    assert _assertion_kinds(context, evidence) == ()
    assert _findings(code, Language.GO, "sample_test.go") == ()


def test_python_fixture_decorators_are_excluded_from_declarations() -> None:
    code = (
        "import pytest\n\n"
        "@pytest.fixture\n"
        "def test_config():\n"
        "    return {}\n\n"
        '@pytest.fixture(scope="module")\n'
        "def test_scope():\n"
        "    return 1\n\n"
        "@fixture\n"
        "def test_imported():\n"
        "    return 2\n\n"
        "@pytest.mark.parametrize('value', [1])\n"
        "def test_parametrized(value):\n"
        "    assert value == 1\n\n"
        "@pytest.mark.asyncio\n"
        "async def test_asyncio():\n"
        "    assert 1 == 1\n\n"
        "@decorator\n"
        "def test_plain():\n"
        "    assert 1 == 1\n"
    )
    context, evidence = _evidence(Language.PYTHON, "tests/test_sample.py", code)
    names = tuple(declaration.name for declaration in _declarations(context, evidence))
    assert names == ("test_parametrized", "test_asyncio", "test_plain")


@pytest.mark.parametrize(
    "statement",
    ["assertNote(true, y);", "_assert_notice(true, y);", "assertAllFalse(true, y);"],
)
def test_javascript_negated_names_still_count_as_assertions(statement: str) -> None:
    code = 'it("x", () => {\n  ' + statement + "\n});\n"
    assert _findings(code, Language.JAVASCRIPT, "sample.test.js") == ()
    context, evidence = _evidence(Language.JAVASCRIPT, "sample.test.js", code)
    (declaration,) = _declarations(context, evidence)
    (assertion,) = evidence.assertions(context, declaration)
    assert assertion.kind == "assertion"
    assert assertion.mirrored is False
    assert assertion.always_true is False


def test_python_assertion_kinds_are_anchored() -> None:
    code = (
        "def test_sample():\n"
        "    assert value == 1\n"
        "    with pytest.raises(ValueError):\n"
        "        run()\n"
    )
    context, evidence = _evidence(Language.PYTHON, "tests/test_sample.py", code)
    assert _assertion_kinds(context, evidence) == ("assertion", "raises")


def test_javascript_assertion_kinds_are_anchored() -> None:
    code = (
        'it("x", () => {\n'
        "  expect(value).toBe(1);\n"
        "  expect(value).toContain(1);\n"
        "  assert(value);\n"
        "});\n"
    )
    context, evidence = _evidence(Language.JAVASCRIPT, "sample.test.js", code)
    assert _assertion_kinds(context, evidence) == ("matcher", "matcher", "assertion")


def test_go_assertion_kinds_are_anchored() -> None:
    code = (
        "package sample\n\n"
        'import "testing"\n\n'
        "func TestChecked(t *testing.T) {\n"
        '    t.Errorf("bad")\n'
        "}\n"
    )
    context, evidence = _evidence(Language.GO, "sample_test.go", code)
    assert _assertion_kinds(context, evidence) == ("fatal",)


def test_java_assertion_kinds_are_anchored() -> None:
    code = (
        "class SampleTest {\n"
        "  @Test\n"
        "  void checked() {\n"
        "    assert value == 1;\n"
        "    Assertions.assertTrue(value);\n"
        "  }\n"
        "}\n"
    )
    context, evidence = _evidence(Language.JAVA, "SampleTest.java", code)
    assert _assertion_kinds(context, evidence) == ("assertion", "assertion")


def test_python_control_statement_kinds_are_anchored() -> None:
    code = (
        "def test_flow(values, handle):\n"
        "    with handle:\n"
        "        pass\n"
        "    for value in values:\n"
        "        pass\n"
        "    while values:\n"
        "        break\n"
        "    if values:\n"
        "        pass\n"
        "    try:\n"
        "        pass\n"
        "    except ValueError:\n"
        "        pass\n"
        "    match values:\n"
        "        case 1:\n"
        "            pass\n"
        "    raise AssertionError\n"
    )
    context, evidence = _evidence(Language.PYTHON, "tests/test_sample.py", code)
    assert _control_types(context, evidence) == (
        "with_statement",
        "for_statement",
        "while_statement",
        "if_statement",
        "try_statement",
        "match_statement",
        "raise_statement",
    )


def test_javascript_control_statement_kinds_are_anchored() -> None:
    code = (
        'it("flow", () => {\n'
        "  if (x) { y(); }\n"
        "  for (let i = 0; i < 1; i++) { y(); }\n"
        "  for (const key in object) { y(); }\n"
        "  for (const value of values) { y(); }\n"
        "  while (x) { y(); }\n"
        "  do { y(); } while (x);\n"
        "  try { y(); } catch (error) { y(); }\n"
        "  switch (x) { case 1: y(); }\n"
        "  with (object) { y(); }\n"
        "  throw error;\n"
        "});\n"
    )
    context, evidence = _evidence(Language.JAVASCRIPT, "sample.test.js", code)
    assert _control_types(context, evidence) == (
        "if_statement",
        "for_statement",
        "for_in_statement",
        "for_in_statement",
        "while_statement",
        "do_statement",
        "try_statement",
        "switch_statement",
        "with_statement",
        "throw_statement",
    )


def test_go_control_statement_kinds_are_anchored() -> None:
    code = (
        "package sample\n\n"
        'import "testing"\n\n'
        "func TestFlow(t *testing.T) {\n"
        '    if x { t.Error("x") }\n'
        '    for i := 0; i < 1; i++ { t.Error("x") }\n'
        '    switch x { case 1: t.Error("x") }\n'
        "    switch value := x.(type) { case int: _ = value }\n"
        "    select { case <-ch: }\n"
        "}\n"
    )
    context, evidence = _evidence(Language.GO, "sample_test.go", code)
    assert _control_types(context, evidence) == (
        "if_statement",
        "for_statement",
        "expression_switch_statement",
        "type_switch_statement",
        "select_statement",
    )


def test_java_control_statement_kinds_are_anchored() -> None:
    code = (
        "class SampleTest {\n"
        "  @Test\n"
        "  void flow() {\n"
        "    if (x) { y(); }\n"
        "    for (int i = 0; i < 1; i++) { y(); }\n"
        "    for (String value : values) { y(); }\n"
        "    while (x) { y(); }\n"
        "    do { y(); } while (x);\n"
        "    try { y(); } catch (Exception error) { y(); }\n"
        "    try (var reader = open()) { y(); }\n"
        "    switch (x) { case 1: y(); }\n"
        "    synchronized (lock) { y(); }\n"
        "    throw stale;\n"
        "  }\n"
        "}\n"
    )
    context, evidence = _evidence(Language.JAVA, "SampleTest.java", code)
    assert _control_types(context, evidence) == (
        "if_statement",
        "for_statement",
        "enhanced_for_statement",
        "while_statement",
        "do_statement",
        "try_statement",
        "try_with_resources_statement",
        "switch_expression",
        "synchronized_statement",
        "throw_statement",
    )
