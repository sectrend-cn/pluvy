"""Warn about policy patterns that select no repository source files."""

from dataclasses import dataclass

from pluvy.architecture.options import IMPORTS, OBJECT_MODEL, OWNERSHIP, STRUCTURE
from pluvy.diagnostics import Finding
from pluvy.policy.models import Policy
from pluvy.policy.paths import matches
from pluvy.semantics.options import BOUNDARY

_INCLUDE_RULE = "policy.include"

POLICY_WARNING_RULES: frozenset[str] = frozenset(
    {_INCLUDE_RULE, IMPORTS.name, STRUCTURE.name, OBJECT_MODEL.name, OWNERSHIP.name}
)


@dataclass(frozen=True)
class _ValidationScope:
    """Bind the policy location and path sets used to detect dead patterns."""

    policy_path: str
    selected: tuple[str, ...]


def pattern_warnings(
    policy: Policy,
    policy_path: str,
    selected: tuple[str, ...],
) -> tuple[Finding, ...]:
    """Report configured patterns that select no repository source files."""
    scope = _ValidationScope(policy_path, selected)
    disabled = policy.checkers.disabled_rules()
    findings = [
        *_include_warnings(policy, scope),
        *_boundary_warnings(policy, scope),
        *_structure_warnings(policy, scope),
        *_object_model_warnings(policy, scope),
        *_owner_warnings(policy, scope),
    ]
    return tuple(finding for finding in findings if finding.rule not in disabled)


def configured_module_warnings(
    policy: Policy,
    policy_path: str,
    matched_modules: frozenset[str],
) -> tuple[Finding, ...]:
    """Report configured third-party modules that no selected source import matches."""
    scope = _ValidationScope(policy_path, ())
    disabled = policy.checkers.disabled_rules()
    findings = [
        _warning(
            scope,
            BOUNDARY.name,
            f"third-party module {module!r} matches no selected source imports",
        )
        for module in policy.third_party_modules
        if module not in matched_modules
    ]
    return tuple(finding for finding in findings if finding.rule not in disabled)


def _unmatched(patterns: tuple[str, ...], paths: tuple[str, ...]) -> tuple[str, ...]:
    """Return the patterns that match none of the supplied repository paths."""
    return tuple(
        pattern for pattern in patterns if not any(matches(path, (pattern,)) for path in paths)
    )


def _warning(scope: _ValidationScope, rule: str, message: str) -> Finding:
    """Anchor one warning at the start of the policy document."""
    return Finding(
        path=scope.policy_path,
        line=1,
        column=1,
        rule=rule,
        message=message,
        severity="warning",
        scope="file",
    )


def _include_warnings(policy: Policy, scope: _ValidationScope) -> tuple[Finding, ...]:
    """Report include patterns that match no selected source file."""
    return tuple(
        _warning(
            scope,
            _INCLUDE_RULE,
            f"include pattern {pattern!r} matches no selected source files",
        )
        for pattern in _unmatched(policy.include, scope.selected)
    )


def _boundary_warnings(policy: Policy, scope: _ValidationScope) -> tuple[Finding, ...]:
    """Report import boundary source patterns that match no selected file."""
    findings: list[Finding] = []
    for boundary in policy.checkers.architecture_import.boundaries:
        for pattern in _unmatched(boundary.sources, scope.selected):
            findings.append(
                _warning(
                    scope,
                    IMPORTS.name,
                    f"boundary {boundary.name!r} source pattern {pattern!r} "
                    "matches no selected source files",
                )
            )
    return tuple(findings)


def _structure_warnings(policy: Policy, scope: _ValidationScope) -> tuple[Finding, ...]:
    """Report structure placement path patterns that match no selected file."""
    findings: list[Finding] = []
    for placement in policy.checkers.architecture_structure.placements:
        for pattern in _unmatched(placement.paths, scope.selected):
            findings.append(
                _warning(
                    scope,
                    STRUCTURE.name,
                    f"placement {placement.name!r} path pattern {pattern!r} "
                    "matches no selected source files",
                )
            )
    return tuple(findings)


def _object_model_warnings(policy: Policy, scope: _ValidationScope) -> tuple[Finding, ...]:
    """Report object-model path patterns that match no selected file."""
    patterns = policy.checkers.architecture_object_model.paths
    return tuple(
        _warning(
            scope,
            OBJECT_MODEL.name,
            f"object model path pattern {pattern!r} matches no selected source files",
        )
        for pattern in _unmatched(patterns, scope.selected)
    )


def _owner_warnings(policy: Policy, scope: _ValidationScope) -> tuple[Finding, ...]:
    """Report owner path patterns that match no selected file."""
    findings: list[Finding] = []
    for owner in policy.checkers.architecture_owner.owners:
        for pattern in _unmatched(owner.paths, scope.selected):
            findings.append(
                _warning(
                    scope,
                    OWNERSHIP.name,
                    f"owner {owner.name!r} path pattern {pattern!r} "
                    "matches no selected source files",
                )
            )
    return tuple(findings)
