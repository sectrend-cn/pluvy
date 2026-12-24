"""Run-level deletion gate comparing baseline test evidence with changed sources."""

from collections import Counter
from dataclasses import dataclass
from typing import ClassVar, Literal

from pluvy.analysis.context import TreeContext
from pluvy.analysis.contracts import ContextParser
from pluvy.analysis.session import AnalysisSession
from pluvy.diagnostics import AnalysisError, Finding, SyntaxFailure
from pluvy.policy.models import Policy
from pluvy.policy.paths import matches
from pluvy.semantics.testing.contracts import BaselineParsing, TestBinding, TestSyntax
from pluvy.semantics.testing.options import DELETION, TEST_DELETION
from pluvy.source import Source

_MAX_NAMES = 5
_UNAVAILABLE_COUNTS = (
    "Deleted test file; baseline test counts are unavailable because the baseline "
    "syntax could not be parsed cleanly. Restore the tests or narrow "
    "test.deletion.paths if the deletion is intentional."
)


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
        current_by_path = {source.path: source for source in current}
        seen: set[str] = set()
        findings: list[Finding] = []
        for source in self._unavailable_targets(baselines, current, changed, policy):
            seen.add(source.path)
            findings.append(_unavailable_finding(source))
        findings.extend(self._paired_erosion_findings(baselines, current_by_path, seen, policy))
        return tuple(findings)

    def _paired_erosion_findings(
        self,
        baselines: tuple[Source, ...],
        current_by_path: dict[str, Source],
        seen: set[str],
        policy: Policy,
    ) -> tuple[Finding, ...]:
        """Compare paired baseline and current snapshots through registered bindings."""
        paths = policy.checkers.test_deletion.paths
        findings: list[Finding] = []
        for baseline in baselines:
            if baseline.path in seen or not matches(baseline.path, paths):
                continue
            seen.add(baseline.path)
            target = current_by_path.get(baseline.path)
            if target is None or target.language != baseline.language:
                continue
            binding = self.bindings.binding_for(baseline.language)
            if binding is None:
                continue
            signal = self._paired_signal(baseline, target, binding, policy)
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
    ) -> tuple[tuple[str, ...], int] | None:
        try:
            before = self._parse(baseline, binding.parser, policy)
            after = self._after_context(target, binding, policy)
        except SyntaxFailure:
            return None
        try:
            return self._erosion_signal(binding.syntax, before, after, policy)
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
        self, syntax: TestSyntax, before: TreeContext, after: TreeContext, policy: Policy
    ) -> tuple[tuple[str, ...], int] | None:
        before_declarations = syntax.declarations(before.root)
        after_declarations = syntax.declarations(after.root)
        removed = tuple(
            sorted(
                (
                    Counter(declaration.name for declaration in before_declarations)
                    - Counter(declaration.name for declaration in after_declarations)
                ).elements()
            )
        )
        before_assertions = sum(
            len(syntax.assertions(declaration.node)) for declaration in before_declarations
        )
        after_assertions = sum(
            len(syntax.assertions(declaration.node)) for declaration in after_declarations
        )
        removed_assertions = before_assertions - after_assertions
        if not removed and removed_assertions <= policy.checkers.test_deletion.removed_assertions:
            return None
        return removed, removed_assertions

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
