"""Exercise fail-closed analyzer registration with concrete contracts."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial, partialmethod, wraps

import pytest

from pluvy import cli
from pluvy.analysis.analyzer import TypedAnalyzer
from pluvy.analysis.context import TreeContext
from pluvy.analysis.contracts import Analyzer
from pluvy.analysis.requirements import RuleRequirements
from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.diagnostics import AnalysisError, Finding
from pluvy.languages.python import PythonLanguage
from pluvy.languages.python.semantic_syntax import PythonSemanticSyntax
from pluvy.languages.semantic_nodes import SemanticNodes
from pluvy.plugins.builtins import builtin_analyzers
from pluvy.plugins.bundles import BundleRegistry
from pluvy.plugins.profiles import AnalysisProfile
from pluvy.plugins.registry import AnalyzerRegistry
from pluvy.policy.models import Policy
from pluvy.semantics.model import SemanticSyntax
from pluvy.source import Language, LanguageDefinition, Source
from pluvy.syntax import parse as parse_tree


@dataclass(frozen=True)
class _AnalyzerWithoutRequirements:
    """A HEAD-shaped structured analyzer without the requirements capability."""

    name: str = "test.failing"
    definition: LanguageDefinition = PythonLanguage().definition
    profile: AnalysisProfile = AnalysisProfile(("type.signature", "type.broad"))
    semantic_binding: SemanticBinding | None = None
    api_version: int = 2
    rule_ids: tuple[str, ...] = (
        "type.suppression",
        "size.lines",
        "size.statements",
        "size.complexity",
        "size.nesting",
        "size.parameters",
        "architecture.owner",
        "architecture.structure",
        "architecture.import",
        "architecture.dispatch",
        "architecture.object_model",
        "type.annotation",
        "type.signature",
        "type.assertion",
        "type.broad",
        "imports.wildcard",
        "type.boundary",
        "unused.parameter",
        "unused.function",
        "unused.field",
        "unused.return",
        "test.failure",
    )

    def __getattr__(self, item: str) -> Callable[[Policy], RuleRequirements]:
        """Expose only the historical untyped shape while missing capabilities stay absent."""
        raise AttributeError(item)

    def needs_semantics(self, policy: Policy) -> bool:
        """The HEAD-shaped analyzer has no semantic evidence consumer."""
        return False

    def validate(self) -> None:
        """This synthetic failing analyzer requires no syntax capabilities."""

    def analyze(
        self, source: Source, policy: Policy, session: AnalysisSession | None = None
    ) -> tuple[Finding, ...]:
        """Accept Analyzer inputs and fail before applying policy."""
        raise RuntimeError(
            f"fixture failure for {source.path} under policy {policy.version} "
            f"with session {session!r}"
        )


@dataclass(frozen=True)
class _FailingAnalyzer(_AnalyzerWithoutRequirements, Analyzer):
    """A registered analyzer that fails during execution."""

    def requirements(self, policy: Policy) -> RuleRequirements:
        """The synthetic failing analyzer declares no evidence consumers."""
        return RuleRequirements()

    def needs_semantics(self, policy: Policy) -> bool:
        """The synthetic failing analyzer has no semantic evidence consumer."""
        return self.requirements(policy).requires_semantics


@dataclass(frozen=True)
class _ProtocolOnlyAnalyzer(_AnalyzerWithoutRequirements, Analyzer):
    """An analyzer that exposes only the protocol's unimplemented requirements stub."""

    requirements = Analyzer.requirements


class _InstanceProtocolOnlyAnalyzer(_ProtocolOnlyAnalyzer):
    """An analyzer whose instance directly holds the unbound requirements stub."""

    def __init__(self) -> None:
        self.__dict__["requirements"] = Analyzer.requirements


class _ProtocolOnlySemanticSyntax(PythonSemanticSyntax):
    """A semantic syntax that exposes only the protocol's unimplemented peers stub."""

    semantic_peers = SemanticSyntax.semantic_peers


