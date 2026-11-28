"""Session-scoped ownership of mutable semantic syntax interpretation."""

import pytest

from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.languages.go.semantic_syntax import GoSemanticSyntax
from pluvy.languages.java.semantic_syntax import JavaSemanticSyntax
from pluvy.languages.javascript.semantic_syntax import JavaScriptSemanticSyntax
from pluvy.languages.python.plugin import PythonLanguage
from pluvy.languages.python.semantic_syntax import PythonSemanticSyntax
from pluvy.languages.typescript.semantic_syntax import TypeScriptSemanticSyntax
from pluvy.policy.models import Policy
from pluvy.semantics.model import SemanticSyntax
from pluvy.source import Language, Source


class _CountingSyntax(PythonSemanticSyntax):
    """Count the derived interpretations one composition hands to sessions."""

    def __init__(self) -> None:
        self.derived = 0

    def for_session(self) -> "_CountingSyntax":
        self.derived += 1
        return _CountingSyntax()


def test_session_derives_one_syntax_instance_for_all_snapshots() -> None:
    """A session owns one derived interpretation regardless of snapshot count."""
    parser = PythonLanguage().parser
    composed = _CountingSyntax()
    sources = tuple(
        Source(f"module{index}.py", b"def run() -> int:\n    return 1\n", Language.PYTHON)
        for index in range(3)
    )
    session = AnalysisSession(Policy())
    session.prepare(sources, {Language.PYTHON: SemanticBinding(parser, composed)})
    assert composed.derived == 1
    derived = {session.context(source, parser).require_index().syntax for source in sources}
    assert len(derived) == 1


@pytest.mark.parametrize(
    "syntax",
    [
        PythonSemanticSyntax(),
        GoSemanticSyntax(),
        JavaSemanticSyntax(),
        JavaScriptSemanticSyntax(),
        TypeScriptSemanticSyntax(),
    ],
)
def test_stateless_adapters_share_the_composed_instance(syntax: SemanticSyntax) -> None:
    """Adapters without snapshot evidence keep using the composed instance."""
    assert syntax.for_session() is syntax
