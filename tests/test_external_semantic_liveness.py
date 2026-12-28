"""Verify liveness matching and policy warnings for external semantic declarations."""

import subprocess
from pathlib import Path

import pytest

from pluvy.analysis.session import AnalysisSession
from pluvy.cli import main
from pluvy.diagnostics import Finding, Report
from pluvy.engine import registry
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    DecoderApi,
    EncoderApi,
    ErasedType,
    ExternalDeclaration,
    ExternalProfile,
    ExternalSemanticsOptions,
    FieldConsumer,
    MemberEncoder,
    TypeAssertionApi,
    TypeParameterFactory,
)
from pluvy.external_semantics.selection import DeclarationKey
from pluvy.policy.models import Policy
from pluvy.policy.validation import external_semantics_warnings
from pluvy.source import Language, Source

_ORIGIN = "external_semantics/custom.json"
_DISK_ORIGIN = ".pluvy/external_semantics/custom.json"


def _configured(
    identifier: str,
    language: str,
    declarations: tuple[ExternalDeclaration, ...],
    origin: str = _ORIGIN,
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


def _policy(
    *profiles: ConfiguredExternalProfile,
    disable: tuple[str, ...] = (),
) -> Policy:
    return Policy(
        external_semantics=ExternalSemanticsOptions(
            disable_builtin_profiles=disable,
            profiles=profiles,
        )
    )


def _key(identifier: str, index: int, origin: str = _ORIGIN) -> DeclarationKey:
    return (origin, identifier, index)


def _analyze_sources(
    sources: tuple[Source, ...],
    policy: Policy,
) -> tuple[tuple[Finding, ...], frozenset[DeclarationKey]]:
    session = AnalysisSession(policy)
    findings = registry().analyze_sources(sources, policy, session=session)
    return findings, session.external_semantic_usage.matched()


def _analyze(
    filename: str,
    language: Language,
    code: str,
    policy: Policy,
) -> tuple[tuple[Finding, ...], frozenset[DeclarationKey]]:
    return _analyze_sources((Source(filename, code.encode(), language),), policy)


def _warnings(policy: Policy, matched: frozenset[DeclarationKey]) -> tuple[Finding, ...]:
    return external_semantics_warnings(policy, matched)


def test_go_field_consumer_records_match_only_at_call_site() -> None:
    profile = _configured(
        "custom-go",
        "go",
        (FieldConsumer(call="example/convert.Consume"),),
    )
    policy = _policy(profile)
    hit_code = (
        "package main\n"
        'import "example/convert"\n'
        "type Value struct { Read string }\n"
        "func main() { convert.Consume(&Value{}) }\n"
    )
    _, matched = _analyze("main.go", Language.GO, hit_code, policy)
    assert matched == frozenset({_key("custom-go", 0)})
    assert _warnings(policy, matched) == ()

    import_only = 'package main\nimport "example/convert"\nfunc main() {}\n'
    _, import_matched = _analyze("main.go", Language.GO, import_only, policy)
    assert import_matched == frozenset()
    warnings = _warnings(policy, import_matched)
    assert [(warning.rule, warning.path, warning.line) for warning in warnings] == [
        ("policy.external_semantics", _ORIGIN, 1)
    ]
    assert "field_consumer 'example/convert.Consume'" in warnings[0].message


@pytest.mark.parametrize(
    ("declaration", "disable", "code", "expected_rule", "expected_message"),
    [
        pytest.param(
            EncoderApi(call="my_codec.encode"),
            (),
            "import my_codec\nvalue = my_codec.encode(payload)\n",
            "type.broad",
            "my_codec.encode erases their contract",
            id="encoder",
        ),
        pytest.param(
            MemberEncoder(member_name="dump_json"),
            ("pydantic",),
            "result = ADAPTER.dump_json(item)\n",
            "type.broad",
            "dump_json erases their contract",
            id="member-encoder",
        ),
        pytest.param(
            ErasedType(name="my_types.Any"),
            (),
            "import my_types\nvalue: my_types.Any = 1\n",
            "type.broad",
            "Do not erase contracts with my_types.Any",
            id="erased-type",
        ),
        pytest.param(
            TypeParameterFactory(call="my_types.TypeVar"),
            (),
            "from typing import Callable\n"
            "import my_types\n"
            "R = my_types.TypeVar('R')\n"
            "def transact(work: Callable[[], R]) -> R:\n"
            "    return work()\n"
            "transact(lambda: None)\n"
            "transact(lambda: 42)\n",
            "unused.return",
            "Return value from 'transact' is discarded",
            id="type-parameter-factory",
        ),
        pytest.param(
            TypeAssertionApi(call="my_types.cast"),
            (),
            "import my_types\nvalue = my_types.cast(str, raw)\n",
            "type.assertion",
            "Do not bypass typing with my_types.cast",
            id="type-assertion-api",
        ),
    ],
)
def test_python_real_syntax_use_records_liveness_match(
    declaration: ExternalDeclaration,
    disable: tuple[str, ...],
    code: str,
    expected_rule: str,
    expected_message: str,
) -> None:
    policy = _policy(
        _configured("custom-py", "python", (declaration,)),
        disable=disable,
    )
    findings, matched = _analyze("Use.py", Language.PYTHON, code, policy)
    assert matched == frozenset({_key("custom-py", 0)})
    assert _warnings(policy, matched) == ()
    assert any(
        finding.rule == expected_rule and expected_message in finding.message
        for finding in findings
    )


@pytest.mark.parametrize(
    ("filename", "language", "code", "declaration", "disable"),
    [
        pytest.param(
            "Use.rs",
            Language.RUST,
            "use my_json::Value;\n",
            ErasedType(name="my_json::Value"),
            (),
            id="rust-use",
        ),
        pytest.param(
            "Use.py",
            Language.PYTHON,
            "from typing_extensions import Any\n",
            ErasedType(name="typing_extensions.Any"),
            ("typing-extensions",),
            id="python-import",
        ),
    ],
)
def test_import_only_syntax_records_no_liveness_match_and_warns(
    filename: str,
    language: Language,
    code: str,
    declaration: ErasedType,
    disable: tuple[str, ...],
) -> None:
    profile = _configured("custom-erased", language.value, (declaration,))
    policy = _policy(profile, disable=disable)
    findings, matched = _analyze(filename, language, code, policy)
    assert matched == frozenset()
    assert not any(finding.rule == "type.broad" for finding in findings)
    warnings = _warnings(policy, matched)
    assert [
        (warning.rule, warning.path, warning.line, warning.severity) for warning in warnings
    ] == [("policy.external_semantics", _ORIGIN, 1, "warning")]
    assert declaration.name in warnings[0].message


def test_permitted_python_member_encoder_still_records_liveness_match() -> None:
    profile = _configured(
        "custom-pydantic",
        "python",
        (MemberEncoder(member_name="dump_json"),),
    )
    policy = _policy(profile, disable=("pydantic",))
    code = "print(ADAPTER.dump_json(item))\n"
    findings, matched = _analyze("Use.py", Language.PYTHON, code, policy)
    assert findings == ()
    assert matched == frozenset({_key("custom-pydantic", 0)})
    assert _warnings(policy, matched) == ()


def test_suppressed_rust_erased_type_still_records_liveness_match() -> None:
    profile = _configured(
        "custom-rust",
        "rust",
        (ErasedType(name="my_json::Value"),),
    )
    policy = _policy(profile)
    code = (
        "// pluvy: ignore-next-line type.broad -- Serialized boundary.\n"
        "fn read(value: my_json::Value) {}\n"
    )
    findings, matched = _analyze("Use.rs", Language.RUST, code, policy)
    assert not any(finding.rule == "type.broad" for finding in findings)
    assert matched == frozenset({_key("custom-rust", 0)})
    assert _warnings(policy, matched) == ()


def test_rust_decoder_liveness_requires_encoded_flow() -> None:
    profile = _configured(
        "custom-rust",
        "rust",
        (
            EncoderApi(call="my_json::encode"),
            DecoderApi(call="my_json::decode"),
        ),
    )
    policy = _policy(profile)
    standalone = "fn run(raw: &str) {\n    let value = my_json::decode(raw);\n}\n"
    standalone_findings, standalone_matched = _analyze(
        "Use.rs",
        Language.RUST,
        standalone,
        policy,
    )
    assert standalone_matched == frozenset()
    assert not any(finding.rule == "type.broad" for finding in standalone_findings)
    assert len(_warnings(policy, standalone_matched)) == 2

    flow = (
        "fn run(value: &u32) {\n"
        "    let encoded = my_json::encode(value);\n"
        "    let decoded = my_json::decode(&encoded);\n"
        "}\n"
    )
    flow_findings, flow_matched = _analyze("Use.rs", Language.RUST, flow, policy)
    assert flow_matched == frozenset({_key("custom-rust", 0), _key("custom-rust", 1)})
    assert [
        (finding.rule, finding.line) for finding in flow_findings if finding.rule == "type.broad"
    ] == [("type.broad", 2)]
    assert _warnings(policy, flow_matched) == ()


def test_builtin_profiles_record_no_liveness_matches_or_warnings() -> None:
    policy = Policy()
    rust_source = Source(
        "Use.rs",
        b"fn erased(value: serde_json::Value) {}\n",
        Language.RUST,
    )
    python_source = Source(
        "Use.py",
        b"import pydantic\n"
        b"import typing_extensions\n"
        b"\n"
        b"value: typing_extensions.Any = pydantic.JsonValue\n"
        b"result = ADAPTER.dump_json(item)\n"
        b"typing_extensions.cast(str, value)\n",
        Language.PYTHON,
    )
    findings, matched = _analyze_sources((rust_source, python_source), policy)
    assert matched == frozenset()
    assert _warnings(policy, matched) == ()
    assert {"type.broad", "type.assertion"} <= {finding.rule for finding in findings}


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(
        ("git", "-C", str(root), *arguments),
        check=True,
        capture_output=True,
        text=True,
    )


def _write_unmatched_profile(root: Path) -> None:
    directory = root / ".pluvy/external_semantics"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "custom.json").write_text(
        '{"schema_version":1,"id":"custom","languages":["python"],'
        '"declarations":[{"kind":"erased_type","name":"my_types.Any"}]}'
    )