def test_missing_required_analyzer_fails_closed() -> None:
    registry = AnalyzerRegistry()
    source = Source("app.py", b"", Language.PYTHON)

    with pytest.raises(AnalysisError, match="No required analyzer"):
        registry.analyze(source, Policy())


def test_duplicate_language_registration_fails_closed() -> None:
    registry = AnalyzerRegistry()
    analyzer = _FailingAnalyzer()
    registry.register(analyzer)

    with pytest.raises(AnalysisError, match="Duplicate analyzer for language"):
        registry.register(_FailingAnalyzer(name="test.second"))


def test_analyzer_failure_fails_closed() -> None:
    registry = AnalyzerRegistry()
    analyzer = _FailingAnalyzer()
    registry.register(analyzer)

    with pytest.raises(AnalysisError, match="Analyzer test.failing failed"):
        registry.analyze(Source("app.py", b"", Language.PYTHON), Policy())


@dataclass(frozen=True)
class _FailingTreeBundle:
    """A typed bundle that fails during execution."""

    name: str = "test.bundle"
    requirements: RuleRequirements = RuleRequirements()
    api_version: int = 2
    rule_ids: tuple[str, ...] = ("test.bundle.rule",)

    def check(self, context: TreeContext) -> tuple[Finding, ...]:
        raise RuntimeError("bundle fixture failure")


def test_analyzer_missing_required_rule_fails_closed() -> None:
    registry = AnalyzerRegistry()
    analyzer = _FailingAnalyzer(rule_ids=("type.broad",))

    with pytest.raises(AnalysisError, match="missing rules"):
        registry.register(analyzer)


def test_duplicate_rule_ownership_fails_closed() -> None:
    registry = BundleRegistry()
    registry.register(_FailingTreeBundle())

    with pytest.raises(AnalysisError, match="Conflicting rule ownership"):
        registry.register(_FailingTreeBundle(name="test.second"))


def test_bundle_failure_fails_closed() -> None:
    registry = BundleRegistry()
    registry.register(_FailingTreeBundle())
    source = Source("app.js", b"const value = 1;", Language.JAVASCRIPT)
    context = TreeContext(source, parse_tree(source), Policy())

    with pytest.raises(AnalysisError, match="Rule bundle test.bundle failed"):
        registry.run(context)


@pytest.mark.parametrize(
    "analyzer",
    [
        _FailingAnalyzer(name=""),
        _FailingAnalyzer(api_version=1),
        _FailingAnalyzer(rule_ids=()),
        _FailingAnalyzer(rule_ids=("type.broad", "type.broad")),
        _FailingAnalyzer(rule_ids=("type.broad", "")),
    ],
)
def test_invalid_analyzer_metadata_fails_closed(analyzer: _FailingAnalyzer) -> None:
    with pytest.raises(AnalysisError):
        AnalyzerRegistry().register(analyzer)


@pytest.mark.parametrize(
    "suffixes",
    [
        (),
        (".py", ".py"),
        ("py",),
        (".",),
        ("..",),
        (".py.",),
        (".bad/path",),
        (".foo.bar",),
    ],
)
def test_invalid_suffixes_cannot_hide_selected_files(suffixes: tuple[str, ...]) -> None:
    definition = LanguageDefinition(Language.PYTHON, suffixes)
    with pytest.raises(AnalysisError, match="suffix"):
        AnalyzerRegistry().register(_FailingAnalyzer(definition=definition))


def test_conflicting_suffix_registration_is_atomic() -> None:
    registry = AnalyzerRegistry()
    registry.register(_FailingAnalyzer())
    language = Language("alternative")
    conflicting = LanguageDefinition(language, (".new", ".py"))
    with pytest.raises(AnalysisError, match="Conflicting language suffix"):
        registry.register(_FailingAnalyzer(name="test.alternative", definition=conflicting))
    assert registry.language_for("example.new") is None
    assert registry.language_for("example.py") == Language.PYTHON
    accepted = LanguageDefinition(language, (".new",))
    registry.register(_FailingAnalyzer(name="test.alternative", definition=accepted))
    assert registry.language_for("example.new") == language


