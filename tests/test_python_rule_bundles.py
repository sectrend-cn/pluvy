"""Verify Python rule bundle ownership, pure-syntax signatures and liveness evidence."""

import pytest

from pluvy.analysis.context import TreeContext
from pluvy.analysis.requirements import RuleRequirements
from pluvy.analysis.session import AnalysisSession
from pluvy.diagnostics import Finding
from pluvy.engine import registry
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    EncoderApi,
    ErasedType,
    ExternalDeclaration,
    ExternalProfile,
    ExternalSemanticsOptions,
)
from pluvy.external_semantics.selection import DeclarationKey
from pluvy.languages.python.encoding import PythonEncodingSyntax
from pluvy.languages.python.rules import (
    PythonAnnotationRule,
    PythonBroadTypeRule,
    PythonImportRule,
    PythonSignatureRule,
)
from pluvy.plugins.builtins import builtin_analyzers, tree_parser
from pluvy.plugins.bundles import BundleRegistry
from pluvy.policy.contracts import CheckerOptions
from pluvy.policy.models import Checkers, Policy
from pluvy.policy.type_options import ANNOTATION, ASSERTION, SIGNATURE, WILDCARD
from pluvy.semantics.encoding import EncodingRule
from pluvy.semantics.encoding_options import BROAD_TYPE, BroadTypeOptions
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import SemanticSyntax
from pluvy.semantics.projection.options import GuardedProjectionOptions
from pluvy.source import Language, Source

_ORIGIN = "external_semantics/custom.json"


def _configured(
    identifier: str,
    declarations: tuple[ExternalDeclaration, ...],
) -> ConfiguredExternalProfile:
    return ConfiguredExternalProfile(
        profile=ExternalProfile(
            schema_version=1,
            id=identifier,
            languages=("python",),
            declarations=declarations,
        ),
        origin=_ORIGIN,
    )


def _analyze(
    code: str,
    policy: Policy,
) -> tuple[tuple[Finding, ...], frozenset[DeclarationKey]]:
    source = Source("Use.py", code.encode(), Language.PYTHON)
    session = AnalysisSession(policy)
    findings = registry().analyze_sources((source,), policy, session=session)
    return findings, session.external_semantic_usage.matched()


def _signature_only_policy() -> Policy:
    disabled = CheckerOptions(enabled=False)
    return Policy(
        checkers=Checkers(
            type_annotation=disabled,
            type_assertion=disabled,
            type_broad=BroadTypeOptions(enabled=False),
            type_suppression=disabled,
            type_boundary=disabled,
            unused_parameter=disabled,
            unused_function=disabled,
            unused_field=disabled,
            unused_return=disabled,
            guarded_projection=GuardedProjectionOptions(enabled=False),
        )
    )


@pytest.mark.parametrize(
    ("rule", "name", "rule_ids", "requirements"),
    [
        pytest.param(
            PythonAnnotationRule(),
            "builtin.annotation.python",
            ("type.annotation",),
            RuleRequirements(semantic_evidence=True),
            id="annotation",
        ),
        pytest.param(
            PythonSignatureRule(),
            "builtin.signature.python",
            ("type.signature",),
            RuleRequirements(),
            id="signature",
        ),
        pytest.param(
            PythonBroadTypeRule(EncodingRule(PythonEncodingSyntax())),
            "builtin.types.python",
            ("type.assertion", "type.broad"),
            RuleRequirements(semantic_evidence=True),
            id="broad-type",
        ),
    ],
)
def test_python_rule_bundle_contracts(
    rule: PythonAnnotationRule | PythonSignatureRule | PythonBroadTypeRule,
    name: str,
    rule_ids: tuple[str, ...],
    requirements: RuleRequirements,
) -> None:
    assert (rule.name, rule.rule_ids, rule.requirements, rule.api_version) == (
        name,
        rule_ids,
        requirements,
        2,
    )


def test_signature_rule_does_not_require_semantic_evidence() -> None:
    assert PythonSignatureRule().requirements == RuleRequirements()
    bundles = BundleRegistry()
    bundles.register(PythonAnnotationRule())
    bundles.register(PythonSignatureRule())
    bundles.register(PythonBroadTypeRule(EncodingRule(PythonEncodingSyntax())))
    disabled = frozenset({ANNOTATION.name, ASSERTION.name, BROAD_TYPE.name})
    assert bundles.needs_semantics(disabled) is False
    assert bundles.needs_semantics(disabled - {ANNOTATION.name}) is True