@pytest.mark.parametrize("mode", ["base", "staged"])
def test_changed_modes_stay_silent_while_full_audit_warns(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    mode: str,
) -> None:
    _write_unmatched_profile(repository)
    app = repository / "app.py"
    app.write_text("def run() -> int:\n    return 2\n")
    arguments = ["--root", str(repository), "--format", "json"]
    if mode == "staged":
        _git(repository, "add", "app.py")
        arguments.append("--staged")
    else:
        arguments.extend(["--base", "HEAD"])
    assert main(arguments) == 0
    changed = Report.model_validate_json(capsys.readouterr().out)
    assert not any(finding.rule == "policy.external_semantics" for finding in changed.findings)

    assert main(["--root", str(repository), "--all", "--format", "json"]) == 0
    full = Report.model_validate_json(capsys.readouterr().out)
    warnings = [finding for finding in full.findings if finding.rule == "policy.external_semantics"]
    assert len(warnings) == 1
    warning = warnings[0]
    assert (warning.path, warning.line, warning.column, warning.severity) == (
        _DISK_ORIGIN,
        1,
        1,
        "warning",
    )
    assert "erased_type 'my_types.Any'" in warning.message


def test_python_typevar_factory_liveness_requires_positional_inferred_call() -> None:
    profile = _configured(
        "custom-typevar",
        "python",
        (TypeParameterFactory(call="my_types.TypeVar"),),
    )
    policy = _policy(profile)
    prefix = (
        "from typing import Callable\n"
        "import my_types\n"
        'R = my_types.TypeVar("R")\n'
        "def transact(work: Callable[[], R]) -> R:\n"
        "    return work()\n"
    )
    keyword_findings, keyword_matched = _analyze(
        "Use.py",
        Language.PYTHON,
        prefix + "transact(work=lambda: None)\n",
        policy,
    )
    assert keyword_matched == frozenset()
    assert [finding.line for finding in keyword_findings if finding.rule == "unused.return"] == [6]
    warnings = _warnings(policy, keyword_matched)
    assert len(warnings) == 1
    assert "type_parameter_factory 'my_types.TypeVar'" in warnings[0].message

    positional_findings, positional_matched = _analyze(
        "Use.py",
        Language.PYTHON,
        prefix + "transact(lambda: None)\n",
        policy,
    )
    assert positional_matched == frozenset({_key("custom-typevar", 0)})
    assert _warnings(policy, positional_matched) == ()
    assert not any(finding.rule == "unused.return" for finding in positional_findings)