@pytest.mark.parametrize("required", [(), ("",), ("type.broad", "type.broad")])
def test_invalid_required_rules_are_rejected(required: tuple[str, ...]) -> None:
    with pytest.raises(AnalysisError, match="Invalid required rules"):
        AnalyzerRegistry().register(_FailingAnalyzer(profile=AnalysisProfile(required)))


@pytest.mark.parametrize(
    "bundle",
    [
        _FailingTreeBundle(name=""),
        _FailingTreeBundle(api_version=1),
        _FailingTreeBundle(rule_ids=()),
        _FailingTreeBundle(rule_ids=("test.rule", "test.rule")),
        _FailingTreeBundle(rule_ids=("",)),
    ],
)
def test_invalid_bundle_metadata_fails_closed(bundle: _FailingTreeBundle) -> None:
    with pytest.raises(AnalysisError):
        BundleRegistry().register(bundle)


class _UndeclaredBundle(_FailingTreeBundle):
    """Exercise the rule-ownership check after an otherwise valid registration."""

    def check(self, context: TreeContext) -> tuple[Finding, ...]:
        return (
            Finding(
                path=context.source.path,
                line=1,
                column=1,
                rule="unregistered",
                message="Invalid plugin output",
            ),
        )


def test_undeclared_bundle_findings_fail_closed() -> None:
    registry = BundleRegistry()
    registry.register(_UndeclaredBundle())
    source = Source("app.js", b"", Language.JAVASCRIPT)
    with pytest.raises(AnalysisError, match="undeclared rule"):
        registry.run(TreeContext(source, parse_tree(source), Policy()))


class _UndeclaredAnalyzer(_FailingAnalyzer):
    """Exercise analyzer-level output validation independently of bundle machinery."""

    def analyze(
        self, source: Source, policy: Policy, session: AnalysisSession | None = None
    ) -> tuple[Finding, ...]:
        """Accept Analyzer inputs and emit an ownership violation regardless of policy."""
        return (
            Finding(
                path=source.path,
                line=1,
                column=1,
                rule="unregistered",
                message="Invalid analyzer output",
            ),
        )


def test_undeclared_analyzer_findings_fail_closed() -> None:
    registry = AnalyzerRegistry()
    registry.register(_UndeclaredAnalyzer())
    with pytest.raises(AnalysisError, match="undeclared rule"):
        registry.analyze(Source("app.py", b"", Language.PYTHON), Policy())


def test_duplicate_bundle_identity_is_rejected() -> None:
    registry = BundleRegistry()
    bundle = _FailingTreeBundle()
    registry.register(bundle)
    with pytest.raises(AnalysisError, match="Duplicate or empty rule bundle"):
        registry.register(bundle)


def test_duplicate_analyzer_identity_is_rejected() -> None:
    registry = AnalyzerRegistry()
    analyzer = _FailingAnalyzer()
    registry.register(analyzer)
    with pytest.raises(AnalysisError, match="Duplicate or empty analyzer"):
        registry.register(analyzer)


def test_fully_disabled_bundle_is_not_invoked() -> None:
    registry = BundleRegistry()
    registry.register(_FailingTreeBundle())
    source = Source("app.js", b"", Language.JAVASCRIPT)
    context = TreeContext(source, parse_tree(source), Policy())
    assert registry.run(context, frozenset({"test.bundle.rule"})) == ()


def test_disabled_findings_do_not_hide_invalid_bundle_output() -> None:
    registry = BundleRegistry()
    registry.register(_UndeclaredBundle(rule_ids=("test.first", "test.second")))
    source = Source("app.js", b"", Language.JAVASCRIPT)
    context = TreeContext(source, parse_tree(source), Policy())
    with pytest.raises(AnalysisError, match="undeclared rule"):
        registry.run(context, frozenset({"test.first", "unregistered"}))


