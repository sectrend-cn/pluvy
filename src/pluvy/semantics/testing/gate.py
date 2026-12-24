"""Run-level deletion gate comparing baseline test evidence with changed sources."""

from collections import Counter
from dataclasses import dataclass
from typing import ClassVar, Literal, Self

from pluvy.analysis.context import TreeContext
from pluvy.analysis.contracts import ContextParser
from pluvy.analysis.session import AnalysisSession
from pluvy.diagnostics import AnalysisError, Finding, SyntaxFailure
from pluvy.policy.models import Policy
from pluvy.policy.paths import matches
from pluvy.semantics.testing.contracts import (
    BaselineParsing,
    TestBinding,
    TestDeclaration,
    TestSyntax,
)
from pluvy.semantics.testing.options import DELETION, TEST_DELETION
from pluvy.source import Source

_MAX_NAMES = 5
_UNAVAILABLE_COUNTS = (
    "Deleted test file; baseline test counts are unavailable because the baseline "
    "syntax could not be parsed cleanly. Restore the tests or narrow "
    "test.deletion.paths if the deletion is intentional."
)


@dataclass(frozen=True)
class _TestCounts:
    """Own one snapshot's declaration multiset and per-name assertion sites."""

    names: Counter[str]
    assertions: dict[str, tuple[frozenset[int], ...]]
    assertion_count: int

    @classmethod
    def from_declarations(
        cls, syntax: TestSyntax, declarations: tuple[TestDeclaration, ...]
    ) -> Self:
        """Collect declaration names and assertion sites from one parsed snapshot."""
        sites_by_name: dict[str, list[frozenset[int]]] = {}
        assertion_count = 0
        for declaration in declarations:
            assertions = syntax.assertions(declaration.node)
            assertion_count += len(assertions)
            sites = frozenset(assertion.node.id for assertion in assertions)
            sites_by_name.setdefault(declaration.name, []).append(sites)
        ordered = {name: tuple(sorted(values, key=len)) for name, values in sites_by_name.items()}
        return cls(
            names=Counter(declaration.name for declaration in declarations),
            assertions=ordered,
            assertion_count=assertion_count,
        )

    def moved_assertions(self, moved: Counter[str]) -> int:
        """Attribute moved baseline assertion sites to every collecting declaration."""
        left = frozenset(
            site
            for name, count in moved.items()
            for sites in self.assertions[name][:count]
            for site in sites
        )
        return sum(
            len(sites & left) for declarations in self.assertions.values() for sites in declarations
        )


@dataclass(frozen=True)
class _PairedErosion:
    """Own erosion facts for one baseline/current path pair."""

    before: _TestCounts
    after: _TestCounts

    def arrivals(self) -> Counter[str]:
        """Return declaration instances newly arriving at this path."""
        return self.after.names - self.before.names

    def removed(self) -> Counter[str]:
        """Return declaration instances disappearing from this path."""
        return self.before.names - self.after.names

    def resolve(
        self, moved: Counter[str], removed_assertions: int, threshold: int
    ) -> tuple[tuple[str, ...], int] | None:
        """Apply allocated moves and the configured assertion threshold."""
        removed = tuple(sorted((self.removed() - moved).elements()))
        if not removed and removed_assertions <= threshold:
            return None
        return removed, removed_assertions


@dataclass(frozen=True)
class _ChangeEvidence:
    """Hold one parse pass and the net arrivals available to the whole change."""

    paired: dict[str, _PairedErosion | None]
    arrivals: Counter[str]