def test_signature_only_policy_skips_semantic_indexes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    languages: list[Language] = []
    original_index = SemanticIndex.__init__

    def counted_index(self: SemanticIndex, context: TreeContext, syntax: SemanticSyntax) -> None:
        languages.append(context.source.language)
        original_index(self, context, syntax)

    monkeypatch.setattr(SemanticIndex, "__init__", counted_index)
    policy = _signature_only_policy()
    analyzers = {item.definition.language: item for item in builtin_analyzers()}
    analyzer = analyzers[Language.PYTHON]
    assert analyzer.needs_semantics(policy) is False
    source = Source("app.py", b"def run(value):\n    return value\n", Language.PYTHON)
    findings = registry().analyze_sources((source,), policy)
    assert languages == []
    assert [finding.rule for finding in findings] == ["type.signature"]


def test_signature_rule_runs_on_bare_syntax_context() -> None:
    source = Source("app.py", b"def run(value):\n    return value\n", Language.PYTHON)
    context = tree_parser(Language.PYTHON).parse(source, Policy())
    assert context.semantic_index is None
    assert context.boundary_evidence is None
    assert context.external_semantics is None
    findings = PythonSignatureRule().check(context)
    assert [(finding.rule, finding.line, finding.column) for finding in findings] == [
        ("type.signature", 1, 1)
    ]
    assert findings[0].message == "Declare concrete interface types: value, return"


def test_broad_type_bundle_records_encoder_liveness_without_annotation_or_signature() -> None:
    profile = _configured("custom-encoder", (EncoderApi(call="my_codec.encode"),))
    policy = Policy(
        checkers=Checkers(
            type_annotation=CheckerOptions(enabled=False),
            type_signature=CheckerOptions(enabled=False),
        ),
        external_semantics=ExternalSemanticsOptions(profiles=(profile,)),
    )
    findings, matched = _analyze(
        "import my_codec\nvalue = my_codec.encode(payload)\n",
        policy,
    )
    assert matched == frozenset({(_ORIGIN, "custom-encoder", 0)})
    assert any(finding.rule == "type.broad" for finding in findings)
    assert not any(finding.rule in {"type.annotation", "type.signature"} for finding in findings)


def test_boundary_contained_annotations_record_liveness_without_findings() -> None:
    profile = _configured("custom-erased", (ErasedType(name="my_types.Payload"),))
    policy = Policy(
        third_party_modules=("vendor",),
        external_semantics=ExternalSemanticsOptions(profiles=(profile,)),
    )
    findings, matched = _analyze(
        "import vendor\n"
        "from typing import Any\n"
        "from my_types import Payload\n"
        "from vendor import register, send\n"
        "\n"
        "def forward(raw: dict[str, Any]) -> None:\n"
        "    send(raw)\n"
        "\n"
        "def callback() -> dict[str, Payload]:\n"
        "    return {}\n"
        "\n"
        "register(callback)\n",
        policy,
    )
    assert matched == frozenset({(_ORIGIN, "custom-erased", 0)})
    assert not any(finding.rule in {"type.annotation", "type.broad"} for finding in findings)


def test_builtin_python_analyzer_registers_rule_bundles_in_order() -> None:
    analyzers = {item.definition.language: item for item in builtin_analyzers()}
    analyzer = analyzers[Language.PYTHON]
    assert analyzer.rule_ids[:5] == (
        ANNOTATION.name,
        SIGNATURE.name,
        ASSERTION.name,
        BROAD_TYPE.name,
        WILDCARD.name,
    )
    bundles = BundleRegistry()
    for rule in (
        PythonAnnotationRule(),
        PythonSignatureRule(),
        PythonBroadTypeRule(EncodingRule(PythonEncodingSyntax())),
        PythonImportRule(),
    ):
        bundles.register(rule)
    assert bundles.rule_ids == (
        ANNOTATION.name,
        SIGNATURE.name,
        ASSERTION.name,
        BROAD_TYPE.name,
        WILDCARD.name,
    )
