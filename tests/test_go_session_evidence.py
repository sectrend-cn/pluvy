"""One Go analysis session owns its snapshot interpretation and field evidence."""

from functools import cached_property

import pytest

from pluvy.analysis.context import TreeContext
from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.engine import registry
from pluvy.languages.go import GoLanguage
from pluvy.languages.go.consumed_fields import (
    Consumption,
    Expansion,
    GoConsumedFields,
    GoFieldEvidence,
)
from pluvy.languages.go.semantic_syntax import GoSemanticSyntax
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ImportedName, Scope
from pluvy.semantics.project import ProjectUsage
from pluvy.semantics.usage import UsageRule
from pluvy.source import Language, Source

_VALUE = "package sample\ntype Value struct { unread string }\n"
_USE = 'package sample\nimport "reflect"\nfunc use(v Value) { reflect.DeepEqual(v, v) }\n'
_EXPANDED_VALUE = "package sample\ntype Value struct { child Leaf }\n"
_EXPANDED_LEAF = "package sample\ntype Leaf struct { secret int }\n"
_REPLACED_VALUE = "package sample\ntype Value struct { other string }\n"
_CHAINED_VALUE = """package q

import "reflect"

type Root struct { child Leaf }
type Leaf struct { secret int }

var v0 = v1
var v1 = v2
var v2 = v3
var v3 = Root{}

func Use() { reflect.DeepEqual(v0.child, v0.child) }
"""
_RUST_VALUE = (
    "pub struct Value {\n    pub unread: i32,\n}\n\npub fn use_it(value: &Value) -> i32 {\n"
    "    value.unread\n}\n"
)


class _CountingGoSyntax(GoSemanticSyntax):
    """Count the snapshot evidence one derived Go interpretation reads."""

    def __init__(self) -> None:
        self.derived = 0
        self.sessions: list[_CountingGoSyntax] = []
        self.import_calls = 0
        self.package_calls = 0
        self.interpreted_imports = 0
        self.interpreted_packages = 0

    def for_session(self) -> "_CountingGoSyntax":
        self.derived += 1
        derived = _CountingGoSyntax()
        self.sessions.append(derived)
        return derived

    def imports(self, context: TreeContext) -> tuple[ImportedName, ...]:
        self.import_calls += 1
        return super().imports(context)

    def package(self, context: TreeContext) -> str:
        self.package_calls += 1
        return super().package(context)

    def _import_specs(self, context: TreeContext) -> tuple[ImportedName, ...]:
        self.interpreted_imports += 1
        return super()._import_specs(context)

    def _package_clause(self, context: TreeContext) -> str:
        self.interpreted_packages += 1
        return super()._package_clause(context)


def _package_sources(count: int) -> tuple[Source, ...]:
    """Build one directory of same-package snapshots that each marshal a value."""
    return tuple(
        Source(
            f"pkg/file{index}.go",
            (
                "package sample\n"
                'import "encoding/json"\n'
                f"type Value{index} struct {{ Read string }}\n"
                f"func use{index}() {{ json.Marshal(Value{index}{{}}) }}\n"
            ).encode(),
            Language.GO,
        )
        for index in range(count)
    )


def _unused_fields(*snapshots: tuple[str, str, Language]) -> set[str]:
    """Return the unused field names the gate reports for one mixed snapshot set."""
    sources = tuple(Source(path, code.encode(), language) for path, code, language in snapshots)
    findings = registry().analyze_sources(sources, Policy())
    return {finding.message.split("'")[1] for finding in findings if finding.rule == "unused.field"}


def _session(
    sources: tuple[Source, ...], composed: GoSemanticSyntax, language: GoLanguage
) -> AnalysisSession:
    session = AnalysisSession(Policy())
    session.prepare(sources, {Language.GO: SemanticBinding(language.parser, composed)})
    return session