def test_bundle_requirements_aggregate_only_enabled_consumers() -> None:
    registry = BundleRegistry()
    registry.register(
        _FailingTreeBundle(
            name="test.boundary",
            requirements=RuleRequirements(semantic_evidence=True),
            rule_ids=("type.boundary",),
        )
    )
    registry.register(
        _FailingTreeBundle(
            name="test.usage",
            requirements=RuleRequirements(usage_evidence=True),
            rule_ids=("unused.function",),
        )
    )
    assert registry.requires_semantics
    assert registry.requirements(frozenset({"type.boundary", "unused.function"})) == (
        RuleRequirements()
    )
    assert not registry.needs_semantics(frozenset({"type.boundary", "unused.function"}))
    assert registry.requirements(frozenset({"unused.function"})) == RuleRequirements(
        semantic_evidence=True
    )
    assert registry.needs_semantics(frozenset({"unused.function"}))
    assert registry.requirements(frozenset({"type.boundary"})) == RuleRequirements(
        usage_evidence=True
    )
    assert registry.requirements(frozenset()) == RuleRequirements(
        semantic_evidence=True, usage_evidence=True
    )


def test_failing_analyzer_declares_no_evidence_requirements() -> None:
    analyzer = _FailingAnalyzer()
    assert analyzer.requirements(Policy()) == RuleRequirements()
    assert not analyzer.needs_semantics(Policy())


def test_usage_only_bundle_still_requires_semantic_capability() -> None:
    bundles = BundleRegistry()
    bundles.register(_FailingTreeBundle())
    analyzer = TypedAnalyzer(
        "test.usage_only",
        PythonLanguage().definition,
        PythonLanguage().parser,
        bundles,
        AnalysisProfile(("test.bundle.rule",)),
    )
    bundles.register(
        _FailingTreeBundle(
            name="test.usage",
            requirements=RuleRequirements(usage_evidence=True),
            rule_ids=("unused.function",),
        )
    )
    with pytest.raises(AnalysisError, match="Required semantic capability is unavailable"):
        AnalyzerRegistry().register(analyzer)


def _typed_python_analyzer(semantics: SemanticSyntax) -> TypedAnalyzer:
    """Compose a typed Python analyzer over the failing bundle fixture."""
    bundles = BundleRegistry()
    bundles.register(_FailingTreeBundle())
    return TypedAnalyzer(
        "test.peers",
        PythonLanguage().definition,
        PythonLanguage().parser,
        bundles,
        AnalysisProfile(("test.bundle.rule",)),
        semantics,
    )


def test_analyzer_without_requirements_is_rejected_atomically() -> None:
    registry = AnalyzerRegistry()
    registry.register(_FailingAnalyzer())
    names = set(registry._names)
    analyzers = dict(registry._analyzers)
    definitions = dict(registry._languages._definitions)
    suffixes = dict(registry._languages._suffixes)
    semantics = dict(registry._semantics)
    analyzer = _AnalyzerWithoutRequirements(
        name="test.legacy",
        definition=LanguageDefinition(Language("legacy"), (".legacy",)),
    )

    with pytest.raises(
        AnalysisError,
        match=r"Analyzer test\.legacy is missing required capability: requirements\(policy\)",
    ):
        registry.register(analyzer)

    assert registry._names == names
    assert registry._analyzers == analyzers
    assert registry._languages._definitions == definitions
    assert registry._languages._suffixes == suffixes
    assert registry._semantics == semantics
    assert registry.language_for("example.legacy") is None
    assert registry.language_for("app.py") == Language.PYTHON


def test_inherited_requirements_stub_is_rejected() -> None:
    with pytest.raises(AnalysisError, match=r"missing required capability: requirements\(policy\)"):
        AnalyzerRegistry().register(_ProtocolOnlyAnalyzer())


def test_instance_assigned_requirements_stub_is_rejected() -> None:
    with pytest.raises(AnalysisError, match=r"missing required capability: requirements\(policy\)"):
        AnalyzerRegistry().register(_InstanceProtocolOnlyAnalyzer())


