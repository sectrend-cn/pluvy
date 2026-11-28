"""Deeply nested syntax reaches every language entry without exhausting the stack.

Each form pairs the reported path, the language and the source template that places a
900-term summation in a return slot, together with the complete finding list the
analysis reports for it as rule, line and column.
"""

import pytest

from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Policy
from pluvy.source import Language, Source

Diagnostic = tuple[str, int, int]
_Form = tuple[str, Language, str, tuple[Diagnostic, ...]]

_TERMS = 900

_FORMS: dict[str, _Form] = {
    "go": (
        "Sample.go",
        Language.GO,
        "package a\n\nfunc f() int {{\n\treturn {}\n}}\n",
        (("unused.function", 3, 6),),
    ),
    "java": ("Sample.java", Language.JAVA, "class A {{ int f() {{ return {}; }} }}\n", ()),
    "javascript": (
        "Sample.js",
        Language.JAVASCRIPT,
        "function f() {{ return {}; }}\n",
        (("unused.function", 1, 10),),
    ),
    "python": (
        "Sample.py",
        Language.PYTHON,
        "def f():\n    return {}\n",
        (("type.signature", 1, 1),),
    ),
    "rust": ("Sample.rs", Language.RUST, "pub fn f() -> i32 {{ return {}; }}\n", ()),
    "tsx": (
        "Sample.tsx",
        Language.TSX,
        "function f(): number {{ return {}; }}\n",
        (("unused.function", 1, 10),),
    ),
    "typescript": (
        "Sample.ts",
        Language.TYPESCRIPT,
        "function f(): number {{ return {}; }}\n",
        (("unused.function", 1, 10),),
    ),
}


def _summation(terms: int) -> str:
    return " + ".join(("1",) * terms)


def _source(form: _Form) -> Source:
    path, language, template, _ = form
    return Source(path, template.format(_summation(_TERMS)).encode(), language)


@pytest.mark.parametrize("name", sorted(_FORMS))
def test_deep_summation_parses_and_analyzes(name: str) -> None:
    """A 900-term summation parses without recovery and its analysis runs to completion."""
    form = _FORMS[name]
    source = _source(form)
    assert tree_parser(source.language).tree(source).root_node.has_error is False
    findings: tuple[Finding, ...] = check(source, Policy())
    reported = tuple(sorted((finding.rule, finding.line, finding.column) for finding in findings))
    assert reported == form[3]
