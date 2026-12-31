"""Session-scoped ownership of mutable semantic syntax interpretation."""

from dataclasses import dataclass, field

import pytest
from test_language_adapters import _only_policy

from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.diagnostics import AnalysisError
from pluvy.languages.go.semantic_syntax import GoSemanticSyntax
from pluvy.languages.java.semantic_syntax import JavaSemanticSyntax
from pluvy.languages.javascript.semantic_syntax import JavaScriptSemanticSyntax
from pluvy.languages.python.import_aliases import ImportAliases
from pluvy.languages.python.plugin import PythonLanguage
from pluvy.languages.python.semantic_syntax import PythonSemanticSyntax
from pluvy.languages.typescript.semantic_syntax import TypeScriptSemanticSyntax
from pluvy.plugins.builtins import builtin_registry, tree_parser
from pluvy.policy.models import Policy
from pluvy.semantics.model import SemanticSyntax, UsageEvidence
from pluvy.semantics.project import ProjectUsage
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
        JavaScriptSemanticSyntax(),
        TypeScriptSemanticSyntax(),
    ],
)
def test_stateless_adapters_share_the_composed_instance(syntax: SemanticSyntax) -> None:
    """Adapters without snapshot evidence keep using the composed instance."""
    assert syntax.for_session() is syntax


def test_python_semantic_syntax_derives_a_session_instance() -> None:
    """Python snapshot alias evidence lives on each session-derived syntax."""
    composed = PythonSemanticSyntax()
    first = composed.for_session()
    second = composed.for_session()
    assert first is not composed
    assert isinstance(first, PythonSemanticSyntax)
    assert second is not composed
    assert second is not first
    source = Source("module.py", b"import vendor\n", Language.PYTHON)
    context = tree_parser(Language.PYTHON).parse(source, Policy())
    first_aliases = first.import_aliases(context)
    assert isinstance(first_aliases, ImportAliases)
    assert first.import_aliases(context) is first_aliases
    second_aliases = second.import_aliases(context)
    assert isinstance(second_aliases, ImportAliases)
    assert second_aliases is not first_aliases


def test_go_semantic_syntax_derives_a_session_instance() -> None:
    """Go project evidence lives on each session-derived syntax, not the shared composition."""
    composed = GoSemanticSyntax()
    first = composed.for_session()
    second = composed.for_session()
    assert first is not composed
    assert isinstance(first, GoSemanticSyntax)
    assert second is not composed
    assert second is not first


def test_java_semantic_syntax_derives_a_session_instance() -> None:
    """Java overload evidence lives on each session-derived syntax, not the shared composition."""
    composed = JavaSemanticSyntax()
    first = composed.for_session()
    second = composed.for_session()
    assert first is not composed
    assert isinstance(first, JavaSemanticSyntax)
    assert second is not composed
    assert second is not first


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


def _usage_policy(*enabled: str) -> Policy:
    """Enable only the named checkers with configured third-party modules."""
    return _only_policy(*enabled, third_party_modules=("vendor",))


@dataclass
class _UsagePreparation:
    """Observe project linking, full usage preparation and captured sessions."""

    sessions: list[AnalysisSession] = field(default_factory=list)
    linked: int = 0
    prepared: int = 0
    evidenced: int = 0


def _observe_usage_preparation(monkeypatch: pytest.MonkeyPatch) -> _UsagePreparation:
    observation = _UsagePreparation()
    original_session = AnalysisSession.prepare
    original_link = ProjectUsage.link
    original_prepare = ProjectUsage.prepare
    original_evidence = ProjectUsage.evidence

    def captured_session(
        self: AnalysisSession,
        sources: tuple[Source, ...],
        bindings: dict[Language, SemanticBinding],
        prepare_usage: bool = True,
    ) -> None:
        observation.sessions.append(self)
        original_session(self, sources, bindings, prepare_usage)

    def counted_link(self: ProjectUsage) -> None:
        observation.linked += 1
        original_link(self)

    def counted_prepare(self: ProjectUsage) -> None:
        observation.prepared += 1
        original_prepare(self)

    def counted_evidence(self: ProjectUsage) -> UsageEvidence:
        observation.evidenced += 1
        return original_evidence(self)

    monkeypatch.setattr(AnalysisSession, "prepare", captured_session)
    monkeypatch.setattr(ProjectUsage, "link", counted_link)
    monkeypatch.setattr(ProjectUsage, "prepare", counted_prepare)
    monkeypatch.setattr(ProjectUsage, "evidence", counted_evidence)
    return observation


_MODEL = Source(
    "models.py",
    b"class Payload:\n    def __init__(self, value: object) -> None:\n        self.value = value\n",
    Language.PYTHON,
)
_APP = Source(
    "app.py",
    b"import vendor\nfrom models import Payload\n\ndef convert() -> Payload:\n"
    b"    return Payload(vendor.read())\n",
    Language.PYTHON,
)


def test_boundary_only_links_cross_file_conversion_without_usage_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observation = _observe_usage_preparation(monkeypatch)
    policy = _usage_policy("type.boundary")
    findings = builtin_registry().analyze_sources((_MODEL, _APP), policy)
    assert findings == ()
    assert (observation.linked, observation.prepared, observation.evidenced) == (1, 0, 0)
    session = observation.sessions[-1]
    context = session.context(_APP, tree_parser(Language.PYTHON))
    with pytest.raises(AnalysisError, match="Usage evidence was not prepared"):
        assert isinstance(context.require_usage(), UsageEvidence)


def test_usage_consumers_prepare_and_expose_usage_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observation = _observe_usage_preparation(monkeypatch)
    policy = _usage_policy(
        "unused.parameter",
        "unused.function",
        "unused.field",
        "unused.return",
    )
    findings = builtin_registry().analyze_sources((_MODEL, _APP), policy)
    assert [(finding.path, finding.line, finding.column, finding.rule) for finding in findings] == [
        ("models.py", 3, 14, "unused.field")
    ]
    assert (observation.linked, observation.prepared, observation.evidenced) == (1, 1, 1)
    session = observation.sessions[-1]
    context = session.context(_APP, tree_parser(Language.PYTHON))
    usage = context.require_usage()
    assert isinstance(usage, UsageEvidence)