def test_standard_typevar_does_not_short_circuit_custom_factory_liveness() -> None:
    profile = _configured(
        "custom-typevar",
        "python",
        (TypeParameterFactory(call="typing.TypeVar"),),
    )
    policy = _policy(profile)
    prefix = (
        "from typing import Callable, TypeVar\n"
        'R = TypeVar("R")\n'
        "def transact(work: Callable[[], R]) -> R:\n"
        "    return work()\n"
    )
    positional_findings, positional_matched = _analyze(
        "Use.py",
        Language.PYTHON,
        prefix + "transact(lambda: None)\n",
        policy,
    )
    assert positional_matched == frozenset({_key("custom-typevar", 0)})
    assert _warnings(policy, positional_matched) == ()
    assert not any(finding.rule == "unused.return" for finding in positional_findings)

    keyword_findings, keyword_matched = _analyze(
        "Use.py",
        Language.PYTHON,
        prefix + "transact(work=lambda: None)\n",
        policy,
    )
    assert keyword_matched == frozenset()
    warnings = _warnings(policy, keyword_matched)
    assert len(warnings) == 1
    assert "type_parameter_factory 'typing.TypeVar'" in warnings[0].message
    assert [finding.line for finding in keyword_findings if finding.rule == "unused.return"] == [5]


