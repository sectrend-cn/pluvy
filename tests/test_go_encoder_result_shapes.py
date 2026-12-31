"""Verify Go payload-and-error custom encoders share binding proof with JSON marshal."""

from typing import Literal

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
from pluvy.policy.models import BroadTypeOptions, Checkers, EncodingOptions, Policy
from pluvy.source import Language, Source

_ORIGIN = "external_semantics/custom.json"
_DEFAULT_IMPORTS = ('import "example"', 'import "fmt"', 'import "os"')
_JSON_IMPORTS = ('import "encoding/json"', 'import "os"')


def _key(index: int) -> DeclarationKey:
    return (_ORIGIN, "custom", index)


def _configured(
    identifier: str,
    declarations: tuple[ExternalDeclaration, ...],
) -> ConfiguredExternalProfile:
    return ConfiguredExternalProfile(
        profile=ExternalProfile(
            schema_version=1,
            id=identifier,
            languages=("go",),
            declarations=declarations,
        ),
        origin=_ORIGIN,
    )


def _policy(
    *profiles: ConfiguredExternalProfile,
    encoding: EncodingOptions | None = None,
) -> Policy:
    return Policy(
        checkers=Checkers(
            type_broad=BroadTypeOptions(
                encoding=encoding if encoding is not None else EncodingOptions()
            )
        ),
        external_semantics=ExternalSemanticsOptions(profiles=profiles),
    )


def _go(*lines: str, imports: tuple[str, ...] = _DEFAULT_IMPORTS) -> str:
    body = "\n".join(f"\t{line}" for line in lines)
    return "\n".join(("package main", *imports, "func main() {", body, "}", ""))


def _broad(findings: tuple[Finding, ...]) -> tuple[Finding, ...]:
    return tuple(finding for finding in findings if finding.rule == "type.broad")


def _analyze(code: str, policy: Policy) -> tuple[tuple[Finding, ...], frozenset[DeclarationKey]]:
    source = Source("main.go", code.encode(), Language.GO)
    session = AnalysisSession(policy)
    findings = registry().analyze_sources((source,), policy, session=session)
    return findings, session.external_semantic_usage.matched()


def _payload_profile(*declarations: ExternalDeclaration) -> Policy:
    return _policy(_configured("custom", tuple(declarations)))


def test_default_single_encoder_keeps_payload_assignment_broad() -> None:
    policy = _payload_profile(EncoderApi(call="example.Encode"))
    code = _go(
        "v := 1",
        "data, err := example.Encode(v)",
        "_ = err",
        "os.Stdout.Write(data)",
    )
    findings, matched = _analyze(code, policy)
    broad = _broad(findings)
    assert len(broad) == 1
    assert "example.Encode" in broad[0].message
    assert matched == frozenset({_key(0)})


def test_default_single_encoder_permits_direct_terminal_output() -> None:
    policy = _payload_profile(EncoderApi(call="example.Encode"))
    code = _go("v := 1", "fmt.Println(example.Encode(v))")
    findings, matched = _analyze(code, policy)
    assert _broad(findings) == ()
    assert matched == frozenset({_key(0)})


def test_legacy_options_encoder_keeps_payload_assignment_broad() -> None:
    policy = _policy(encoding=EncodingOptions(encoders=("example.Encode",)))
    code = _go(
        "v := 1",
        "data, err := example.Encode(v)",
        "_ = err",
        "os.Stdout.Write(data)",
    )
    findings, matched = _analyze(code, policy)
    assert len(_broad(findings)) == 1
    assert matched == frozenset()


def test_builtin_json_marshal_behavior_is_unchanged() -> None:
    permitted_code = _go(
        "value := 1",
        "data, err := json.Marshal(value)",
        "_ = err",
        "os.Stdout.Write(data)",
        imports=_JSON_IMPORTS,
    )
    permitted, matched = _analyze(permitted_code, Policy())
    assert _broad(permitted) == ()
    assert matched == frozenset()

    consumed_code = _go(
        "value := 1",
        "data, err := json.Marshal(value)",
        "_ = err",
        "consume(data)",
        imports=_JSON_IMPORTS,
    )
    consumed, consumed_matched = _analyze(consumed_code, Policy())
    broad = _broad(consumed)
    assert len(broad) == 1
    assert "encoding/json.Marshal" in broad[0].message
    assert consumed_matched == frozenset()


@pytest.mark.parametrize(
    "call",
    [
        pytest.param("(json.Marshal(value))", id="parentheses"),
        pytest.param("((json.Marshal(value)))", id="nested-parentheses"),
        pytest.param("(/* c */ json.Marshal(value))", id="commented-parentheses"),
        pytest.param(
            "(/* a */ (/* b */ json.Marshal(value)))",
            id="nested-commented-parentheses",
        ),
    ],
)
def test_builtin_json_marshal_parenthesized_payload_output(call: str) -> None:
    code = _go(
        "value := 1",
        f"data, err := {call}",
        "_ = err",
        "os.Stdout.Write(data)",
        imports=_JSON_IMPORTS,
    )
    findings, matched = _analyze(code, Policy())
    assert _broad(findings) == ()
    assert matched == frozenset()


