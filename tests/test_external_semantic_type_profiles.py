"""Verify Rust and Python external semantic type profiles and liveness boundaries."""

import pytest

from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.diagnostics import Finding
from pluvy.engine import registry
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    EncoderApi,
    ErasedType,
    ExternalDeclaration,
    ExternalProfile,
    ExternalSemanticsOptions,
    TypeAssertionApi,
    TypeParameterFactory,
)
from pluvy.external_semantics.selection import DeclarationKey
from pluvy.languages.rust.paths import RustPathNames
from pluvy.languages.rust.plugin import RustLanguage
from pluvy.languages.rust.semantic_syntax import RustSemanticSyntax
from pluvy.languages.rust.type_syntax import RustTypeChecks
from pluvy.parsing.treesitter import field, walk
from pluvy.policy.models import Policy
from pluvy.policy.validation import external_semantics_warnings
from pluvy.semantics.aliases import QualifiedNames
from pluvy.source import Language, Source

_ORIGIN = "external_semantics/custom.json"
_CUSTOM_SERDE_KEY: DeclarationKey = (_ORIGIN, "custom-serde", 0)
_CUSTOM_TYPING_KEY: DeclarationKey = (_ORIGIN, "custom-typing", 0)
_RUST_PARSER = RustLanguage().parser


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


def _serde_profile() -> ConfiguredExternalProfile:
    return _configured(
        "custom-serde",
        "rust",
        (
            ErasedType(
                name="serde_json::Value",
                aliases=("serde_json::value::Value",),
            ),
        ),
    )


def _analyze(
    filename: str,
    language: Language,
    code: str,
    policy: Policy,
) -> tuple[tuple[Finding, ...], frozenset[DeclarationKey]]:
    source = Source(filename, code.encode(), language)
    session = AnalysisSession(policy)
    findings = registry().analyze_sources((source,), policy, session=session)
    return findings, session.external_semantic_usage.matched()


def _broad(findings: tuple[Finding, ...]) -> tuple[Finding, ...]:
    return tuple(finding for finding in findings if finding.rule == "type.broad")


def _serde_policy_cases() -> tuple[tuple[Policy, frozenset[DeclarationKey], bool], ...]:
    disabled = Policy(
        external_semantics=ExternalSemanticsOptions(disable_builtin_profiles=("serde-json",))
    )
    custom = _policy(_serde_profile(), disable=("serde-json",))
    return (
        (Policy(), frozenset(), True),
        (disabled, frozenset(), False),
        (custom, frozenset({_CUSTOM_SERDE_KEY}), True),
    )


@pytest.mark.parametrize("path", ["serde_json::Value", "serde_json::value::Value"])
def test_rust_serde_json_profile_reports_canonical_erased_type(path: str) -> None:
    code = f"fn erased(value: {path}) {{}}\n"
    findings, matched = _analyze("Use.rs", Language.RUST, code, Policy())
    assert [finding.message for finding in _broad(findings)] == [
        "Use a concrete contract instead of serde_json::Value"
    ]
    assert matched == frozenset()


def test_rust_custom_serde_profile_shares_alias_liveness_key() -> None:
    policy = _policy(_serde_profile(), disable=("serde-json",))
    code = "fn direct(value: serde_json::Value) {}\nfn alias(value: serde_json::value::Value) {}\n"
    findings, matched = _analyze("Use.rs", Language.RUST, code, policy)
    assert [finding.message for finding in _broad(findings)] == [
        "Use a concrete contract instead of serde_json::Value",
        "Use a concrete contract instead of serde_json::Value",
    ]
    assert matched == frozenset({_CUSTOM_SERDE_KEY})


@pytest.mark.parametrize(
    ("policy", "matched_keys", "recognized"),
    _serde_policy_cases(),
    ids=("enabled", "disabled", "custom"),
)
def test_rust_dictionary_and_type_broad_agree_on_the_same_syntax_node(
    policy: Policy,
    matched_keys: frozenset[DeclarationKey],
    recognized: bool,
) -> None:
    code = (
        "use serde_json::Value;\n"
        "fn imported(value: Value) {}\n"
        "fn direct(value: serde_json::Value) {}\n"
        "fn alias(value: serde_json::value::Value) {}\n"
    )
    source = Source("Use.rs", code.encode(), Language.RUST)
    session = AnalysisSession(policy)
    session.prepare(
        (source,),
        {Language.RUST: SemanticBinding(_RUST_PARSER, RustSemanticSyntax())},
    )
    context = session.context(source, _RUST_PARSER)
    checks = RustTypeChecks(context, QualifiedNames(context.require_index(), RustPathNames()))
    syntax = RustSemanticSyntax()
    nodes = tuple(
        node
        for node in walk(context.root)
        if node.parent is not None
        and node.parent.type == "parameter"
        and field(node.parent, "type") == node
    )
    assert len(nodes) == 3
    for node in nodes:
        issue = checks.issue(node, source)
        dictionary = syntax.dictionary(node, context)
        assert (issue is not None) is recognized
        assert dictionary is recognized
        if issue is not None:
            assert issue == (
                "type.broad",
                "Use a concrete contract instead of serde_json::Value",
            )
    assert session.external_semantic_usage.matched() == matched_keys