def test_python_boundary_exempt_annotations_still_record_external_liveness() -> None:
    profile = _configured(
        "custom-python-boundary",
        "python",
        (
            ErasedType(name="pydantic.JsonValue", evidence="qualified_name"),
            ErasedType(name="JsonValue", evidence="terminal_name"),
            TypeAssertionApi(call="typing.cast"),
        ),
    )
    policy = Policy(
        third_party_modules=("vendor",),
        external_semantics=ExternalSemanticsOptions(
            disable_builtin_profiles=("pydantic",),
            profiles=(profile,),
        ),
    )
    code = (
        "import pydantic\n"
        "from typing import Annotated, cast\n"
        "from vendor import register, send\n"
        "\n"
        "def forward(raw: dict[str, Annotated[pydantic.JsonValue, cast(str, 'tag')]]) -> None:\n"
        "    send(raw)\n"
        "\n"
        "def callback() -> dict[str, Annotated[JsonValue, cast(str, 'tag')]]:\n"
        "    return {}\n"
        "\n"
        "register(callback)\n"
    )
    expected = frozenset(
        {
            _key("custom-python-boundary", 0),
            _key("custom-python-boundary", 1),
            _key("custom-python-boundary", 2),
        }
    )
    findings, matched = _analyze("Use.py", Language.PYTHON, code, policy)
    assert matched == expected
    assert _warnings(policy, matched) == ()
    assert not any(
        finding.rule in {"type.annotation", "type.broad", "type.assertion"} for finding in findings
    )

    unconfigured = _policy(profile, disable=("pydantic",))
    plain_findings, plain_matched = _analyze("Use.py", Language.PYTHON, code, unconfigured)
    assert plain_matched == expected
    assert {"type.annotation", "type.broad", "type.assertion"} <= {
        finding.rule for finding in plain_findings
    }