@pytest.mark.parametrize(
    "sink",
    [
        pytest.param("os.Stdout.Write(data)", id="stdout-write"),
        pytest.param('os.WriteFile("f", data, 0o644)', id="write-file"),
    ],
)
def test_payload_error_encoder_permits_payload_output(sink: str) -> None:
    policy = _payload_profile(EncoderApi(call="example.Encode", result_shape="payload_error"))
    code = _go(
        "v := 1",
        "data, err := example.Encode(v)",
        "_ = err",
        sink,
    )
    findings, matched = _analyze(code, policy)
    assert _broad(findings) == ()
    assert matched == frozenset({_key(0)})


def test_payload_error_encoder_still_reports_internal_consumer() -> None:
    policy = _payload_profile(EncoderApi(call="example.Encode", result_shape="payload_error"))
    code = _go(
        "v := 1",
        "data, err := example.Encode(v)",
        "_ = err",
        "consume(data)",
    )
    findings, matched = _analyze(code, policy)
    broad = _broad(findings)
    assert len(broad) == 1
    assert "example.Encode" in broad[0].message
    assert matched == frozenset({_key(0)})


@pytest.mark.parametrize(
    "call",
    [
        pytest.param("(example.Encode(v))", id="parentheses"),
        pytest.param("((example.Encode(v)))", id="nested-parentheses"),
        pytest.param("(/* c */ example.Encode(v))", id="commented-parentheses"),
        pytest.param(
            "(/* a */ (/* b */ example.Encode(v)))",
            id="nested-commented-parentheses",
        ),
    ],
)
def test_payload_error_encoder_parenthesized_payload_output(call: str) -> None:
    policy = _payload_profile(EncoderApi(call="example.Encode", result_shape="payload_error"))
    code = _go(
        "v := 1",
        f"data, err := {call}",
        "_ = err",
        "os.Stdout.Write(data)",
    )
    findings, matched = _analyze(code, policy)
    assert findings == ()
    assert matched == frozenset({_key(0)})


@pytest.mark.parametrize(
    ("call", "payload_error_profile", "expected_encoder"),
    [
        pytest.param(
            "(json.Marshal(value))", False, "encoding/json.Marshal", id="json-parentheses"
        ),
        pytest.param(
            "((json.Marshal(value)))",
            False,
            "encoding/json.Marshal",
            id="json-nested-parentheses",
        ),
        pytest.param(
            "(/* c */ json.Marshal(value))",
            False,
            "encoding/json.Marshal",
            id="json-commented",
        ),
        pytest.param("(example.Encode(v))", True, "example.Encode", id="custom-parentheses"),
        pytest.param(
            "((example.Encode(v)))",
            True,
            "example.Encode",
            id="custom-nested-parentheses",
        ),
        pytest.param(
            "(/* c */ example.Encode(v))",
            True,
            "example.Encode",
            id="custom-commented",
        ),
    ],
)
def test_parenthesized_encoder_payload_internal_consumer_still_reports(
    call: str,
    payload_error_profile: bool,
    expected_encoder: str,
) -> None:
    policy = (
        _payload_profile(EncoderApi(call="example.Encode", result_shape="payload_error"))
        if payload_error_profile
        else Policy()
    )
    code = _go(
        "value := 1",
        f"data, err := {call}",
        "_ = err",
        "consume(data)",
        imports=_DEFAULT_IMPORTS if payload_error_profile else _JSON_IMPORTS,
    )
    findings, matched = _analyze(code, policy)
    broad = _broad(findings)
    assert len(broad) == 1
    assert expected_encoder in broad[0].message
    assert matched == (frozenset({_key(0)}) if payload_error_profile else frozenset())


@pytest.mark.parametrize(
    ("call", "payload_error_profile", "expected_encoder"),
    [
        pytest.param(
            "wrapper((json.Marshal(value)))",
            False,
            "encoding/json.Marshal",
            id="json-nested-in-call",
        ),
        pytest.param(
            "wrapper((example.Encode(v)))",
            True,
            "example.Encode",
            id="custom-nested-in-call",
        ),
    ],
)
def test_parenthesized_encoder_inside_nested_call_still_reports(
    call: str,
    payload_error_profile: bool,
    expected_encoder: str,
) -> None:
    policy = (
        _payload_profile(EncoderApi(call="example.Encode", result_shape="payload_error"))
        if payload_error_profile
        else Policy()
    )
    code = _go(
        "value := 1",
        f"data, err := {call}",
        "_ = err",
        "os.Stdout.Write(data)",
        imports=_DEFAULT_IMPORTS if payload_error_profile else _JSON_IMPORTS,
    )
    findings, matched = _analyze(code, policy)
    broad = _broad(findings)
    assert len(broad) == 1
    assert expected_encoder in broad[0].message
    assert matched == (frozenset({_key(0)}) if payload_error_profile else frozenset())


