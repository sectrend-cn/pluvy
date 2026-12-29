"""Verify external semantic liveness warnings respect active consumer checkers."""

from pathlib import Path

import pytest

from pluvy.analysis.session import AnalysisSession
from pluvy.cli import main
from pluvy.diagnostics import Finding, Report
from pluvy.engine import registry
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    EncoderApi,
    ErasedType,
    ExternalDeclaration,
    ExternalProfile,
    ExternalSemanticsOptions,
)
from pluvy.external_semantics.declarations import (
    TestDecoratorExclusion as _TestDecoratorExclusion,
)
from pluvy.external_semantics.selection import DeclarationKey
from pluvy.policy.contracts import CheckerOptions
from pluvy.policy.models import Checkers, Policy
from pluvy.policy.validation import external_semantics_warnings
from pluvy.semantics.encoding_options import BroadTypeOptions
from pluvy.semantics.testing.options import TestIntegrityOptions as _TestIntegrityOptions
from pluvy.source import Language, Source

_ORIGIN = "external_semantics/custom.json"


def _configured(
    identifier: str,
    language: str,
    declarations: tuple[ExternalDeclaration, ...],
) -> ConfiguredExternalProfile:
    return ConfiguredExternalProfile(
        profile=ExternalProfile(
            schema_version=1,
            id=identifier,
            languages=(language,),
            declarations=declarations,
        ),
        origin=_ORIGIN,
    )


def _policy(
    *profiles: ConfiguredExternalProfile,
    checkers: Checkers | None = None,
    third_party_modules: tuple[str, ...] = (),
) -> Policy:
    return Policy(
        third_party_modules=third_party_modules,
        checkers=checkers if checkers is not None else Checkers(),
        external_semantics=ExternalSemanticsOptions(profiles=profiles),
    )


def _analyze_source(
    source: Source,
    policy: Policy,
) -> tuple[tuple[Finding, ...], frozenset[DeclarationKey]]:
    session = AnalysisSession(policy)
    findings = registry().analyze_sources((source,), policy, session=session)
    return findings, session.external_semantic_usage.matched()


def _analyze(
    code: str,
    policy: Policy,
) -> tuple[tuple[Finding, ...], frozenset[DeclarationKey]]:
    return _analyze_source(Source("Use.py", code.encode(), Language.PYTHON), policy)


def _analyze_rust(
    code: str,
    policy: Policy,
) -> tuple[tuple[Finding, ...], frozenset[DeclarationKey]]:
    return _analyze_source(Source("Use.rs", code.encode(), Language.RUST), policy)


def _capability_warnings(
    policy: Policy,
    matched: frozenset[DeclarationKey],
) -> tuple[Finding, ...]:
    return external_semantics_warnings(
        policy,
        matched,
        registry().external_semantic_capabilities(),
    )


def _without_type_consumers(
    *profiles: ConfiguredExternalProfile,
) -> Policy:
    return _policy(
        *profiles,
        checkers=Checkers(
            type_annotation=CheckerOptions(enabled=False),
            type_signature=CheckerOptions(enabled=False),
            type_assertion=CheckerOptions(enabled=False),
            type_broad=BroadTypeOptions(enabled=False),
        ),
    )


def test_two_argument_warnings_report_unmatched_project_declaration() -> None:
    profile = _configured("custom-encoder", "python", (EncoderApi(call="my_codec.encode"),))
    policy = _policy(profile)
    warnings = external_semantics_warnings(policy, frozenset())
    assert [(warning.rule, warning.path, warning.line, warning.column) for warning in warnings] == [
        ("policy.external_semantics", _ORIGIN, 1, 1)
    ]
    assert warnings[0].severity == "warning"
    assert warnings[0].scope == "file"
    assert "encoder_api 'my_codec.encode'" in warnings[0].message


@pytest.mark.parametrize(
    "code",
    [
        pytest.param("import my_codec\nvalue = my_codec.encode(payload)\n", id="used"),
        pytest.param("import my_codec\nvalue = 1\n", id="unused"),
    ],
)
def test_disabled_type_consumers_silence_encoder_usage_warnings(code: str) -> None:
    profile = _configured("custom-encoder", "python", (EncoderApi(call="my_codec.encode"),))
    policy = _without_type_consumers(profile)
    findings, matched = _analyze(code, policy)
    assert matched == frozenset()
    assert not any(finding.rule == "type.broad" for finding in findings)
    assert _capability_warnings(policy, matched) == ()
    unfiltered = external_semantics_warnings(policy, matched)
    assert len(unfiltered) == 1
    assert "encoder_api 'my_codec.encode'" in unfiltered[0].message