def test_semantic_syntax_without_peers_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as scope:
        scope.delattr(SemanticNodes, "semantic_peers")
        analyzer = _typed_python_analyzer(PythonSemanticSyntax())
        with pytest.raises(
            AnalysisError,
            match=r"semantic syntax is missing required capability: semantic_peers\(\)",
        ):
            AnalyzerRegistry().register(analyzer)

    protocol_analyzer = _typed_python_analyzer(_ProtocolOnlySemanticSyntax())
    with pytest.raises(
        AnalysisError,
        match=r"semantic syntax is missing required capability: semantic_peers\(\)",
    ):
        AnalyzerRegistry().register(protocol_analyzer)


def test_analyzer_with_required_capabilities_registers() -> None:
    registry = AnalyzerRegistry()
    registry.register(_typed_python_analyzer(PythonSemanticSyntax()))

    assert registry.language_for("app.py") == Language.PYTHON
    assert registry.needs_usage((Source("app.py", b"", Language.PYTHON),), Policy()) is False


def test_cli_reports_legacy_analyzer_registration_as_gate_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def legacy_registry() -> AnalyzerRegistry:
        analyzers = AnalyzerRegistry()
        analyzers.register(_AnalyzerWithoutRequirements())
        return analyzers

    monkeypatch.setattr(cli, "registry", legacy_registry)
    exit_code = cli.main(["--all"])
    captured = capsys.readouterr()

    assert exit_code == 2
    assert captured.out == ""
    assert "Architecture gate error:" in captured.err
    assert "missing required capability: requirements(policy)" in captured.err


class _DelegatingAnalyzer:
    __slots__ = ("_inner",)

    def __init__(self, inner: TypedAnalyzer) -> None:
        self._inner = inner

    @property
    def name(self) -> str:
        return self._inner.name

    @property
    def definition(self) -> LanguageDefinition:
        return self._inner.definition

    @property
    def profile(self) -> AnalysisProfile:
        return self._inner.profile

    @property
    def semantic_binding(self) -> SemanticBinding | None:
        return self._inner.semantic_binding

    @property
    def api_version(self) -> int:
        return self._inner.api_version

    @property
    def rule_ids(self) -> tuple[str, ...]:
        return self._inner.rule_ids

    def needs_semantics(self, policy: Policy) -> bool:
        return self._inner.needs_semantics(policy)

    def validate(self) -> None:
        self._inner.validate()

    def analyze(
        self, source: Source, policy: Policy, session: AnalysisSession | None = None
    ) -> tuple[Finding, ...]:
        return self._inner.analyze(source, policy, session)


class _InstanceBoundAnalyzer(_DelegatingAnalyzer):
    __slots__ = ()
    requirements: Callable[[Policy], RuleRequirements]

    def __init__(self, inner: TypedAnalyzer) -> None:
        super().__init__(inner)
        self.requirements = inner.requirements


class _DictInstanceBoundAnalyzer(_InstanceBoundAnalyzer):
    pass


class _SlottedInstanceBoundAnalyzer(_InstanceBoundAnalyzer):
    __slots__ = ("requirements",)


class _PartialRequirementsAnalyzer(_DictInstanceBoundAnalyzer):
    def __init__(self, inner: TypedAnalyzer) -> None:
        super().__init__(inner)
        self.requirements = partial(self.requirements)


class _WrappedRequirementsAnalyzer(_DictInstanceBoundAnalyzer):
    def __init__(self, inner: TypedAnalyzer) -> None:
        super().__init__(inner)

        @wraps(inner.requirements)
        def requirements(policy: Policy) -> RuleRequirements:
            return inner.requirements(policy)

        self.requirements = requirements


class _RequirementsMixin:
    def requirements(self, policy: Policy) -> RuleRequirements:
        return RuleRequirements(usage_evidence=bool(policy.version))


class _MixedRequirementsAnalyzer(_RequirementsMixin, _FailingAnalyzer):
    pass


