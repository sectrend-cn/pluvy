"""Deeply nested syntax reaches every language entry without exhausting the stack."""

import pytest

from pluvy.engine import check
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Policy
from pluvy.source import Language, Source

_TERMS = 900

# file suffix, language, and the template that places the expression in a return slot
_FORMS: dict[str, tuple[str, Language, str]] = {
    "go": ("Sample.go", Language.GO, "package a\n\nfunc f() int {{\n\treturn {}\n}}\n"),
    "java": ("Sample.java", Language.JAVA, "class A {{ int f() {{ return {}; }} }}\n"),
    "javascript": ("Sample.js", Language.JAVASCRIPT, "function f() {{ return {}; }}\n"),
    "python": ("Sample.py", Language.PYTHON, "def f():\n    return {}\n"),
    "rust": ("Sample.rs", Language.RUST, "pub fn f() -> i32 {{ return {}; }}\n"),
    "tsx": ("Sample.tsx", Language.TSX, "function f(): number {{ return {}; }}\n"),
    "typescript": ("Sample.ts", Language.TYPESCRIPT, "function f(): number {{ return {}; }}\n"),
}


def _summation(terms: int) -> str:
    return " + ".join(("1",) * terms)


def _source(name: str) -> Source:
    path, language, template = _FORMS[name]
    return Source(path, template.format(_summation(_TERMS)).encode(), language)


@pytest.mark.parametrize("name", sorted(_FORMS))
def test_deep_summation_parses_and_analyzes(name: str) -> None:
    source = _source(name)
    assert tree_parser(source.language).tree(source).root_node.has_error is False
    findings = check(source, Policy())
    assert all(finding.path == source.path for finding in findings)