@pytest.mark.parametrize(
    ("call", "imports", "payload_error_profile"),
    [
        pytest.param(
            "(json.Marshal(value))",
            _JSON_IMPORTS,
            False,
            id="json-named-results-assignment",
        ),
        pytest.param(
            "(example.Encode(value))",
            _DEFAULT_IMPORTS,
            True,
            id="custom-named-results-assignment",
        ),
    ],
)
def test_parenthesized_payload_assignment_statement_named_results(
    call: str,
    imports: tuple[str, ...],
    payload_error_profile: bool,
) -> None:
    policy = (
        _payload_profile(EncoderApi(call="example.Encode", result_shape="payload_error"))
        if payload_error_profile
        else Policy()
    )
    code = "\n".join(
        (
            "package main",
            *imports,
            "func Run(value int) (data []byte, err error) {",
            f"\tdata, err = {call}",
            "\tos.Stdout.Write(data)",
            "\treturn",
            "}",
            "",
        )
    )
    findings, matched = _analyze(code, policy)
    assert findings == ()
    assert matched == (frozenset({_key(0)}) if payload_error_profile else frozenset())


def test_payload_error_encoder_rejects_decode_round_trip() -> None:
    policy = _payload_profile(
        EncoderApi(call="example.Encode", result_shape="payload_error"),
        DecoderApi(call="example.Decode"),
    )
    code = _go(
        "v := 1",
        "data, err := example.Encode(v)",
        "_ = err",
        "value, derr := example.Decode(data)",
        "_ = derr",
        "os.Stdout.Write(value)",
    )
    findings, matched = _analyze(code, policy)
    broad = _broad(findings)
    assert len(broad) == 1
    assert "example.Encode" in broad[0].message
    assert matched == frozenset({_key(0), _key(1)})


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            ("v := 1", "_, err := example.Encode(v)", "_ = err"),
            id="underscore-first-target",
        ),
        pytest.param(
            ("v := 1", "a, b, c := example.Encode(v)", "_ = a", "_ = b", "_ = c"),
            id="three-targets",
        ),
        pytest.param(
            ("v := 1", "data := example.Encode(v)", "fmt.Println(data)"),
            id="single-target",
        ),
        pytest.param(
            ("v := 1", "data, err := example.Encode(v), fallback", "_ = data", "_ = err"),
            id="multiple-rhs",
        ),
        pytest.param(
            ("v := 1", "_, err := (example.Encode(v))", "_ = err"),
            id="parenthesized-underscore-first-target",
        ),
        pytest.param(
            ("v := 1", "a, b, c := (example.Encode(v))", "_ = a", "_ = b", "_ = c"),
            id="parenthesized-three-targets",
        ),
        pytest.param(
            ("v := 1", "data := (example.Encode(v))", "fmt.Println(data)"),
            id="parenthesized-single-target",
        ),
        pytest.param(
            ("v := 1", "data, err := (example.Encode(v)), fallback", "_ = data", "_ = err"),
            id="parenthesized-multiple-rhs",
        ),
        pytest.param(
            (
                "v := 1",
                "data, err := example.Encode(v)",
                "_ = err",
                "data = replacement",
                "os.Stdout.Write(data)",
            ),
            id="reassigned",
        ),
        pytest.param(
            (
                "v := 1",
                "data, err := example.Encode(v)",
                "_ = err",
                "values := [][]byte{data}",
                "fmt.Println(values)",
            ),
            id="container-literal",
        ),
        pytest.param(
            (
                "v := 1",
                "data, err := example.Encode(v)",
                "_ = err",
                "values := [][]byte{}",
                "values = append(values, data)",
                "fmt.Println(values)",
            ),
            id="appended-container",
        ),
    ],
)
def test_payload_error_encoder_rejects_illegal_binding_shapes(lines: tuple[str, ...]) -> None:
    policy = _payload_profile(EncoderApi(call="example.Encode", result_shape="payload_error"))
    findings, matched = _analyze(_go(*lines), policy)
    broad = _broad(findings)
    assert len(broad) == 1
    assert "example.Encode" in broad[0].message
    assert matched == frozenset({_key(0)})


@pytest.mark.parametrize(
    ("result_shape", "expect_broad"),
    [
        pytest.param("payload_error", False, id="payload-error-wins"),
        pytest.param("single", True, id="single-keeps-broad"),
    ],
)
def test_named_encoder_and_member_encoder_overlap_without_crosstalk(
    result_shape: Literal["single", "payload_error"],
    expect_broad: bool,
) -> None:
    policy = _payload_profile(
        EncoderApi(call="example.Encode", result_shape=result_shape),
        MemberEncoder(member_name="Encode"),
    )
    code = _go(
        "v := 1",
        "data, err := example.Encode(v)",
        "_ = err",
        "os.Stdout.Write(data)",
    )
    findings, matched = _analyze(code, policy)
    assert matched == frozenset({_key(0), _key(1)})
    if expect_broad:
        broad = _broad(findings)
        assert len(broad) == 1
        assert "example.Encode" in broad[0].message
    else:
        assert findings == ()
