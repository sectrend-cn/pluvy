"""Directive candidate evidence is scanned once per file and isolated by context."""

from dataclasses import dataclass

import pytest
from tree_sitter import Node

from pluvy.analysis.analyzer import TypedAnalyzer
from pluvy.analysis.context import TreeContext
from pluvy.languages import comments
from pluvy.languages.comments import GrammarComments
from pluvy.languages.python import PythonLanguage
from pluvy.languages.python.syntax import PythonSuppressions
from pluvy.plugins.builtins import builtin_registry, tree_parser
from pluvy.plugins.bundles import BundleRegistry
from pluvy.plugins.profiles import AnalysisProfile
from pluvy.policy.models import CheckerOptions, Checkers, Policy
from pluvy.source import Language, Source
from pluvy.suppressions import CommentSuppressions, SuppressionRule

_COMBINED_SOURCE = (
    "// pluvy: ignore-next-line type.broad -- Reason.\n"
    "const input = JSON.stringify(payload);\n"
    "// pluvy: ignore-next-line missing.rule -- Reason.\n"
    "// pluvy: ignore-next-line type.broad -- Reason.\n"
    "const other = 1;\n"
)

_CUSTOM_SOURCE = "# pluvy: ignore-next-line type.suppression -- Reason.\n# noqa\nvalue = 1\n"


@dataclass(frozen=True)
class _SuppressionCase:
    language: Language
    path: str
    code: str
    enabled: tuple[tuple[str, int], ...]
    disabled: tuple[tuple[str, int], ...]
    marker: str | None = None


_TS_VALID = (
    "// pluvy: ignore-next-line type.broad -- Reason.\nconst input = JSON.stringify(payload);\n"
)

_SUPPRESSION_CASES: tuple[_SuppressionCase, ...] = (
    _SuppressionCase(
        Language.PYTHON,
        "a.py",
        "# pluvy: ignore-next-line type.annotation -- Reason.\nx: Any = 1\n",
        (),
        (),
    ),
    _SuppressionCase(
        Language.PYTHON,
        "a.py",
        "# pluvy: ignore-next-line type.annotation\nx: Any = 1\n",
        (("type.suppression", 1), ("type.annotation", 2)),
        (("type.annotation", 2),),
        "Invalid",
    ),
    _SuppressionCase(
        Language.PYTHON,
        "a.py",
        "# pluvy: ignore-next-line missing.rule -- Reason.\nx: Any = 1\n",
        (("type.suppression", 1), ("type.annotation", 2)),
        (("type.annotation", 2),),
        "Invalid",
    ),
    _SuppressionCase(
        Language.PYTHON,
        "a.py",
        "# pluvy: ignore-next-line type.suppression -- Reason.\nx: Any = 1\n",
        (("type.suppression", 1), ("type.annotation", 2)),
        (("type.annotation", 2),),
        "Invalid",
    ),
    _SuppressionCase(
        Language.PYTHON,
        "a.py",
        "# pluvy: ignore-next-line type.annotation -- Reason.\nx = 1\n",
        (("type.suppression", 1),),
        (),
        "Unused",
    ),
    _SuppressionCase(
        Language.TYPESCRIPT,
        "a.ts",
        _TS_VALID,
        (),
        (),
    ),
    _SuppressionCase(
        Language.TYPESCRIPT,
        "a.ts",
        "// pluvy: ignore-next-line type.broad\nconst input = JSON.stringify(payload);\n",
        (("type.suppression", 1), ("type.broad", 2)),
        (("type.broad", 2),),
        "Invalid",
    ),
    _SuppressionCase(
        Language.TYPESCRIPT,
        "a.ts",
        "// pluvy: ignore-next-line missing.rule -- Reason.\n"
        "const input = JSON.stringify(payload);\n",
        (("type.suppression", 1), ("type.broad", 2)),
        (("type.broad", 2),),
        "Invalid",
    ),
    _SuppressionCase(
        Language.TYPESCRIPT,
        "a.ts",
        "// pluvy: ignore-next-line type.suppression -- Reason.\n"
        "const input = JSON.stringify(payload);\n",
        (("type.suppression", 1), ("type.broad", 2)),
        (("type.broad", 2),),
        "Invalid",
    ),
    _SuppressionCase(
        Language.TYPESCRIPT,
        "a.ts",
        "// pluvy: ignore-next-line type.broad -- Reason.\nconst other = 1;\n",
        (("type.suppression", 1),),
        (),
        "Unused",
    ),
)


