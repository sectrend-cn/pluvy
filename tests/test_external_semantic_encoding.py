"""External semantic encoder, member encoder and decoder declarations through shared flow."""

import pytest

from pluvy.analysis.session import AnalysisSession
from pluvy.diagnostics import Finding
from pluvy.engine import registry
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    DecoderApi,
    EncoderApi,
    ExternalDeclaration,
    ExternalProfile,
    ExternalSemanticsOptions,
    MemberEncoder,
)
from pluvy.external_semantics.selection import DeclarationKey
from pluvy.policy.models import (
    BroadTypeOptions,
    Checkers,
    EncodingOptions,
    OutputApi,
    Policy,
)
from pluvy.policy.validation import external_semantics_warnings
from pluvy.source import Language, Source

_CUSTOM_ORIGIN = "external_semantics/custom.json"
_ENCODER_KEY: DeclarationKey = (_CUSTOM_ORIGIN, "custom", 0)
_MEMBER_KEY: DeclarationKey = (_CUSTOM_ORIGIN, "custom", 1)
_DECODER_KEY: DeclarationKey = (_CUSTOM_ORIGIN, "custom", 2)


def _profile(
    identifier: str,
    language: str,
    declarations: tuple[ExternalDeclaration, ...],
    origin: str | None = _CUSTOM_ORIGIN,
) -> ConfiguredExternalProfile:
    return ConfiguredExternalProfile(
        profile=ExternalProfile(
            schema_version=1,
            id=identifier,
            languages=(language,),
            declarations=declarations,
        ),
        origin=origin,
    )


def _custom_profile() -> ConfiguredExternalProfile:
    return _profile(
        "custom",
        "java",
        (
            EncoderApi(call="example.Codec.encode", argument_count=1),
            MemberEncoder(member_name="emitJson"),
            DecoderApi(call="example.Codec.decode"),
        ),
    )


def _policy(
    *profiles: ConfiguredExternalProfile,
    disable: tuple[str, ...] = (),
    encoding: EncodingOptions | None = None,
) -> Policy:
    return Policy(
        checkers=Checkers(
            type_broad=BroadTypeOptions(
                encoding=encoding if encoding is not None else EncodingOptions()
            )
        ),
        external_semantics=ExternalSemanticsOptions(
            disable_builtin_profiles=disable,
            profiles=profiles,
        ),
    )


def _broad(findings: tuple[Finding, ...]) -> tuple[Finding, ...]:
    return tuple(finding for finding in findings if finding.rule == "type.broad")


def _analyze_source(
    filename: str, language: Language, code: str, policy: Policy
) -> tuple[tuple[Finding, ...], frozenset[DeclarationKey]]:
    source = Source(filename, code.encode(), language)
    session = AnalysisSession(policy)
    findings = registry().analyze_sources((source,), policy, session=session)
    return findings, session.external_semantic_usage.matched()


def _analyze(code: str, policy: Policy) -> tuple[tuple[Finding, ...], frozenset[DeclarationKey]]:
    return _analyze_source("Use.java", Language.JAVA, code, policy)


@pytest.mark.parametrize(
    ("arguments", "recognized"),
    [
        pytest.param("value", True, id="single"),
        pytest.param("/* note */ value", True, id="commented-single"),
        pytest.param("value, value", False, id="two-arguments"),
    ],
)
def test_custom_encoder_api_validates_argument_count(arguments: str, recognized: bool) -> None:
    code = (
        "import example.Codec; class Use { void run(Codec codec, Value value) { "
        f"String text = codec.encode({arguments});"
        " } } class Value {}"
    )
    findings, matched = _analyze(code, _policy(_custom_profile()))
    broad = _broad(findings)
    if recognized:
        assert len(broad) == 1
        assert "example.Codec.encode" in broad[0].message
        assert matched == frozenset({_ENCODER_KEY})
    else:
        assert broad == ()
        assert matched == frozenset()


def test_custom_member_encoder_recognizes_member_call() -> None:
    code = (
        "class Use { void run(Codec codec, Value value) { "
        "String text = codec.emitJson(value); } } class Value {}"
    )
    findings, matched = _analyze(code, _policy(_custom_profile()))
    broad = _broad(findings)
    assert len(broad) == 1
    assert "emitJson" in broad[0].message
    assert matched == frozenset({_MEMBER_KEY})