def test_enabled_broad_consumer_still_reports_unused_encoder() -> None:
    profile = _configured("custom-encoder", "python", (EncoderApi(call="my_codec.encode"),))
    policy = _policy(
        profile,
        checkers=Checkers(
            type_annotation=CheckerOptions(enabled=False),
            type_signature=CheckerOptions(enabled=False),
            type_assertion=CheckerOptions(enabled=False),
        ),
    )
    findings, matched = _analyze("import my_codec\nvalue = 1\n", policy)
    assert matched == frozenset()
    assert not any(finding.rule == "type.broad" for finding in findings)
    filtered = _capability_warnings(policy, matched)
    unfiltered = external_semantics_warnings(policy, matched)
    assert len(filtered) == 1
    assert filtered == unfiltered


def test_terminal_name_erased_type_ignores_enabled_broad_consumer() -> None:
    profile = _configured(
        "custom-terminal",
        "python",
        (ErasedType(name="MyValue", evidence="terminal_name"),),
    )
    policy = _policy(
        profile,
        checkers=Checkers(
            type_annotation=CheckerOptions(enabled=False),
            type_boundary=CheckerOptions(enabled=False),
        ),
    )
    _, matched = _analyze("value = 1\n", policy)
    assert matched == frozenset()
    assert _capability_warnings(policy, matched) == ()
    unfiltered = external_semantics_warnings(policy, matched)
    assert len(unfiltered) == 1
    assert "erased_type 'MyValue'" in unfiltered[0].message


def test_deletion_consumer_is_not_live_in_full_audit_warnings() -> None:
    profile = _configured(
        "custom-pytest",
        "python",
        (_TestDecoratorExclusion(decorator="pytest.mark.custom"),),
    )
    policy = _policy(
        profile,
        checkers=Checkers(test_integrity=_TestIntegrityOptions(enabled=False)),
    )
    _, matched = _analyze("def test_run() -> None:\n    assert True\n", policy)
    assert matched == frozenset()
    assert _capability_warnings(policy, matched) == ()
    unfiltered = external_semantics_warnings(policy, matched)
    assert len(unfiltered) == 1
    assert "test_decorator_exclusion 'pytest.mark.custom'" in unfiltered[0].message


def _write_consumer_disabled_project(root: Path) -> None:
    policy_directory = root / ".pluvy"
    profile_directory = policy_directory / "external_semantics"
    profile_directory.mkdir(parents=True)
    policy_directory.joinpath("pluvy.json").write_text(
        '{"checkers":{'
        '"type.annotation":{"enabled":false},'
        '"type.signature":{"enabled":false},'
        '"type.assertion":{"enabled":false},'
        '"type.broad":{"enabled":false}}}'
    )
    profile_directory.joinpath("custom.json").write_text(
        '{"schema_version":1,"id":"custom","languages":["python"],'
        '"declarations":[{"kind":"encoder_api","call":"my_codec.encode"}]}'
    )
    root.joinpath("app.py").write_text("import my_codec\nvalue = my_codec.encode(payload)\n")