def _unused_field_names(index: SemanticIndex) -> list[str]:
    """Name the unused fields one prepared snapshot still reports."""
    return [
        finding.message.split("'")[1]
        for finding in UsageRule().check(index.context)
        if finding.rule == "unused.field"
    ]


def _index(session: AnalysisSession, language: GoLanguage, source: Source) -> SemanticIndex:
    return session.context(source, language.parser).require_index()


@pytest.mark.parametrize("count", [4, 8, 16])
def test_a_session_interprets_each_snapshot_imports_and_package_once(count: int) -> None:
    """One derived Go interpretation stays linear in the snapshot count."""
    composed = _CountingGoSyntax()
    sources = _package_sources(count)
    language = GoLanguage()
    session = _session(sources, composed, language)
    assert composed.derived == 1
    assert len(composed.sessions) == 1
    derived = composed.sessions[0]
    interpretations = {_index(session, language, source).syntax for source in sources}
    assert interpretations == {derived}
    assert (derived.interpreted_imports, derived.interpreted_packages) == (count, count)
    assert derived.import_calls <= 3 * count
    assert derived.package_calls <= 2 * count


def test_repeated_preparation_and_evidence_reuse_one_snapshot_interpretation() -> None:
    """Repeated preparation and evidence read the cached imports and package clause."""
    composed = _CountingGoSyntax()
    sources = _package_sources(4)
    language = GoLanguage()
    session = _session(sources, composed, language)
    derived = composed.sessions[0]
    session.prepare(sources, {Language.GO: SemanticBinding(language.parser, composed)})
    project = ProjectUsage(tuple(_index(session, language, source) for source in sources))
    project.prepare()
    first = project.evidence()
    assert project.evidence() == first
    assert composed.derived == 1
    assert (derived.interpreted_imports, derived.interpreted_packages) == (4, 4)


def test_package_linking_and_consumption_are_order_independent() -> None:
    """Same-package reads reach a peer snapshot whatever the snapshot order is."""
    value = ("a/value.go", _VALUE, Language.GO)
    use = ("a/use.go", _USE, Language.GO)
    forward = _unused_fields(value, use)
    reverse = _unused_fields(use, value)
    repeated = _unused_fields(value, use)
    assert forward == reverse == repeated == set()


def test_package_grouping_requires_one_declared_package_per_directory() -> None:
    """Peer symbols link only snapshots sharing interop group, directory and package."""
    value = ("a/value.go", _VALUE, Language.GO)
    use = ("a/use.go", _USE, Language.GO)
    assert _unused_fields(value, use) == set()
    assert _unused_fields(value, ("b/use.go", _USE, Language.GO)) == {"unread"}
    other_package = ("a/use.go", _USE.replace("package sample", "package other"), Language.GO)
    assert _unused_fields(value, other_package) == {"unread"}
    assert _unused_fields(value, use, ("a/value.rs", _RUST_VALUE, Language.RUST)) == set()


def test_field_consumption_stays_inside_its_analysis_session() -> None:
    """A consuming session never proves reads for a later independent session."""
    value = Source("value.go", _VALUE.encode(), Language.GO)
    use = Source("use.go", _USE.encode(), Language.GO)
    language = GoLanguage()
    consuming = _session((value, use), GoSemanticSyntax(), language)
    separate = _session((value,), GoSemanticSyntax(), language)
    consuming_index = _index(consuming, language, value)
    separate_index = _index(separate, language, value)
    assert consuming_index.syntax is not separate_index.syntax
    assert _unused_field_names(consuming_index) == []
    assert _unused_field_names(separate_index) == ["unread"]


def test_narrowing_one_sessions_input_reports_the_dropped_evidence() -> None:
    """Re-preparing with fewer snapshots never keeps reads the wider set proved."""
    value = Source("value.go", _VALUE.encode(), Language.GO)
    use = Source("use.go", _USE.encode(), Language.GO)
    language = GoLanguage()
    syntax = GoSemanticSyntax()
    session = _session((value, use), syntax, language)
    assert _unused_field_names(_index(session, language, value)) == []
    session.prepare((value,), {Language.GO: SemanticBinding(language.parser, syntax)})
    assert _unused_field_names(_index(session, language, value)) == ["unread"]
    separate = _session((value,), GoSemanticSyntax(), language)
    assert _unused_field_names(_index(separate, language, value)) == ["unread"]


