"""Verify built-in JUnit 5 test annotations across imports and enclosing scopes."""

import pytest

from pluvy.analysis.session import AnalysisSession
from pluvy.engine import check
from pluvy.external_semantics.selection import ExternalSemantics
from pluvy.plugins.builtins import builtin_languages, builtin_registry
from pluvy.plugins.test_bindings import builtin_test_bindings
from pluvy.policy.models import Policy
from pluvy.semantics.testing.gate import TestDeletionGate as _TestDeletionGate
from pluvy.source import Language, Source

_ANNOTATIONS = (
    "org.junit.jupiter.params.ParameterizedTest",
    "org.junit.jupiter.api.RepeatedTest",
    "org.junit.jupiter.api.TestFactory",
    "org.junit.jupiter.api.TestTemplate",
)
_BINDINGS = builtin_test_bindings(builtin_languages())


def _declarations(code: str) -> tuple[str, ...]:
    binding = _BINDINGS[Language.JAVA]
    source = Source("SampleTest.java", code.encode(), Language.JAVA)
    context = AnalysisSession(Policy()).context(source, binding.parser)
    evidence = binding.evidence()
    declarations = evidence.declarations(context, evidence.core.declarations(context.root))
    return tuple(declaration.name for declaration in declarations)


def _test_findings(code: str) -> tuple[tuple[str, int, str], ...]:
    findings = check(Source("SampleTest.java", code.encode(), Language.JAVA), Policy())
    return tuple(
        (finding.rule, finding.line, finding.severity)
        for finding in findings
        if finding.rule.startswith("test.")
    )


def _line_of(code: str, needle: str) -> int:
    return next(index + 1 for index, line in enumerate(code.splitlines()) if needle in line)


def _annotation_source(annotation_fqn: str, import_style: str) -> tuple[str, str]:
    package, _, simple = annotation_fqn.rpartition(".")
    if import_style == "single":
        return f"import {annotation_fqn};\n", f"@{simple}"
    if import_style == "wildcard":
        return f"import {package}.*;\n", f"@{simple}"
    return "", f"@{annotation_fqn}"


def test_builtin_junit5_test_annotations_use_resolved_evidence_without_liveness() -> None:
    view = ExternalSemantics.from_policy(Policy()).for_language(Language.JAVA)
    assert set(view.test_annotations) == set(_ANNOTATIONS)
    assert all(view.test_annotations[name].key is None for name in _ANNOTATIONS)


@pytest.mark.parametrize("import_style", ("single", "wildcard", "qualified"))
@pytest.mark.parametrize("annotation_fqn", _ANNOTATIONS)
def test_builtin_junit5_annotations_recognize_empty_and_mirrored_tests(
    annotation_fqn: str, import_style: str
) -> None:
    prelude, annotation = _annotation_source(annotation_fqn, import_style)
    code = (
        f"{prelude}"
        "class SampleTest {\n"
        f"  {annotation}\n"
        "  void empty() {}\n"
        f"  {annotation}\n"
        "  void mirrored() {\n"
        "    assert value == value;\n"
        "  }\n"
        "}\n"
    )
    assert _declarations(code) == ("empty", "mirrored")
    assert _test_findings(code) == (
        ("test.vacuous", _line_of(code, annotation), "error"),
        ("test.tautology", _line_of(code, "assert value == value;"), "error"),
    )


@pytest.mark.parametrize("annotation_fqn", _ANNOTATIONS)
def test_top_level_same_name_annotation_shadows_wildcard_import(
    annotation_fqn: str,
) -> None:
    package, _, simple = annotation_fqn.rpartition(".")
    code = (
        f"import {package}.*;\n"
        f"@interface {simple} {{}}\n"
        "class SampleTest {\n"
        f"  @{simple}\n"
        "  void checks() {\n"
        "    assert value == value;\n"
        "  }\n"
        "}\n"
    )
    assert _declarations(code) == ()
    assert _test_findings(code) == ()


@pytest.mark.parametrize("annotation_fqn", _ANNOTATIONS)
def test_enclosing_member_type_shadows_explicit_import(annotation_fqn: str) -> None:
    _, _, simple = annotation_fqn.rpartition(".")
    code = (
        f"import {annotation_fqn};\n"
        "class Outer {\n"
        f"  @interface {simple} {{}}\n"
        "  static class Inner {\n"
        f"    @{simple}\n"
        "    void checks() {\n"
        "      assert value == value;\n"
        "    }\n"
        "  }\n"
        "}\n"
    )
    assert _declarations(code) == ()
    assert _test_findings(code) == ()


def test_junit5_annotations_contribute_to_deleted_baseline_counts() -> None:
    code = (
        "class SampleTest {\n"
        f"  @{_ANNOTATIONS[0]}\n"
        "  void parameterized() {\n"
        "    assert value == value;\n"
        "  }\n"
        f"  @{_ANNOTATIONS[1]}\n"
        "  void repeated() {\n"
        "    assert value == value;\n"
        "  }\n"
        f"  @{_ANNOTATIONS[2]}\n"
        "  void factory() {\n"
        "    assert value == value;\n"
        "  }\n"
        f"  @{_ANNOTATIONS[3]}\n"
        "  void template() {\n"
        "    assert value == value;\n"
        "  }\n"
        "}\n"
    )
    gate = _TestDeletionGate(builtin_registry())
    findings = gate.evaluate(
        (Source("SampleTest.java", code.encode(), Language.JAVA),), (), (), (), Policy()
    )
    assert [
        (finding.path, finding.rule, finding.severity, finding.scope) for finding in findings
    ] == [("SampleTest.java", "test.deletion", "error", "file")]
    assert "4 test declaration(s) and 4 assertion(s)" in findings[0].message