def test_full_audit_skips_encoder_warning_when_type_consumers_are_disabled(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_consumer_disabled_project(tmp_path)
    assert (
        main(
            [
                "--all",
                "--root",
                str(tmp_path),
                "--config",
                ".pluvy/pluvy.json",
                "--format",
                "json",
            ]
        )
        == 0
    )
    report = Report.model_validate_json(capsys.readouterr().out)
    assert not any(finding.rule == "policy.external_semantics" for finding in report.findings)
    assert {"type.annotation", "type.signature", "type.assertion", "type.broad"} <= set(
        report.disabled_checkers
    )


_TERMINAL_ANNOTATION_SOURCE = (
    "import codec\ndef parse(val: codec.Payload) -> int:\n    return len(val)\n"
)
_QUALIFIED_ANNOTATION_SOURCE = (
    "import codec\ndef parse(val: 'codec.Payload') -> int:\n    return len(val)\n"
)
_RUST_ERASED_SOURCE = (
    "use vendor_api::Client;\npub fn run() -> usize { Client::fetch::<custom::Raw>().len() }\n"
)


def _write_erased_annotation_project(
    root: Path,
    declaration: ErasedType,
    code: str,
) -> None:
    policy_directory = root / ".pluvy"
    profile_directory = policy_directory / "external_semantics"
    profile_directory.mkdir(parents=True)
    policy_directory.joinpath("pluvy.json").write_text(
        '{"checkers":{'
        '"type.annotation":{"enabled":false},'
        '"type.signature":{"enabled":false},'
        '"unused.parameter":{"enabled":false},'
        '"unused.function":{"enabled":false},'
        '"unused.field":{"enabled":false},'
        '"unused.return":{"enabled":false}}}'
    )
    profile_directory.joinpath("custom.json").write_text(
        '{"schema_version":1,"id":"custom","languages":["python"],'
        f'"declarations":[{{"kind":"erased_type","name":"{declaration.name}",'
        f'"evidence":"{declaration.evidence}"}}]}}'
    )
    root.joinpath("app.py").write_text(code)


@pytest.mark.parametrize(
    ("declaration", "code", "warning"),
    [
        pytest.param(
            ErasedType(name="Payload", evidence="terminal_name"),
            _TERMINAL_ANNOTATION_SOURCE,
            None,
            id="terminal-name",
        ),
        pytest.param(
            ErasedType(name="codec.Payload", evidence="qualified_name"),
            _QUALIFIED_ANNOTATION_SOURCE,
            None,
            id="qualified-name",
        ),
        pytest.param(
            ErasedType(name="Other.Value", evidence="qualified_name"),
            _TERMINAL_ANNOTATION_SOURCE,
            "erased_type 'Other.Value'",
            id="unmatched",
        ),
    ],
)
def test_full_audit_records_erased_annotation_liveness_when_annotation_disabled(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    declaration: ErasedType,
    code: str,
    warning: str | None,
) -> None:
    _write_erased_annotation_project(tmp_path, declaration, code)
    assert (
        main(
            [
                "--all",
                "--root",
                str(tmp_path),
                "--config",
                ".pluvy/pluvy.json",
                "--format",
                "json",
            ]
        )
        == 0
    )
    report = Report.model_validate_json(capsys.readouterr().out)
    warnings = [
        finding for finding in report.findings if finding.rule == "policy.external_semantics"
    ]
    if warning is None:
        assert not report.findings
    else:
        assert len(warnings) == 1
        assert warning in warnings[0].message


def _rust_erased_policy(declaration: ErasedType, *, boundary: bool = True) -> Policy:
    profile = _configured("custom-erased", "rust", (declaration,))
    return _policy(
        profile,
        third_party_modules=("vendor_api::Client",),
        checkers=Checkers(
            type_broad=BroadTypeOptions(enabled=False),
            type_assertion=CheckerOptions(enabled=False),
            type_boundary=CheckerOptions(enabled=boundary),
        ),
    )


def test_rust_boundary_records_erased_type_liveness_when_broad_disabled() -> None:
    declaration = ErasedType(name="custom::Raw", evidence="qualified_name")
    policy = _rust_erased_policy(declaration)
    findings, matched = _analyze_rust(_RUST_ERASED_SOURCE, policy)
    assert matched == frozenset({(_ORIGIN, "custom-erased", 0)})
    assert [finding.rule for finding in findings if finding.rule == "type.boundary"] == [
        "type.boundary"
    ]
    assert _capability_warnings(policy, matched) == ()


def test_rust_boundary_warns_for_unmatched_erased_type_when_broad_disabled() -> None:
    declaration = ErasedType(name="custom::Wrong", evidence="qualified_name")
    policy = _rust_erased_policy(declaration)
    _, matched = _analyze_rust(_RUST_ERASED_SOURCE, policy)
    assert matched == frozenset()
    warnings = _capability_warnings(policy, matched)
    assert len(warnings) == 1
    assert "erased_type 'custom::Wrong'" in warnings[0].message


def test_rust_disabled_broad_and_boundary_silence_erased_type_warning() -> None:
    declaration = ErasedType(name="custom::Wrong", evidence="qualified_name")
    policy = _rust_erased_policy(declaration, boundary=False)
    findings, matched = _analyze_rust(_RUST_ERASED_SOURCE, policy)
    assert matched == frozenset()
    assert not any(finding.rule == "type.boundary" for finding in findings)
    assert _capability_warnings(policy, matched) == ()
    unfiltered = external_semantics_warnings(policy, matched)
    assert len(unfiltered) == 1
    assert "erased_type 'custom::Wrong'" in unfiltered[0].message