def test_extending_one_sessions_input_consumes_evidence_from_new_snapshots() -> None:
    """A wider snapshot set proves reads that a narrower preparation could not."""
    value = Source("value.go", _EXPANDED_VALUE.encode(), Language.GO)
    use = Source("use.go", _USE.encode(), Language.GO)
    leaf = Source("leaf.go", _EXPANDED_LEAF.encode(), Language.GO)
    language = GoLanguage()
    syntax = GoSemanticSyntax()
    session = _session((value, use), syntax, language)
    assert _unused_field_names(_index(session, language, value)) == []
    session.prepare((value, use, leaf), {Language.GO: SemanticBinding(language.parser, syntax)})
    assert _unused_field_names(_index(session, language, value)) == []
    assert _unused_field_names(_index(session, language, leaf)) == []
    separate = _session((value, use, leaf), GoSemanticSyntax(), language)
    assert _unused_field_names(_index(separate, language, leaf)) == []


def test_replacing_one_sessions_input_reports_its_own_evidence() -> None:
    """A replaced snapshot set never inherits reads from the snapshots it displaced."""
    value = Source("value.go", _VALUE.encode(), Language.GO)
    use = Source("use.go", _USE.encode(), Language.GO)
    replacement = Source("replacement.go", _REPLACED_VALUE.encode(), Language.GO)
    language = GoLanguage()
    syntax = GoSemanticSyntax()
    session = _session((value, use), syntax, language)
    assert _unused_field_names(_index(session, language, value)) == []
    session.prepare((replacement,), {Language.GO: SemanticBinding(language.parser, syntax)})
    assert _unused_field_names(_index(session, language, replacement)) == ["other"]


def test_repeated_preparation_reproves_reads_from_resolved_types() -> None:
    """A re-prepared session proves reads with the types its latest preparation resolved."""
    value = Source("q/q.go", _CHAINED_VALUE.encode(), Language.GO)
    language = GoLanguage()
    syntax = GoSemanticSyntax()
    session = _session((value,), syntax, language)
    assert _unused_field_names(_index(session, language, value)) == ["secret"]
    session.prepare((value,), {Language.GO: SemanticBinding(language.parser, syntax)})
    assert _unused_field_names(_index(session, language, value)) == []


class _CountingConsumption(GoConsumedFields):
    """Count each type expansion the proof performs instead of repeating a shared one."""

    def __init__(
        self, index: SemanticIndex, visited: set[Expansion], evidence: "_CountingEvidence"
    ) -> None:
        super().__init__(index, visited)
        self.evidence = evidence

    def _expanded(self, scope: Scope, mode: Consumption) -> None:
        self.evidence.expansions += 1
        super()._expanded(scope, mode)


class _CountingEvidence(GoFieldEvidence):
    """Count the expansions one Go field-read proof performs."""

    def __init__(self) -> None:
        super().__init__()
        self.expansions = 0

    def _consumption(self, index: SemanticIndex, visited: set[Expansion]) -> GoConsumedFields:
        return _CountingConsumption(index, visited, self)


class _ExpansionCountingSyntax(GoSemanticSyntax):
    """Compose Go field evidence that counts the expansions it performs."""

    def __init__(self) -> None:
        self.sessions: list[_ExpansionCountingSyntax] = []
        self.evidence = _CountingEvidence()

    def for_session(self) -> "_ExpansionCountingSyntax":
        derived = _ExpansionCountingSyntax()
        self.sessions.append(derived)
        return derived

    @cached_property
    def _field_evidence(self) -> GoFieldEvidence:
        return self.evidence