@dataclass(frozen=True)
class _ChangedCase:
    language: Language
    path: str
    code: str
    touched: frozenset[int]
    expected: tuple[tuple[str, int], ...]


_CHANGED_CASES: tuple[_ChangedCase, ...] = (
    _ChangedCase(
        Language.TYPESCRIPT,
        "a.ts",
        "// pluvy: ignore-next-line type.broad -- Reason.\n"
        "const input = JSON.stringify(payload) as Payload;\n",
        frozenset({1}),
        (("type.assertion", 2),),
    ),
    _ChangedCase(
        Language.TYPESCRIPT,
        "a.ts",
        "// pluvy: ignore-next-line type.broad -- Reason.\n"
        "const input = 1;\nexport const changed = 1;\n",
        frozenset({3}),
        (),
    ),
    _ChangedCase(
        Language.TYPESCRIPT,
        "a.ts",
        "// pluvy: ignore-next-line type.broad -- Reason.\nconst input = 1;\n",
        frozenset({2}),
        (("type.suppression", 1),),
    ),
    _ChangedCase(
        Language.TYPESCRIPT,
        "a.ts",
        "// pluvy: ignore-next-line missing.rule -- Reason.\n"
        "const input = JSON.stringify(payload);\nexport const other = 1;\n",
        frozenset({1}),
        (("type.suppression", 1), ("type.broad", 2)),
    ),
    _ChangedCase(
        Language.TYPESCRIPT,
        "a.ts",
        "// pluvy: ignore-next-line missing.rule -- Reason.\n"
        "const input = JSON.stringify(payload);\nexport const other = 1;\n",
        frozenset({3}),
        (),
    ),
    _ChangedCase(
        Language.PYTHON,
        "a.py",
        "# pluvy: ignore-next-line type.annotation -- Reason.\nx: Any = 1\n",
        frozenset({1}),
        (),
    ),
)


class _CandidateCalls:
    def __init__(self) -> None:
        self.seen: list[comments.DirectiveSyntax] = []

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        original = comments.DirectiveSyntax.candidates

        def counted(syntax: comments.DirectiveSyntax, context: TreeContext) -> tuple[Node, ...]:
            self.seen.append(syntax)
            return original(syntax, context)

        monkeypatch.setattr(comments.DirectiveSyntax, "candidates", counted)

    def total(self) -> int:
        return len(self.seen)

    def count_for(self, syntax: comments.DirectiveSyntax) -> int:
        return sum(1 for seen in self.seen if seen is syntax)


def _source(case: _SuppressionCase) -> Source:
    return Source(case.path, case.code.encode(), case.language)


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(case, id=f"{case.language.value}-{index}")
        for index, case in enumerate(_SUPPRESSION_CASES)
    ],
)
def test_enabled_suppression_scans_directives_once_per_file(
    monkeypatch: pytest.MonkeyPatch, case: _SuppressionCase
) -> None:
    tracker = _CandidateCalls()
    tracker.install(monkeypatch)
    findings = builtin_registry().analyze(_source(case), Policy())
    assert tuple((finding.rule, finding.line) for finding in findings) == case.enabled
    if case.marker is not None:
        assert case.marker in findings[0].message
    assert tracker.total() == 1


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(case, id=f"{case.language.value}-{index}")
        for index, case in enumerate(_SUPPRESSION_CASES)
    ],
)
def test_disabled_suppression_still_scans_once_and_filters_findings(
    monkeypatch: pytest.MonkeyPatch, case: _SuppressionCase
) -> None:
    tracker = _CandidateCalls()
    tracker.install(monkeypatch)
    policy = Policy(checkers=Checkers(type_suppression=CheckerOptions(enabled=False)))
    findings = builtin_registry().analyze(_source(case), policy)
    assert tuple((finding.rule, finding.line) for finding in findings) == case.disabled
    assert tracker.total() == 1


def test_multiple_directives_in_one_file_scan_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracker = _CandidateCalls()
    tracker.install(monkeypatch)
    source = Source("many.ts", _COMBINED_SOURCE.encode(), Language.TYPESCRIPT)
    findings = builtin_registry().analyze(source, Policy())
    assert {finding.line for finding in findings} == {3, 4}
    assert all(finding.rule == "type.suppression" for finding in findings)
    assert tracker.total() == 1