class _PartialMethodRequirementsAnalyzer(_DelegatingAnalyzer):
    def _requirements(self, policy: Policy) -> RuleRequirements:
        return self._inner.requirements(policy)

    requirements = partialmethod(_requirements)


@dataclass(frozen=True, slots=True)
class _FrozenSlotsRequirementsAnalyzer(_FailingAnalyzer):
    def requirements(self, policy: Policy) -> RuleRequirements:
        return RuleRequirements(usage_evidence=bool(policy.version))


class _InstanceBoundSemanticSyntax(PythonSemanticSyntax):
    __slots__ = ()
    semantic_peers: Callable[[], frozenset[Language]]

    def __init__(self, inner: PythonSemanticSyntax) -> None:
        self.semantic_peers = inner.semantic_peers


class _DictInstanceBoundSemanticSyntax(_InstanceBoundSemanticSyntax):
    pass


class _SlottedInstanceBoundSemanticSyntax(_InstanceBoundSemanticSyntax):
    __slots__ = ("semantic_peers",)


class _PartialSemanticSyntax(_DictInstanceBoundSemanticSyntax):
    def __init__(self, inner: PythonSemanticSyntax) -> None:
        super().__init__(inner)
        self.semantic_peers = partial(self.semantic_peers)


class _WrappedSemanticSyntax(_DictInstanceBoundSemanticSyntax):
    def __init__(self, inner: PythonSemanticSyntax) -> None:
        super().__init__(inner)

        @wraps(inner.semantic_peers)
        def semantic_peers() -> frozenset[Language]:
            return inner.semantic_peers()

        self.semantic_peers = semantic_peers


class _SemanticPeersMixin:
    def semantic_peers(self) -> frozenset[Language]:
        return frozenset()


class _MixedSemanticSyntax(_SemanticPeersMixin, PythonSemanticSyntax):
    pass


class _PartialMethodSemanticPeersMixin:
    def _semantic_peers(self) -> frozenset[Language]:
        return frozenset()

    semantic_peers = partialmethod(_semantic_peers)


class _PartialMethodSemanticSyntax(_PartialMethodSemanticPeersMixin, PythonSemanticSyntax):
    pass


@dataclass(frozen=True, slots=True)
class _FrozenSlotsSemanticSyntax(PythonSemanticSyntax):
    def semantic_peers(self) -> frozenset[Language]:
        return frozenset()


@pytest.mark.parametrize(
    ("analyzer_type", "slots"),
    (
        (_DictInstanceBoundAnalyzer, ()),
        (_SlottedInstanceBoundAnalyzer, ("requirements",)),
    ),
    ids=("instance-dict", "instance-slots"),
)
def test_instance_bound_requirements_register_and_analyze(
    analyzer_type: type[_InstanceBoundAnalyzer], slots: tuple[str, ...]
) -> None:
    registry = AnalyzerRegistry()
    analyzer = analyzer_type(builtin_analyzers()[0])
    source = Source("app.py", b"from os import *\n", Language.PYTHON)

    registry.register(analyzer)

    assert _DelegatingAnalyzer.__slots__ == ("_inner",)
    assert analyzer_type.__slots__ == slots
    assert registry.needs_usage((source,), Policy()) is True
    findings = registry.analyze_sources((source,), Policy())
    assert [(finding.line, finding.rule) for finding in findings] == [(1, "imports.wildcard")]


@pytest.mark.parametrize(
    ("syntax_type", "slots"),
    (
        (_DictInstanceBoundSemanticSyntax, ()),
        (_SlottedInstanceBoundSemanticSyntax, ("semantic_peers",)),
    ),
    ids=("instance-dict", "instance-slots"),
)
def test_instance_bound_semantic_peers_register(
    monkeypatch: pytest.MonkeyPatch,
    syntax_type: type[_InstanceBoundSemanticSyntax],
    slots: tuple[str, ...],
) -> None:
    registry = AnalyzerRegistry()
    syntax = syntax_type(PythonSemanticSyntax())
    monkeypatch.delattr(SemanticNodes, "semantic_peers")

    registry.register(_typed_python_analyzer(syntax))

    assert syntax_type.__slots__ == slots

    assert registry.language_for("app.py") == Language.PYTHON
    assert registry.needs_usage((Source("app.py", b"", Language.PYTHON),), Policy()) is False
    assert syntax.semantic_peers() == frozenset()
    assert ("semantic_peers" in syntax.__dict__) is (
        syntax_type is _DictInstanceBoundSemanticSyntax
    )