def test_rust_disabled_serde_profile_removes_broad_and_custom_restores_it() -> None:
    code = "fn erased(value: serde_json::Value) {}\n"
    disabled_findings, disabled_matched = _analyze(
        "Use.rs",
        Language.RUST,
        code,
        _policy(disable=("serde-json",)),
    )
    assert _broad(disabled_findings) == ()
    assert disabled_matched == frozenset()
    custom_findings, custom_matched = _analyze(
        "Use.rs",
        Language.RUST,
        code,
        _policy(_serde_profile(), disable=("serde-json",)),
    )
    assert [finding.message for finding in _broad(custom_findings)] == [
        "Use a concrete contract instead of serde_json::Value"
    ]
    assert custom_matched == frozenset({_CUSTOM_SERDE_KEY})


@pytest.mark.parametrize(
    ("code", "rule", "message"),
    [
        pytest.param(
            "use std::any::Any;\nfn erased(value: Box<dyn Any>) {}\n",
            "type.broad",
            "Use a concrete contract instead of dyn Any",
            id="dyn-any",
        ),
        pytest.param(
            "fn cast(count: usize) { let raw = count as *const u8; }\n",
            "type.assertion",
            "Preserve or validate the contract instead of casting to *const u8",
            id="pointer-cast",
        ),
        pytest.param(
            "fn cast(bits: u32) -> f32 { unsafe { std::mem::transmute::<u32, f32>(bits) } }\n",
            "type.assertion",
            "Preserve or validate the contract instead of transmuting it",
            id="transmute",
        ),
    ],
)
def test_rust_standard_library_type_checks_remain_unchanged(
    code: str,
    rule: str,
    message: str,
) -> None:
    findings, matched = _analyze("Use.rs", Language.RUST, code, Policy())
    assert [(finding.rule, finding.message) for finding in findings if finding.rule == rule] == [
        (rule, message)
    ]
    assert matched == frozenset()


def test_python_pydantic_jsonvalue_qualified_annotation_messages() -> None:
    code = "import pydantic\n\ndef read(value: pydantic.JsonValue) -> None:\n    pass\n"
    findings, matched = _analyze("Use.py", Language.PYTHON, code, Policy())
    assert [finding.message for finding in findings if finding.rule == "type.annotation"] == [
        "Preserve a concrete contract instead of JsonValue"
    ]
    assert [finding.message for finding in _broad(findings)] == [
        "Do not erase contracts with pydantic.JsonValue"
    ]
    assert matched == frozenset()


def test_python_bare_terminal_names_and_basemodel_class_reference() -> None:
    code = (
        "def accepts_json(value: JsonValue) -> None:\n"
        "    pass\n\n"
        "def accepts_model(value: BaseModel) -> None:\n"
        "    pass\n\n"
        "class Item(BaseModel):\n"
        "    name: str\n"
    )
    findings, matched = _analyze("Use.py", Language.PYTHON, code, Policy())
    assert [finding.message for finding in findings if finding.rule == "type.annotation"] == [
        "Preserve a concrete contract instead of JsonValue",
        "Preserve a concrete contract instead of BaseModel",
    ]
    assert _broad(findings) == ()
    assert matched == frozenset()


def test_python_pydantic_member_encoding_follows_profile_toggle() -> None:
    code = "first = ADAPTER.dump_json(item)\nsecond = item.model_dump_json()\n"
    findings, matched = _analyze("Use.py", Language.PYTHON, code, Policy())
    broad = _broad(findings)
    assert len(broad) == 2
    assert "dump_json" in broad[0].message
    assert "model_dump_json" in broad[1].message
    assert matched == frozenset()
    disabled_findings, disabled_matched = _analyze(
        "Use.py",
        Language.PYTHON,
        code,
        _policy(disable=("pydantic",)),
    )
    assert _broad(disabled_findings) == ()
    assert disabled_matched == frozenset()


