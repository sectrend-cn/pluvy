"""Warn about policy patterns that select no repository source files."""

from dataclasses import dataclass

from pluvy.architecture.options import IMPORTS, OBJECT_MODEL, OWNERSHIP, STRUCTURE
from pluvy.diagnostics import Finding
from pluvy.external_semantics.capabilities import (
    ConsumerCapability,
    ExternalSemanticCapabilityMap,
)
from pluvy.external_semantics.declarations import (
    AnnotationSuppression,
    AssertionApi,
    CommentSuppression,
    DecoderApi,
    EncoderApi,
    ErasedType,
    ExpectationApi,
    ExternalDeclaration,
    FieldConsumer,
    MemberEncoder,
    RaisesApi,
    SiblingMethodReference,
    TestAnnotation,
    TestAttribute,
    TestCallDeclaration,
    TestDecoratorExclusion,
    TypeAssertionApi,
    TypeParameterFactory,
)
from pluvy.external_semantics.selection import DeclarationKey
from pluvy.policy.models import Policy
from pluvy.policy.paths import matches
from pluvy.semantics.options import BOUNDARY
from pluvy.source import Language

_INCLUDE_RULE = "policy.include"
_EXTERNAL_SEMANTICS_RULE = "policy.external_semantics"
_TEST_DELETION: frozenset[ConsumerCapability] = frozenset({"test.deletion"})

POLICY_WARNING_RULES: frozenset[str] = frozenset(
    {
        _INCLUDE_RULE,
        _EXTERNAL_SEMANTICS_RULE,
        IMPORTS.name,
        STRUCTURE.name,
        OBJECT_MODEL.name,
        OWNERSHIP.name,
    }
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


def external_semantics_warnings(
    policy: Policy,
    matched: frozenset[DeclarationKey],
    capabilities: ExternalSemanticCapabilityMap | None = None,
) -> tuple[Finding, ...]:
    """Report project-owned external semantic declarations no source syntax matches."""
    findings: list[Finding] = []
    disabled = policy.checkers.disabled_rules()
    for configured in policy.external_semantics.profiles:
        origin = configured.origin
        if origin is None:
            continue
        for index, declaration in enumerate(configured.profile.declarations):
            key: DeclarationKey = (origin, configured.profile.id, index)
            if key in matched:
                continue
            if capabilities is not None and not _live_consumers(
                configured.profile.languages, declaration, capabilities, disabled
            ):
                continue
            identity = _declaration_identity(declaration)
            findings.append(
                Finding(
                    path=origin,
                    line=1,
                    column=1,
                    rule=_EXTERNAL_SEMANTICS_RULE,
                    message=(
                        f"external semantic declaration {declaration.kind} {identity!r} "
                        f"in profile {configured.profile.id!r} matches no selected source syntax"
                    ),
                    severity="warning",
                    scope="file",
                )
            )
    return tuple(finding for finding in findings if finding.rule not in disabled)


def _live_consumers(
    languages: tuple[str, ...],
    declaration: ExternalDeclaration,
    capabilities: ExternalSemanticCapabilityMap,
    disabled: frozenset[str],
) -> frozenset[ConsumerCapability]:
    active = frozenset(
        consumer
        for language_id in languages
        for consumer in _language_consumers(language_id, declaration, capabilities)
    )
    enabled = frozenset(consumer for consumer in active if consumer not in disabled)
    return enabled - _TEST_DELETION


def _language_consumers(
    language_id: str,
    declaration: ExternalDeclaration,
    capabilities: ExternalSemanticCapabilityMap,
) -> frozenset[ConsumerCapability]:
    language_capabilities = capabilities.get(Language(language_id))
    if language_capabilities is None:
        return frozenset()
    return language_capabilities.consumers_for(declaration)


def _declaration_identity(declaration: ExternalDeclaration) -> str:
    """Return the primary spelling that identifies one declaration in warnings."""
    match declaration:
        case SiblingMethodReference() | TestAnnotation() | AnnotationSuppression():
            return declaration.annotation
        case (
            FieldConsumer()
            | EncoderApi()
            | DecoderApi()
            | TypeParameterFactory()
            | TypeAssertionApi()
            | TestCallDeclaration()
            | RaisesApi()
        ):
            return declaration.call
        case MemberEncoder():
            return declaration.member_name
        case ErasedType():
            return declaration.name
        case TestDecoratorExclusion():
            return declaration.decorator
        case TestAttribute():
            return declaration.path
        case AssertionApi():
            return declaration.owner
        case ExpectationApi():
            return declaration.factory
        case CommentSuppression():
            return declaration.marker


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