@pytest.mark.parametrize(
    "factory",
    (
        lambda: _PartialRequirementsAnalyzer(builtin_analyzers()[0]),
        lambda: _WrappedRequirementsAnalyzer(builtin_analyzers()[0]),
        lambda: _MixedRequirementsAnalyzer(),
        lambda: _PartialMethodRequirementsAnalyzer(builtin_analyzers()[0]),
        lambda: _FrozenSlotsRequirementsAnalyzer(),
    ),
    ids=("partial", "wraps", "mixin", "partialmethod", "frozen-slots"),
)
def test_non_stub_requirements_forms_register(factory: Callable[[], Analyzer]) -> None:
    registry = AnalyzerRegistry()

    registry.register(factory())

    assert registry.language_for("app.py") == Language.PYTHON


@pytest.mark.parametrize(
    "factory",
    (
        lambda: _PartialSemanticSyntax(PythonSemanticSyntax()),
        lambda: _WrappedSemanticSyntax(PythonSemanticSyntax()),
        lambda: _MixedSemanticSyntax(),
        lambda: _PartialMethodSemanticSyntax(),
        lambda: _FrozenSlotsSemanticSyntax(),
    ),
    ids=("partial", "wraps", "mixin", "partialmethod", "frozen-slots"),
)
def test_non_stub_semantic_peers_forms_register(factory: Callable[[], SemanticSyntax]) -> None:
    registry = AnalyzerRegistry()
    syntax = factory()

    registry.register(_typed_python_analyzer(syntax))

    assert registry.language_for("app.py") == Language.PYTHON
    assert syntax.semantic_peers() == frozenset()


@dataclass(frozen=True)
class _MinimalAnalyzer:
    """A custom analyzer whose semantic demand lives only in requirements."""

    name: str = "test.minimal"
    definition: LanguageDefinition = PythonLanguage().definition
    profile: AnalysisProfile = AnalysisProfile(("imports.wildcard",))
    semantic_binding: SemanticBinding | None = None
    api_version: int = 2
    rule_ids: tuple[str, ...] = ("imports.wildcard",)

    def requirements(self, policy: Policy) -> RuleRequirements:
        """Declare usage evidence only while its rule remains enabled."""
        return RuleRequirements(
            usage_evidence="imports.wildcard" not in policy.checkers.disabled_rules()
        )

    def validate(self) -> None:
        """This minimal analyzer requires no syntax capabilities."""

    def analyze(
        self, source: Source, policy: Policy, session: AnalysisSession | None = None
    ) -> tuple[Finding, ...]:
        """Return one finding for the analyzed source."""
        return (
            Finding(
                path=source.path,
                line=1,
                column=1,
                rule="imports.wildcard",
                message=f"minimal finding for {source.path} ({policy.version}, {session!r})",
            ),
        )


def test_minimal_analyzer_without_needs_semantics_analyzes() -> None:
    analyzer: Analyzer = _MinimalAnalyzer()
    registry = AnalyzerRegistry()
    registry.register(analyzer)
    first = Source("first.py", b"", Language.PYTHON)
    second = Source("second.py", b"", Language.PYTHON)
    policy = Policy()

    assert registry.needs_usage((first,), policy) is True
    assert [(f.path, f.rule) for f in registry.analyze(first, policy)] == [
        ("first.py", "imports.wildcard")
    ]
    assert [(f.path, f.rule) for f in registry.analyze_sources((first, second), policy)] == [
        ("first.py", "imports.wildcard"),
        ("second.py", "imports.wildcard"),
    ]