def test_custom_member_encoder_records_liveness_when_output_is_permitted() -> None:
    code = (
        "class Use { void run(Codec codec, Value value) { "
        "System.out.println(codec.emitJson(value)); } } class Value {}"
    )
    findings, matched = _analyze(code, _policy(_custom_profile()))
    assert _broad(findings) == ()
    assert matched == frozenset({_MEMBER_KEY})


def test_custom_encoder_records_liveness_when_output_is_permitted() -> None:
    code = (
        "import example.Codec; class Use { void run(Codec codec, Value value) { "
        "System.out.println(codec.encode(value)); } } class Value {}"
    )
    findings, matched = _analyze(code, _policy(_custom_profile()))
    assert _broad(findings) == ()
    assert matched == frozenset({_ENCODER_KEY})


def test_overlapping_encoder_api_and_member_encoder_record_both_keys() -> None:
    profile = _profile(
        "overlap",
        "java",
        (
            EncoderApi(call="example.Codec.encode", argument_count=1),
            MemberEncoder(member_name="encode"),
        ),
    )
    code = (
        "import example.Codec; class Use { void run(Codec codec, Value value) { "
        "System.out.println(codec.encode(value)); } } class Value {}"
    )
    findings, matched = _analyze(code, _policy(profile))
    assert findings == ()
    assert matched == frozenset({(_CUSTOM_ORIGIN, "overlap", 0), (_CUSTOM_ORIGIN, "overlap", 1)})


def test_member_encoder_overlapping_standard_library_encoder_records_key() -> None:
    profile = _profile("python-overlap", "python", (MemberEncoder(member_name="dumps"),))
    code = "import json\nprint(json.dumps({'count': 1}))\n"
    findings, matched = _analyze_source("Use.py", Language.PYTHON, code, _policy(profile))
    assert _broad(findings) == ()
    assert matched == frozenset({(_CUSTOM_ORIGIN, "python-overlap", 0)})


@pytest.mark.parametrize(
    "calls",
    [
        pytest.param("codec.decode(text);\ncodec.unpack(text);", id="decode-first"),
        pytest.param("codec.unpack(text);\ncodec.decode(text);", id="unpack-first"),
    ],
)
def test_encoder_liveness_visits_every_rejecting_use(calls: str) -> None:
    profile = _profile(
        "flow",
        "java",
        (
            EncoderApi(call="example.Codec.encode", argument_count=1),
            DecoderApi(call="example.Codec.decode"),
            DecoderApi(call="example.Codec.unpack"),
        ),
    )
    code = (
        "import example.Codec; class Use { void run(Codec codec, Value value) { "
        f"String text = codec.encode(value);\n{calls}\n"
        "} } class Value {}"
    )
    findings, matched = _analyze(code, _policy(profile))
    assert len(findings) == 1
    assert matched == frozenset(
        {(_CUSTOM_ORIGIN, "flow", 0), (_CUSTOM_ORIGIN, "flow", 1), (_CUSTOM_ORIGIN, "flow", 2)}
    )


def test_same_name_declarations_across_kinds_warn_distinguishably() -> None:
    profile = _profile(
        "custom",
        "java",
        (EncoderApi(call="example.Shared"), DecoderApi(call="example.Shared")),
    )
    warnings = external_semantics_warnings(_policy(profile), frozenset())
    assert [warning.message for warning in warnings] == [
        "external semantic declaration encoder_api 'example.Shared' in profile 'custom' "
        "matches no selected source syntax",
        "external semantic declaration decoder_api 'example.Shared' in profile 'custom' "
        "matches no selected source syntax",
    ]
    assert {warning.rule for warning in warnings} == {"policy.external_semantics"}


def test_custom_decoder_reject_precedes_terminal_output() -> None:
    code = (
        "import example.Codec; class Use { void run(Codec codec, Value value) { "
        "System.out.println(codec.decode(codec.encode(value))); } } class Value {}"
    )
    findings, matched = _analyze(code, _policy(_custom_profile()))
    broad = _broad(findings)
    assert len(broad) == 1
    assert "example.Codec.encode" in broad[0].message
    assert matched == frozenset({_ENCODER_KEY, _DECODER_KEY})