def test_independent_contexts_scan_once_each(monkeypatch: pytest.MonkeyPatch) -> None:
    tracker = _CandidateCalls()
    tracker.install(monkeypatch)
    registry = builtin_registry()
    first = Source("first.ts", _TS_VALID.encode(), Language.TYPESCRIPT)
    second = Source("second.ts", _TS_VALID.encode(), Language.TYPESCRIPT)
    assert registry.analyze(first, Policy()) == ()
    assert tracker.total() == 1
    assert registry.analyze(second, Policy()) == ()
    assert tracker.total() == 2


def test_analysis_session_scans_each_file_once(monkeypatch: pytest.MonkeyPatch) -> None:
    tracker = _CandidateCalls()
    tracker.install(monkeypatch)
    registry = builtin_registry()
    sources = (
        Source("first.ts", _TS_VALID.encode(), Language.TYPESCRIPT),
        Source("second.ts", _TS_VALID.encode(), Language.TYPESCRIPT),
    )
    assert registry.analyze_sources(sources, Policy()) == ()
    assert tracker.total() == 2


def _custom_analyzer(
    directives: comments.DirectiveSyntax, rule_directives: comments.DirectiveSyntax
) -> TypedAnalyzer:
    plugin = PythonLanguage()
    bundles = BundleRegistry()
    bundles.register(SuppressionRule(GrammarComments(), directives=rule_directives))
    return TypedAnalyzer(
        "test.suppression_evidence",
        plugin.definition,
        plugin.parser,
        bundles,
        AnalysisProfile(("type.suppression",)),
        directives=directives,
    )


def test_distinct_directive_syntax_instances_are_isolated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracker = _CandidateCalls()
    tracker.install(monkeypatch)
    first = comments.DirectiveSyntax(frozenset({"comment"}), "#")
    second = comments.DirectiveSyntax(frozenset({"comment"}), "#")
    assert first == second and first is not second
    source = Source("custom.py", _CUSTOM_SOURCE.encode(), Language.PYTHON)
    separate = _custom_analyzer(first, second).analyze(source, Policy())
    assert tracker.count_for(first) == 1
    assert tracker.count_for(second) == 1
    tracker.seen.clear()
    shared = _custom_analyzer(first, first).analyze(source, Policy())
    assert tracker.count_for(first) == 1
    assert tracker.count_for(second) == 0
    assert shared == separate
    assert any(finding.rule == "type.suppression" for finding in shared)


def test_suppression_rule_without_directives_falls_back_to_comments() -> None:
    source = Source("sample.py", b"# noqa\nvalue = 1\n", Language.PYTHON)
    context = tree_parser(Language.PYTHON).parse(source, Policy())
    findings = SuppressionRule(PythonSuppressions()).check(context)
    assert [
        (finding.rule, finding.line, finding.column, finding.message) for finding in findings
    ] == [("type.suppression", 1, 1, "Fix the contract; do not suppress a checker diagnostic")]


def test_unprepared_context_runs_rule_and_parser_independently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracker = _CandidateCalls()
    tracker.install(monkeypatch)
    syntax = comments.DirectiveSyntax(frozenset({"comment"}), "#")
    source = Source(
        "sample.py",
        b"# pluvy: ignore-next-line type.broad -- Reason.\n# noqa\nvalue = 1\n",
        Language.PYTHON,
    )
    context = tree_parser(Language.PYTHON).parse(source, Policy())
    rule_findings = SuppressionRule(GrammarComments(), directives=syntax).check(context)
    parsed = CommentSuppressions(syntax, ("type.broad",)).parse(context)
    assert tracker.count_for(syntax) == 2
    assert [(finding.rule, finding.line, finding.message) for finding in rule_findings] == [
        ("type.suppression", 2, "Fix the contract; do not suppress a checker diagnostic")
    ]
    assert [
        (directive.path, directive.line, directive.column, directive.rule, directive.reason)
        for directive in parsed.directives
    ] == [("sample.py", 1, 1, "type.broad", "Reason.")]
    assert parsed.errors == ()


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(case, id=f"{case.language.value}-{index}")
        for index, case in enumerate(_CHANGED_CASES)
    ],
)
def test_changed_lines_preserve_suppression_filtering(case: _ChangedCase) -> None:
    source = Source(case.path, case.code.encode(), case.language, case.touched)
    findings = builtin_registry().analyze(source, Policy())
    assert tuple((finding.rule, finding.line) for finding in findings) == case.expected
