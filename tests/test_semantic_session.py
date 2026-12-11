"""Session-scoped ownership of mutable semantic syntax interpretation."""

from dataclasses import dataclass, field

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


@dataclass
class _EqualSyntax(PythonSemanticSyntax):
    """A third-party adapter whose generated equality clears its hash."""

    derived: int = field(default=0, compare=False)

    def for_session(self) -> "_EqualSyntax":
        self.derived += 1
        return _EqualSyntax(derived=self.derived)


def _python_sources(count: int) -> tuple[Source, ...]:
    return tuple(
        Source(f"module{index}.py", b"def run() -> int:\n    return 1\n", Language.PYTHON)
        for index in range(count)
    )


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
        JavaSemanticSyntax(),
        JavaScriptSemanticSyntax(),
        TypeScriptSemanticSyntax(),
    ],
)
def test_stateless_adapters_share_the_composed_instance(syntax: SemanticSyntax) -> None:
    """Adapters without snapshot evidence keep using the composed instance."""
    assert syntax.for_session() is syntax


def test_go_interprets_each_session_on_its_own_instance() -> None:
    """Go retains per-snapshot evidence, so every session derives its own interpretation."""
    composed = GoSemanticSyntax()
    derived = composed.for_session()
    assert isinstance(derived, GoSemanticSyntax)
    assert derived is not composed
    assert derived.for_session() is not derived


def test_session_prepares_an_unhashable_adapter_once() -> None:
    """Dataclass equality never makes the session cache require a hashable adapter."""
    parser = PythonLanguage().parser
    composed = _EqualSyntax()
    with pytest.raises(TypeError):
        hash(composed)
    sources = _python_sources(3)
    session = AnalysisSession(Policy())
    session.prepare(sources, {Language.PYTHON: SemanticBinding(parser, composed)})
    assert composed.derived == 1
    derived = {id(session.context(source, parser).require_index().syntax) for source in sources}
    assert len(derived) == 1


def test_session_keeps_equal_but_distinct_compositions_apart() -> None:
    """Two adapters that compare equal still own one derived session each."""
    parser = PythonLanguage().parser
    first = _EqualSyntax()
    second = _EqualSyntax()
    assert first is not second and first == second
    sources = _python_sources(2)
    session = AnalysisSession(Policy())
    session.prepare((sources[0],), {Language.PYTHON: SemanticBinding(parser, first)})
    assert first == second
    session.prepare((sources[1],), {Language.PYTHON: SemanticBinding(parser, second)})
    first_session = session.context(sources[0], parser).require_index().syntax
    second_session = session.context(sources[1], parser).require_index().syntax
    assert (first.derived, second.derived) == (1, 1)
    assert first_session is not second_session