@pytest.mark.parametrize(
    ("code", "annotation_message"),
    [
        pytest.param(
            "import typing_extensions\nprint(typing_extensions.Any)\n",
            None,
            id="reference",
        ),
        pytest.param(
            "import typing_extensions\n\n"
            "def read(value: typing_extensions.Any) -> None:\n"
            "    pass\n",
            "Preserve a concrete contract instead of Any",
            id="annotation",
        ),
    ],
)
def test_python_typing_extensions_any_markers(
    code: str,
    annotation_message: str | None,
) -> None:
    findings, matched = _analyze("Use.py", Language.PYTHON, code, Policy())
    annotation_messages = [
        finding.message for finding in findings if finding.rule == "type.annotation"
    ]
    assert annotation_messages == ([] if annotation_message is None else [annotation_message])
    assert [finding.message for finding in _broad(findings)] == [
        "Do not erase contracts with typing_extensions.Any"
    ]
    assert matched == frozenset()


def test_python_typing_extensions_cast_remains_assertion() -> None:
    code = "import typing_extensions\nraw = 'x'\nvalue = typing_extensions.cast(str, raw)\n"
    findings, matched = _analyze("Use.py", Language.PYTHON, code, Policy())
    assertions = [finding.message for finding in findings if finding.rule == "type.assertion"]
    assert assertions == ["Do not bypass typing with typing_extensions.cast"]
    assert matched == frozenset()


def test_python_typing_extensions_typevar_proves_generic_results() -> None:
    code = (
        "from typing import Callable\n"
        "import typing_extensions\n"
        "R = typing_extensions.TypeVar('R')\n"
        "def transact(work: Callable[[], R]) -> R:\n"
        "    return work()\n"
        "transact(lambda: None)\n"
        "transact(lambda: 42)\n"
    )
    findings, matched = _analyze("Use.py", Language.PYTHON, code, Policy())
    assert [finding.line for finding in findings if finding.rule == "unused.return"] == [7]
    assert matched == frozenset()


def test_python_disabled_typing_extensions_removes_markers_and_inference() -> None:
    disabled = _policy(disable=("typing-extensions",))
    reference_code = "import typing_extensions\nprint(typing_extensions.Any)\n"
    reference_findings, reference_matched = _analyze(
        "Use.py",
        Language.PYTHON,
        reference_code,
        disabled,
    )
    assert _broad(reference_findings) == ()
    assert reference_matched == frozenset()

    standard_code = "from typing import Any\ndef read(value: Any) -> None:\n    pass\n"
    standard_findings, standard_matched = _analyze(
        "Use.py",
        Language.PYTHON,
        standard_code,
        disabled,
    )
    assert [
        finding.message for finding in standard_findings if finding.rule == "type.annotation"
    ] == ["Preserve a concrete contract instead of Any"]
    assert standard_matched == frozenset()

    cast_code = "import typing_extensions\nraw = 'x'\nvalue = typing_extensions.cast(str, raw)\n"
    cast_findings, cast_matched = _analyze("Use.py", Language.PYTHON, cast_code, disabled)
    assert not any(finding.rule == "type.assertion" for finding in cast_findings)
    assert cast_matched == frozenset()

    typevar_code = (
        "from typing import Callable\n"
        "import typing_extensions\n"
        "R = typing_extensions.TypeVar('R')\n"
        "def transact(work: Callable[[], R]) -> R:\n"
        "    return work()\n"
        "transact(lambda: None)\n"
    )
    typevar_findings, typevar_matched = _analyze(
        "Use.py",
        Language.PYTHON,
        typevar_code,
        disabled,
    )
    assert [finding.line for finding in typevar_findings if finding.rule == "unused.return"] == [6]
    assert typevar_matched == frozenset()


def test_python_custom_typing_extensions_replacement_restores_all_three() -> None:
    profile = _configured(
        "custom-typing",
        "python",
        (
            ErasedType(name="typing_extensions.Any"),
            TypeParameterFactory(call="typing_extensions.TypeVar"),
            TypeAssertionApi(call="typing_extensions.cast"),
        ),
    )
    policy = _policy(profile, disable=("typing-extensions",))
    code = (
        "from typing import Callable\n"
        "import typing_extensions\n"
        "R = typing_extensions.TypeVar('R')\n"
        "def transact(work: Callable[[], R]) -> R:\n"
        "    return work()\n"
        "transact(lambda: None)\n"
        "raw = 'x'\n"
        "value: typing_extensions.Any = typing_extensions.cast(str, raw)\n"
    )
    findings, matched = _analyze("Use.py", Language.PYTHON, code, policy)
    rules = {finding.rule for finding in findings}
    assert {"type.annotation", "type.broad", "type.assertion"} <= rules
    assert not any(finding.rule == "unused.return" for finding in findings)
    assert matched == frozenset(
        {
            _CUSTOM_TYPING_KEY,
            (_ORIGIN, "custom-typing", 1),
            (_ORIGIN, "custom-typing", 2),
        }
    )
    assert external_semantics_warnings(policy, matched) == ()