class _ConsumptionCountingSyntax(GoSemanticSyntax):
    """Record how many reads each snapshot set contributes to the project union."""

    def __init__(self) -> None:
        self.contributions: list[int] = []

    def for_session(self) -> "_ConsumptionCountingSyntax":
        derived = _ConsumptionCountingSyntax()
        self.contributions = derived.contributions
        return derived

    def consumed_fields(self, index: SemanticIndex) -> frozenset[int]:
        reads = super().consumed_fields(index)
        self.contributions.append(len(reads))
        return reads


def _deep_equal_sources(count: int) -> tuple[Source, ...]:
    """Build one package whose snapshots each compare a distinct value structurally."""
    return tuple(
        Source(
            f"pkg/file{index}.go",
            (
                "package sample\n"
                'import "reflect"\n'
                f"type Value{index} struct {{ Read{index} string }}\n"
                f"func use{index}() {{ reflect.DeepEqual(Value{index}{{}}, Value{index}{{}}) }}\n"
            ).encode(),
            Language.GO,
        )
        for index in range(count)
    )


def _shared_type_sources(count: int) -> tuple[Source, ...]:
    """Build one package whose every snapshot serializes the same shared type."""
    shared = Source(
        "pkg/shared.go",
        (
            "package sample\ntype Shared struct {\nhidden string\n"
            + "".join(f"Field{index} string\n" for index in range(count))
            + "}\n"
        ).encode(),
        Language.GO,
    )
    return (shared,) + tuple(
        Source(
            f"pkg/file{index}.go",
            (
                "package sample\n"
                'import "encoding/json"\n'
                f"func use{index}() {{ json.Marshal(Shared{{}}) }}\n"
            ).encode(),
            Language.GO,
        )
        for index in range(count)
    )


@pytest.mark.parametrize("count", [16, 32, 64])
def test_consumed_field_contributions_stay_linear_in_the_snapshot_count(count: int) -> None:
    """Each snapshot set contributes its own reads instead of re-reporting the union."""
    syntax = _ConsumptionCountingSyntax()
    language = GoLanguage()
    sources = _deep_equal_sources(count)
    session = _session(sources, syntax, language)
    assert len(syntax.contributions) == count
    assert sum(syntax.contributions) == count
    assert _unused_field_names(_index(session, language, sources[0])) == []


@pytest.mark.parametrize("count", [16, 32, 64])
def test_one_shared_type_expands_once_for_the_whole_snapshot_set(count: int) -> None:
    """Snapshots that all serialize one type share its single expansion."""
    composed = _ExpansionCountingSyntax()
    language = GoLanguage()
    sources = _shared_type_sources(count)
    session = _session(sources, composed, language)
    derived = composed.sessions[0]
    assert _unused_field_names(_index(session, language, sources[0])) == ["hidden"]
    assert derived.evidence.expansions == 1


@pytest.mark.parametrize("count", [16, 32, 64])
def test_shared_type_contributions_stay_linear_in_the_snapshot_count(count: int) -> None:
    """One shared type's fields are contributed once, not once per consuming snapshot."""
    syntax = _ConsumptionCountingSyntax()
    language = GoLanguage()
    sources = _shared_type_sources(count)
    session = _session(sources, syntax, language)
    assert _unused_field_names(_index(session, language, sources[0])) == ["hidden"]
    assert len(syntax.contributions) == count + 1
    assert sum(syntax.contributions) == count


def test_repeated_evidence_contributes_the_same_reads() -> None:
    """Recomputing one prepared set's evidence keeps the same contributions."""
    syntax = _ConsumptionCountingSyntax()
    language = GoLanguage()
    sources = _shared_type_sources(16)
    session = _session(sources, syntax, language)
    project = ProjectUsage(tuple(_index(session, language, source) for source in sources))
    project.prepare()
    before = len(syntax.contributions)
    first = project.evidence()
    initial = syntax.contributions[before:]
    assert project.evidence() == first
    assert syntax.contributions[before + len(initial) :] == initial