def test_custom_decoder_reject_precedes_configured_output() -> None:
    encoding = EncodingOptions(outputs=(OutputApi(call="example.Codec.decode", arguments=(0,)),))
    code = (
        "import example.Codec; class Use { void run(Codec codec, Value value) { "
        "String text = codec.decode(codec.encode(value)); } } class Value {}"
    )
    findings, matched = _analyze(code, _policy(_custom_profile(), encoding=encoding))
    broad = _broad(findings)
    assert len(broad) == 1
    assert "example.Codec.encode" in broad[0].message
    assert matched == frozenset({_ENCODER_KEY, _DECODER_KEY})


def test_standalone_custom_decoder_records_no_liveness_match() -> None:
    code = (
        "import example.Codec; class Use { void run(Codec codec, String raw) { "
        "String text = codec.decode(raw); } }"
    )
    findings, matched = _analyze(code, _policy(_custom_profile()))
    assert _broad(findings) == ()
    assert matched == frozenset()


def test_custom_decoder_records_liveness_only_for_encoded_flow() -> None:
    code = (
        "import example.Codec; class Use { void run(Codec codec, Value value) { "
        "String text = codec.decode(codec.encode(value)); } } class Value {}"
    )
    findings, matched = _analyze(code, _policy(_custom_profile()))
    assert len(_broad(findings)) == 1
    assert matched == frozenset({_ENCODER_KEY, _DECODER_KEY})


@pytest.mark.parametrize(
    ("arguments", "recognized"),
    [
        pytest.param("value", True, id="single"),
        pytest.param("/* note */ value", True, id="commented-single"),
        pytest.param("value, writer", False, id="streaming-two-argument"),
    ],
)
def test_gson_to_json_recognizes_single_argument_and_ignores_streaming_overload(
    arguments: str, recognized: bool
) -> None:
    code = (
        "import com.google.gson.Gson; class Cli { void run(Gson codec, Value value, "
        "JsonWriter writer) { String text = codec.toJson("
        f"{arguments});"
        " } } class Value {} class JsonWriter {}"
    )
    findings, matched = _analyze(code, Policy())
    broad = _broad(findings)
    if recognized:
        assert len(broad) == 1
        assert "com.google.gson.Gson.toJson" in broad[0].message
    else:
        assert broad == ()
    assert matched == frozenset()


def test_disabled_gson_profile_and_explicit_encoders_are_independent() -> None:
    code = (
        "import com.google.gson.Gson; class Cli { void run(Gson codec, Value value) { "
        "String text = codec.toJson(value); } } class Value {}"
    )
    built_in, matched = _analyze(code, Policy())
    assert len(_broad(built_in)) == 1
    assert matched == frozenset()
    disabled_findings, disabled_matched = _analyze(code, _policy(disable=("gson",)))
    assert _broad(disabled_findings) == ()
    assert disabled_matched == frozenset()
    explicit = _policy(
        disable=("gson",),
        encoding=EncodingOptions(encoders=("com.google.gson.Gson.toJson",)),
    )
    explicit_findings, explicit_matched = _analyze(code, explicit)
    broad = _broad(explicit_findings)
    assert len(broad) == 1
    assert "com.google.gson.Gson.toJson" in broad[0].message
    assert explicit_matched == frozenset()


def test_profiles_do_not_expand_third_party_modules_or_boundary_findings() -> None:
    assert Policy().third_party_modules == ()
    assert _policy(_custom_profile()).third_party_modules == ()
    built_in_code = (
        "import com.google.gson.Gson; class Cli { void run(Gson codec, Value value) { "
        "String text = codec.toJson(value); } } class Value {}"
    )
    built_in_findings, _ = _analyze(built_in_code, Policy())
    assert not any(finding.rule == "type.boundary" for finding in built_in_findings)
    custom_code = (
        "import example.Codec; class Use { void run(Codec codec, Value value) { "
        "String text = codec.encode(value); } } class Value {}"
    )
    custom_findings, _ = _analyze(custom_code, _policy(_custom_profile()))
    assert not any(finding.rule == "type.boundary" for finding in custom_findings)