def test_python_attribute_member_is_not_a_standalone_external_reference() -> None:
    profile = _configured(
        "custom-attribute",
        "python",
        (ErasedType(name="vendor.Raw"),),
    )
    policy = _policy(profile)
    code = "from vendor import Raw\nimport other\nvalue: other.Raw\n"
    findings, matched = _analyze("Use.py", Language.PYTHON, code, policy)
    assert not any(finding.rule in {"type.annotation", "type.broad"} for finding in findings)
    assert matched == frozenset()
    warnings = external_semantics_warnings(policy, matched)
    assert [(warning.rule, warning.path, warning.line) for warning in warnings] == [
        ("policy.external_semantics", _ORIGIN, 1)
    ]
    assert "erased_type 'vendor.Raw'" in warnings[0].message


def test_python_forward_annotation_records_external_liveness_match() -> None:
    profile = _configured(
        "custom-forward",
        "python",
        (ErasedType(name="my_types.Any"),),
    )
    policy = _policy(profile)
    code = 'import my_types\nvalue: "my_types.Any"\n'
    findings, matched = _analyze("Use.py", Language.PYTHON, code, policy)
    assert [finding.message for finding in findings if finding.rule == "type.annotation"] == [
        "Preserve a concrete contract instead of Any"
    ]
    assert matched == frozenset({(_ORIGIN, "custom-forward", 0)})
    assert external_semantics_warnings(policy, matched) == ()


def test_python_qualified_and_terminal_declarations_record_both_keys() -> None:
    profile = _configured(
        "custom-dual",
        "python",
        (
            ErasedType(name="vendor.Raw", evidence="qualified_name"),
            ErasedType(name="Raw", evidence="terminal_name"),
        ),
    )
    policy = _policy(profile)
    code = "import vendor\nvalue: vendor.Raw\n"
    findings, matched = _analyze("Use.py", Language.PYTHON, code, policy)
    assert len([finding for finding in findings if finding.rule == "type.annotation"]) == 1
    assert matched == frozenset(
        {
            (_ORIGIN, "custom-dual", 0),
            (_ORIGIN, "custom-dual", 1),
        }
    )
    assert external_semantics_warnings(policy, matched) == ()


def test_python_custom_declarations_matching_standard_library_names_record() -> None:
    profile = _configured(
        "custom-standard",
        "python",
        (
            ErasedType(name="typing.Any"),
            TypeAssertionApi(call="typing.cast"),
        ),
    )
    policy = _policy(profile)
    code = "import typing\nvalue: typing.Any = typing.cast(str, raw)\n"
    findings, matched = _analyze("Use.py", Language.PYTHON, code, policy)
    assert any(finding.rule == "type.broad" for finding in findings)
    assert any(
        finding.rule == "type.assertion"
        and finding.message == "Do not bypass typing with typing.cast"
        for finding in findings
    )
    assert matched == frozenset(
        {
            (_ORIGIN, "custom-standard", 0),
            (_ORIGIN, "custom-standard", 1),
        }
    )
    assert external_semantics_warnings(policy, matched) == ()


def test_python_nested_attribute_receiver_still_reports_broad_marker() -> None:
    findings, matched = _analyze(
        "Use.py",
        Language.PYTHON,
        "value: Data.Box[object].Item\n",
        Policy(),
    )
    assert [finding.message for finding in findings if finding.rule == "type.annotation"] == [
        "Preserve a concrete contract instead of object"
    ]
    assert matched == frozenset()


@pytest.mark.parametrize(
    ("code", "argument_count", "recognized"),
    [
        pytest.param(
            "import codec\nvalue = codec.encode(x for x in items)\n",
            1,
            True,
            id="generator-one-argument",
        ),
        pytest.param(
            "import codec\nvalue = codec.encode((x for x in items))\n",
            1,
            True,
            id="parenthesized-generator-one-argument",
        ),
        pytest.param(
            "import codec\nvalue = codec.encode(x for x in items)\n",
            2,
            False,
            id="generator-two-arguments",
        ),
        pytest.param(
            "import codec\nvalue = codec.encode((x for x in items))\n",
            2,
            False,
            id="parenthesized-generator-two-arguments",
        ),
    ],
)
def test_python_generator_expression_counts_as_one_encoder_argument(
    code: str,
    argument_count: int,
    recognized: bool,
) -> None:
    profile = _configured(
        "custom-python-codec",
        "python",
        (EncoderApi(call="codec.encode", argument_count=argument_count),),
    )
    findings, matched = _analyze("Use.py", Language.PYTHON, code, _policy(profile))
    broad = _broad(findings)
    if recognized:
        assert len(broad) == 1
        assert "codec.encode" in broad[0].message
        assert matched == frozenset({(_ORIGIN, "custom-python-codec", 0)})
    else:
        assert broad == ()
        assert matched == frozenset()