@dataclass(frozen=True)
class TestDeletionGate:
    """Report deleted tests, assertion erosion and changed snapshot paths."""

    bindings: BaselineParsing
    session: AnalysisSession | None = None
    rule_ids: ClassVar[tuple[str, ...]] = TEST_DELETION.rule_ids

    def candidates(
        self, current: tuple[Source, ...], changed: tuple[str, ...], policy: Policy
    ) -> tuple[Source, ...]:
        """Select current changed test files whose baseline is worth reading."""
        changed_paths = frozenset(changed)
        paths = policy.checkers.test_deletion.paths
        return tuple(
            source
            for source in current
            if source.path in changed_paths
            and matches(source.path, paths)
            and self.bindings.binding_for(source.language) is not None
        )

    def evaluate(
        self,
        deleted: tuple[Source, ...],
        baselines: tuple[Source, ...],
        current: tuple[Source, ...],
        changed: tuple[str, ...],
        policy: Policy,
    ) -> tuple[Finding, ...]:
        """Evaluate every deletion signal unless the whole checker is disabled."""
        disabled = policy.checkers.disabled_rules()
        if all(rule in disabled for rule in self.rule_ids):
            return ()
        combined = (
            *self._deleted_findings(deleted, policy),
            *self._erosion_findings(baselines, current, changed, policy),
            *self._snapshot_findings(changed, policy),
        )
        findings = {_finding_key(finding): finding for finding in combined}
        return tuple(sorted(findings.values(), key=_finding_key))

    def _deleted_findings(self, deleted: tuple[Source, ...], policy: Policy) -> tuple[Finding, ...]:
        paths = policy.checkers.test_deletion.paths
        seen: set[str] = set()
        findings: list[Finding] = []
        for source in deleted:
            if source.path in seen or not matches(source.path, paths):
                continue
            seen.add(source.path)
            binding = self.bindings.binding_for(source.language)
            if binding is None:
                findings.append(_unavailable_finding(source))
                continue
            findings.append(
                _file_finding(source.path, "error", self._deleted_message(binding, source, policy))
            )
        return tuple(findings)

    def _deleted_message(self, binding: TestBinding, source: Source, policy: Policy) -> str:
        counts = self._baseline_counts(source, binding, policy)
        if counts is None:
            return _UNAVAILABLE_COUNTS
        declarations, assertions = counts
        return (
            f"Deleted test file whose baseline contained {declarations} test declaration(s) "
            f"and {assertions} assertion(s). Restore the tests or narrow "
            "test.deletion.paths if the deletion is intentional."
        )

    def _baseline_counts(
        self, source: Source, binding: TestBinding, policy: Policy
    ) -> tuple[int, int] | None:
        try:
            context = self._parse(source, binding.parser, policy)
        except SyntaxFailure:
            return None
        if context.root.has_error:
            return None
        try:
            return _counts(binding.syntax, context)
        except AnalysisError:
            raise
        except Exception as error:
            raise AnalysisError(f"Test syntax failed for {source.path}: {error}") from error

    def _erosion_findings(
        self,
        baselines: tuple[Source, ...],
        current: tuple[Source, ...],
        changed: tuple[str, ...],
        policy: Policy,
    ) -> tuple[Finding, ...]:
        seen: set[str] = set()
        findings: list[Finding] = []
        for source in self._unavailable_targets(baselines, current, changed, policy):
            seen.add(source.path)
            findings.append(_unavailable_finding(source))
        evidence = self._change_evidence(baselines, current, changed, policy)
        findings.extend(self._paired_erosion_findings(baselines, evidence, seen, policy))
        return tuple(findings)

    def _change_evidence(
        self,
        baselines: tuple[Source, ...],
        current: tuple[Source, ...],
        changed: tuple[str, ...],
        policy: Policy,
    ) -> _ChangeEvidence:
        """Parse one snapshot pass and aggregate net new declaration names."""
        paths = policy.checkers.test_deletion.paths
        baseline_by_path: dict[str, Source] = {}
        for baseline in baselines:
            if matches(baseline.path, paths):
                baseline_by_path.setdefault(baseline.path, baseline)
        current_by_path = {source.path: source for source in current}
        candidate_by_path = {
            source.path: source for source in self.candidates(current, changed, policy)
        }
        paired, arrivals = self._paired_evidence(
            baseline_by_path, current_by_path, frozenset(candidate_by_path), policy
        )
        arrivals.update(self._candidate_arrivals(tuple(candidate_by_path.values()), paired, policy))
        return _ChangeEvidence(paired=paired, arrivals=arrivals)

    def _paired_evidence(
        self,
        baseline_by_path: dict[str, Source],
        current_by_path: dict[str, Source],
        candidate_paths: frozenset[str],
        policy: Policy,
    ) -> tuple[dict[str, _PairedErosion | None], Counter[str]]:
        """Pair matching baseline and current paths and collect their arrivals."""
        paired: dict[str, _PairedErosion | None] = {}
        arrivals: Counter[str] = Counter()
        for path in sorted(baseline_by_path):
            baseline = baseline_by_path[path]
            target = current_by_path.get(path)
            if target is None or target.language != baseline.language:
                continue
            binding = self.bindings.binding_for(baseline.language)
            if binding is None:
                continue
            pair = self._paired_signal(baseline, target, binding, policy)
            paired[path] = pair
            if pair is not None and path in candidate_paths:
                arrivals.update(pair.arrivals())
        return paired, arrivals

    def _candidate_arrivals(
        self,
        candidates: tuple[Source, ...],
        paired: dict[str, _PairedErosion | None],
        policy: Policy,
    ) -> Counter[str]:
        """Parse unpaired candidate snapshots and collect their net new names."""
        arrivals: Counter[str] = Counter()
        for source in sorted(candidates, key=lambda candidate: candidate.path):
            if source.path in paired:
                continue
            binding = self.bindings.binding_for(source.language)
            if binding is None:
                continue
            names = self._current_names(source, binding, policy)
            if names is not None:
                arrivals.update(names)
        return arrivals

    def _current_names(
        self, target: Source, binding: TestBinding, policy: Policy
    ) -> Counter[str] | None:
        """Read declaration names from one new candidate snapshot."""
        try:
            context = self._after_context(target, binding, policy)
            declarations = binding.syntax.declarations(context.root)
        except SyntaxFailure:
            return None
        except AnalysisError:
            raise
        except Exception as error:
            raise AnalysisError(f"Test syntax failed for {target.path}: {error}") from error
        return Counter(declaration.name for declaration in declarations)

    def _paired_erosion_findings(
        self,
        baselines: tuple[Source, ...],
        evidence: _ChangeEvidence,
        seen: set[str],
        policy: Policy,
    ) -> tuple[Finding, ...]:
        """Allocate shared arrivals and report erosion in baseline path order."""
        paths = policy.checkers.test_deletion.paths
        threshold = policy.checkers.test_deletion.removed_assertions
        remaining = evidence.arrivals.copy()
        findings: list[Finding] = []
        for baseline in sorted(baselines, key=lambda source: source.path):
            if baseline.path in seen or not matches(baseline.path, paths):
                continue
            seen.add(baseline.path)
            pair = evidence.paired.get(baseline.path)
            if pair is None:
                continue
            moved = pair.removed() & remaining
            remaining -= moved
            removed_assertions = (
                pair.before.assertion_count
                - pair.before.moved_assertions(moved)
                - pair.after.assertion_count
            )
            signal = pair.resolve(moved, removed_assertions, threshold)
            if signal is not None:
                findings.append(
                    _file_finding(baseline.path, "error", self._erosion_message(*signal))
                )
        return tuple(findings)

    def _paired_signal(
        self,
        baseline: Source,
        target: Source,
        binding: TestBinding,
        policy: Policy,
    ) -> _PairedErosion | None:
        try:
            before = self._parse(baseline, binding.parser, policy)
            after = self._after_context(target, binding, policy)
        except SyntaxFailure:
            return None
        try:
            return self._erosion_signal(binding.syntax, before, after)
        except AnalysisError:
            raise
        except Exception as error:
            raise AnalysisError(f"Test syntax failed for {baseline.path}: {error}") from error

    def _unavailable_targets(
        self,
        baselines: tuple[Source, ...],
        current: tuple[Source, ...],
        changed: tuple[str, ...],
        policy: Policy,
    ) -> tuple[Source, ...]:
        """Select current targets revised or paired with a baseline without a binding."""
        paths = policy.checkers.test_deletion.paths
        changed_paths = frozenset(changed)
        baseline_languages = {source.path: source.language for source in baselines}
        targets: list[Source] = []
        seen: set[str] = set()
        for source in current:
            if source.path in seen or not matches(source.path, paths):
                continue
            paired = baseline_languages.get(source.path) == source.language
            if source.path not in changed_paths and not paired:
                continue
            seen.add(source.path)
            if self.bindings.binding_for(source.language) is None:
                targets.append(source)
        return tuple(targets)

    def _after_context(self, target: Source, binding: TestBinding, policy: Policy) -> TreeContext:
        """Parse the current snapshot through the shared session when available."""
        if self.session is not None:
            return self.session.context(target, binding.parser)
        return self._parse(target, binding.parser, policy)

    def _parse(self, source: Source, parser: ContextParser, policy: Policy) -> TreeContext:
        try:
            return parser.parse(source, policy)
        except AnalysisError:
            raise
        except Exception as error:
            raise AnalysisError(f"Parser failed for {source.path}: {error}") from error

    def _erosion_signal(
        self, syntax: TestSyntax, before: TreeContext, after: TreeContext
    ) -> _PairedErosion:
        """Build paired erosion evidence from two parsed snapshots."""
        before_declarations = syntax.declarations(before.root)
        after_declarations = syntax.declarations(after.root)
        return _PairedErosion(
            before=_TestCounts.from_declarations(syntax, before_declarations),
            after=_TestCounts.from_declarations(syntax, after_declarations),
        )

    def _erosion_message(self, removed: tuple[str, ...], removed_assertions: int) -> str:
        parts: list[str] = []
        if removed:
            parts.append(f"Removed test declarations: {_names(removed)}")
        if removed_assertions > 0:
            parts.append(f"Assertion count fell by {removed_assertions}")
        elif removed_assertions == 0:
            parts.append("Assertion count was unchanged")
        else:
            parts.append(f"Assertion count rose by {-removed_assertions}")
        detail = "; ".join(parts)
        return (
            f"{detail}. Restore the removed tests or narrow test.deletion.paths if the "
            "reduction is intentional."
        )

    def _snapshot_findings(self, changed: tuple[str, ...], policy: Policy) -> tuple[Finding, ...]:
        snapshot_paths = policy.checkers.test_deletion.snapshot_paths
        return tuple(
            _file_finding(
                path,
                "warning",
                "Snapshot file changed; verify the recorded output deliberately. If this "
                "path is not a snapshot store, tighten test.deletion.snapshot_paths.",
            )
            for path in dict.fromkeys(changed)
            if matches(path, snapshot_paths)
        )


def _counts(syntax: TestSyntax, context: TreeContext) -> tuple[int, int]:
    declarations = syntax.declarations(context.root)
    assertions = sum(len(syntax.assertions(declaration.node)) for declaration in declarations)
    return len(declarations), assertions


def _names(removed: tuple[str, ...]) -> str:
    shown = ", ".join(repr(name) for name in removed[:_MAX_NAMES])
    if len(removed) > _MAX_NAMES:
        return f"{shown} and {len(removed) - _MAX_NAMES} more"
    return shown


def _file_finding(path: str, severity: Literal["error", "warning"], message: str) -> Finding:
    return Finding(
        path=path,
        line=1,
        column=1,
        rule=DELETION,
        message=message,
        severity=severity,
        scope="file",
    )


def _finding_key(finding: Finding) -> tuple[str, int, int, str, str]:
    return finding.path, finding.line, finding.column, finding.rule, finding.message


def _unavailable_finding(source: Source) -> Finding:
    return _file_finding(
        source.path,
        "error",
        (
            f"Test deletion analysis is unavailable for language '{source.language.value}': "
            "no TestBinding is registered. Register a TestBinding or narrow "
            "test.deletion.paths."
        ),
    )
