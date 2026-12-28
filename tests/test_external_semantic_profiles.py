"""Validate external semantic profile contracts, compilation and resource catalogs."""

import importlib.resources
from collections.abc import Iterator
from pathlib import Path
from types import MappingProxyType

import pytest
from pydantic import ValidationError

import pluvy.external_semantics.catalog as catalog_module
from pluvy.analysis.context import TreeContext
from pluvy.analysis.session import AnalysisSession
from pluvy.diagnostics import AnalysisError
from pluvy.external_semantics.catalog import ExternalSemanticCatalog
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
    SiblingMethodReference,
    TypeAssertionApi,
    TypeParameterFactory,
)
from pluvy.external_semantics.selection import (
    DeclarationKey,
    ExternalSemantics,
    ExternalSemanticUsage,
)
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Policy, PolicyDocument
from pluvy.policy.validation import external_semantics_warnings
from pluvy.source import Language, Source

_LANGUAGES = (
    Language.PYTHON,
    Language.GO,
    Language.JAVA,
    Language.JAVASCRIPT,
    Language.TYPESCRIPT,
    Language.TSX,
    Language.RUST,
)


def _profile(
    identifier: str,
    *,
    language: str = "java",
    annotation: str = "example.Annotation",
) -> ExternalProfile:
    return ExternalProfile(
        schema_version=1,
        id=identifier,
        languages=(language,),
        declarations=(SiblingMethodReference(annotation=annotation, argument="value"),),
    )


def _configured(
    identifier: str,
    *,
    origin: str | None = "external_semantics/custom.json",
    language: str = "java",
    annotation: str = "example.Annotation",
) -> ConfiguredExternalProfile:
    return ConfiguredExternalProfile(
        profile=_profile(identifier, language=language, annotation=annotation),
        origin=origin,
    )


def _options(
    profiles: tuple[ConfiguredExternalProfile, ...] = (),
    disable: tuple[str, ...] = (),
) -> ExternalSemanticsOptions:
    return ExternalSemanticsOptions(
        disable_builtin_profiles=disable,
        profiles=profiles,
    )


def _declaration_profile(
    identifier: str,
    declarations: tuple[ExternalDeclaration, ...],
    *,
    language: str = "java",
) -> ExternalProfile:
    return ExternalProfile(
        schema_version=1,
        id=identifier,
        languages=(language,),
        declarations=declarations,
    )


def _configured_declarations(
    identifier: str,
    declarations: tuple[ExternalDeclaration, ...],
    *,
    origin: str | None = "external_semantics/custom.json",
    language: str = "java",
) -> ConfiguredExternalProfile:
    return ConfiguredExternalProfile(
        profile=_declaration_profile(identifier, declarations, language=language),
        origin=origin,
    )


@pytest.fixture(autouse=True)
def _guard_catalog_cache() -> Iterator[None]:
    catalog_module._builtin_catalog.cache_clear()
    try:
        yield
    finally:
        catalog_module._builtin_catalog.cache_clear()


def _use_resource_root(monkeypatch: pytest.MonkeyPatch, package: Path) -> None:
    def fake_files(name: str) -> Path:
        assert name == "pluvy.external_semantics"
        return package

    monkeypatch.setattr(importlib.resources, "files", fake_files)


def _semantics_error(policy: Policy) -> str:
    try:
        semantics = ExternalSemantics.from_policy(policy)
    except ValueError as error:
        return str(error)
    raise AssertionError(f"expected external semantic failure, got {semantics!r}")


def _catalog_error() -> str:
    try:
        catalog = ExternalSemanticCatalog.builtin()
    except ValueError as error:
        return str(error)
    raise AssertionError(f"expected catalog failure, got {catalog!r}")


def _context_semantics_error(context: TreeContext) -> str:
    try:
        semantics = context.require_external_semantics()
    except AnalysisError as error:
        return str(error)
    raise AssertionError(f"expected context failure, got {semantics!r}")


def test_builtin_junit5_profile_compiles_for_all_seven_languages() -> None:
    semantics = ExternalSemantics.from_policy(Policy())
    references = semantics.for_language(Language.JAVA).sibling_method_references
    assert len(references) == 1
    reference = references[0]
    assert reference.key is None
    assert reference.declaration.kind == "sibling_method_reference"
    assert reference.declaration.annotation == "org.junit.jupiter.params.provider.MethodSource"
    assert reference.declaration.argument == "value"
    assert reference.declaration.default_to_annotated_name is True
    assert reference.declaration.target == "sibling_method"
    for lang in _LANGUAGES:
        view = semantics.for_language(lang)
        expected = 1 if lang is Language.JAVA else 0
        assert len(view.sibling_method_references) == expected
    assert semantics.for_language(Language("kotlin")).sibling_method_references == ()


_SIBLING_DECLARATION = '{"kind":"sibling_method_reference","annotation":"a.A","argument":"value"}'


def _profile_json(
    declarations: str = _SIBLING_DECLARATION,
    *,
    schema_version: str = "1",
    identifier: str = "custom",
    languages: str = '["java"]',
    extra: str = "",
) -> str:
    return (
        f'{{"schema_version":{schema_version},"id":"{identifier}",'
        f'"languages":{languages}{extra},"declarations":[{declarations}]}}'
    )


@pytest.mark.parametrize(
    "payload",
    (
        _profile_json(schema_version="2"),
        _profile_json(schema_version="true"),
        _profile_json(schema_version="1.0"),
        _profile_json(identifier="Custom"),
        _profile_json(languages="[]"),
        _profile_json(languages='["java","java"]'),
        _profile_json(languages='["c++"]'),
        _profile_json(""),
        _profile_json('{"kind":"sibling_method_reference","annotation":"","argument":"value"}'),
        _profile_json('{"kind":"sibling_method_reference","annotation":"a A","argument":"value"}'),
        _profile_json('{"kind":"sibling_method_reference","annotation":"a.*","argument":"value"}'),
        _profile_json(
            '{"kind":"sibling_method_reference","annotation":"Factory","argument":"value"}'
        ),
        _profile_json('{"kind":"sibling_method_reference","annotation":"a..A","argument":"value"}'),
        _profile_json('{"kind":"sibling_method_reference","annotation":".a.A","argument":"value"}'),
        _profile_json('{"kind":"sibling_method_reference","annotation":"a.A.","argument":"value"}'),
        _profile_json('{"kind":"sibling_method_reference","annotation":"a.A","argument":""}'),
        _profile_json('{"kind":"other","annotation":"a.A","argument":"value"}'),
        _profile_json(
            '{"kind":"sibling_method_reference","annotation":"a.A","argument":"value",'
            '"default_to_annotated_name":"true"}'
        ),
        _profile_json(extra=',"extra":1'),
        _profile_json('{"annotation":"a.A","argument":"value"}'),
        _profile_json('{"call":"example.Api.encode"}'),
        _profile_json('{"kind":"unknown","call":"example.Api.encode"}'),
        _profile_json('{"kind":"field_consumer","call":"example.Api.consume","consumption":"xml"}'),
        _profile_json('{"kind":"encoder_api","call":"example.Api.encode","argument_count":-1}'),
        _profile_json('{"kind":"encoder_api","call":"example.Api.encode","argument_count":"1"}'),
        _profile_json('{"kind":"encoder_api","call":"a:::b"}'),
        _profile_json('{"kind":"encoder_api","call":"a.:b"}'),
        _profile_json('{"kind":"member_encoder","member_name":"bad-name"}'),
        _profile_json('{"kind":"erased_type","name":"Factory"}'),
        _profile_json('{"kind":"erased_type","name":"example.Value","aliases":["example.Value"]}'),
        _profile_json('{"kind":"erased_type","name":"example.Value","aliases":["a.B","a.B"]}'),
        _profile_json('{"kind":"erased_type","name":"example.Value","aliases":["Factory"]}'),
        _profile_json('{"kind":"erased_type","name":"bad-name","evidence":"terminal_name"}'),
        _profile_json(
            '{"kind":"erased_type","name":"BaseModel","evidence":"terminal_name",'
            '"aliases":["example.BaseModel"]}'
        ),
        _profile_json('{"kind":"decoder_api","call":"Factory"}'),
        _profile_json('{"kind":"type_assertion_api","call":"example.Api.cast","extra":1}'),
    ),
)
def test_invalid_profile_documents_are_rejected(payload: str) -> None:
    with pytest.raises(ValidationError):
        ExternalProfile.model_validate_json(payload)


def test_document_rejects_inline_profiles_while_policy_runtime_accepts_them() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        PolicyDocument.model_validate_json('{"external_semantics":{"profiles":[]}}')
    document = PolicyDocument.model_validate_json(
        '{"external_semantics":{"disable_builtin_profiles":["junit5"]}}'
    )
    assert document.external_semantics.disable_builtin_profiles == ("junit5",)
    profile = _configured("custom")
    policy = Policy(external_semantics=_options((profile,)))
    assert policy.external_semantics.profiles == (profile,)


def test_with_profiles_shares_validated_values() -> None:
    profile = _profile("custom")
    profiles = (
        ConfiguredExternalProfile(profile=profile, origin="external_semantics/custom.json"),
    )
    document = PolicyDocument.model_validate_json(
        '{"include":["app.py"],"exclude":["generated/*"],"third_party_modules":["vendor"],'
        '"external_semantics":{"disable_builtin_profiles":["junit5"]}}'
    )
    policy = document.with_profiles(profiles)
    assert policy.include == document.include
    assert policy.exclude == document.exclude
    assert policy.third_party_modules == document.third_party_modules
    assert policy.checkers == document.checkers
    assert policy.external_semantics.profiles == profiles
    assert (
        policy.external_semantics.disable_builtin_profiles
        == document.external_semantics.disable_builtin_profiles
    )
    assert policy.external_semantics.profiles[0].profile == profile


def test_runtime_policy_serializes_without_profiles(tmp_path: Path) -> None:
    profile = _configured("custom")
    populated_path = Path(tmp_path / "populated.json")
    populated_path.write_text(
        Policy(external_semantics=_options((profile,))).model_dump_json(by_alias=True)
    )
    populated_text = populated_path.read_text()
    assert '"profiles"' not in populated_text
    document = PolicyDocument.model_validate_json(populated_text)
    assert document.external_semantics.disable_builtin_profiles == ()
    empty_path = Path(tmp_path / "empty.json")
    empty_path.write_text(Policy().model_dump_json())
    assert '"profiles"' not in empty_path.read_text()
    assert PolicyDocument.model_validate_json(empty_path.read_text()) == PolicyDocument()


def test_disable_builtin_profiles_filters_and_unknown_identifier_fails_closed() -> None:
    disabled = Policy(external_semantics=_options(disable=("junit5",)))
    assert (
        ExternalSemantics.from_policy(disabled)
        .for_language(Language.JAVA)
        .sibling_method_references
        == ()
    )
    replacement = Policy(
        external_semantics=_options(
            profiles=(
                _configured(
                    "junit5",
                    origin="external_semantics/junit5.json",
                    annotation="example.Replacement",
                ),
            ),
            disable=("junit5",),
        )
    )
    references = (
        ExternalSemantics.from_policy(replacement)
        .for_language(Language.JAVA)
        .sibling_method_references
    )
    assert [reference.declaration.annotation for reference in references] == ["example.Replacement"]
    assert references[0].key == ("external_semantics/junit5.json", "junit5", 0)
    unknown = Policy(external_semantics=_options(disable=("missing",)))
    assert "Unknown built-in external semantic profile" in _semantics_error(unknown)


def test_duplicate_custom_identifiers_and_builtin_identifier_conflicts_fail_closed() -> None:
    duplicate = Policy(
        external_semantics=_options(
            profiles=(
                _configured("custom"),
                _configured("custom", annotation="example.Other"),
            )
        )
    )
    assert "Duplicate external semantic profile identifier" in _semantics_error(duplicate)
    builtin_conflict = Policy(external_semantics=_options(profiles=(_configured("junit5"),)))
    assert "conflicts with enabled built-in" in _semantics_error(builtin_conflict)


def test_conflicting_semantic_keys_fail_closed_but_languages_stay_separate() -> None:
    conflict = Policy(
        external_semantics=_options(
            profiles=(
                _configured(
                    "first",
                    origin="external_semantics/first.json",
                    annotation="example.Shared",
                ),
                _configured(
                    "second",
                    origin="external_semantics/second.json",
                    annotation="example.Shared",
                ),
            )
        )
    )
    assert "Conflicting external semantic declaration" in _semantics_error(conflict)
    separated = Policy(
        external_semantics=_options(
            profiles=(
                _configured(
                    "java-profile",
                    origin="external_semantics/java-profile.json",
                    language="java",
                    annotation="example.Shared",
                ),
                _configured(
                    "python-profile",
                    origin="external_semantics/python-profile.json",
                    language="python",
                    annotation="example.Shared",
                ),
            ),
            disable=("junit5",),
        )
    )
    semantics = ExternalSemantics.from_policy(separated)
    assert len(semantics.for_language(Language.JAVA).sibling_method_references) == 1
    assert len(semantics.for_language(Language.PYTHON).sibling_method_references) == 1


def test_custom_profile_keys_track_origin_and_open_language_views() -> None:
    profile = ExternalProfile(
        schema_version=1,
        id="custom",
        languages=("java",),
        declarations=(
            SiblingMethodReference(annotation="example.First", argument="value"),
            SiblingMethodReference(annotation="example.Second", argument="value"),
        ),
    )
    memory = _configured(
        "kotlin-profile",
        origin=None,
        language="kotlin",
        annotation="example.Kotlin",
    )
    policy = Policy(
        external_semantics=_options(
            profiles=(
                ConfiguredExternalProfile(
                    profile=profile,
                    origin="external_semantics/custom.json",
                ),
                memory,
            ),
            disable=("junit5",),
        )
    )
    semantics = ExternalSemantics.from_policy(policy)
    assert Language.JAVA in semantics._views
    assert Language("kotlin") in semantics._views
    references = semantics.for_language(Language.JAVA).sibling_method_references
    assert [reference.key for reference in references] == [
        ("external_semantics/custom.json", "custom", 0),
        ("external_semantics/custom.json", "custom", 1),
    ]
    assert [reference.declaration.annotation for reference in references] == [
        "example.First",
        "example.Second",
    ]
    kotlin = semantics.for_language(Language("kotlin")).sibling_method_references
    assert len(kotlin) == 1
    assert kotlin[0].key is None
    assert kotlin[0].declaration.annotation == "example.Kotlin"


def test_usage_records_independent_session_keys() -> None:
    first: DeclarationKey = ("external_semantics/a.json", "a", 0)
    second: DeclarationKey = ("external_semantics/b.json", "b", 0)
    usage = ExternalSemanticUsage()
    assert usage.matched() == frozenset()
    usage.record(first)
    usage.record(first)
    other = ExternalSemanticUsage()
    other.record(second)
    assert usage.matched() == frozenset({first})
    assert other.matched() == frozenset({second})


def test_tree_context_requires_external_semantics_and_usage_wiring() -> None:
    source = Source("app.py", b"value = 1\n", Language.PYTHON)
    context = TreeContext(source, tree_parser(Language.PYTHON).tree(source), Policy())
    assert "External semantics" in _context_semantics_error(context)
    with pytest.raises(AnalysisError, match="External semantic usage"):
        context.record_external_semantic_match(("external_semantics/a.json", "a", 0))


def test_analysis_session_attaches_external_semantics_and_usage() -> None:
    session = AnalysisSession(Policy())
    source = Source("app.py", b"value = 1\n", Language.PYTHON)
    context = session.context(source, tree_parser(Language.PYTHON))
    semantics = context.require_external_semantics()
    assert semantics is session.external_semantics
    assert context.external_semantic_usage is session.external_semantic_usage
    key: DeclarationKey = ("external_semantics/custom.json", "custom", 0)
    context.record_external_semantic_match(key)
    assert session.external_semantic_usage.matched() == frozenset({key})


def test_catalog_missing_profiles_directory_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    package = tmp_path / "package"
    package.mkdir()
    _use_resource_root(monkeypatch, package)
    assert "directory is missing" in _catalog_error()


def test_catalog_corrupt_profile_resource_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    package = tmp_path / "package"
    profiles = package / "profiles"
    profiles.mkdir(parents=True)
    (profiles / "broken.json").write_text("{")
    _use_resource_root(monkeypatch, package)
    assert "Invalid external semantic profile resource" in _catalog_error()


def test_catalog_empty_profiles_directory_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    package = tmp_path / "package"
    profiles = package / "profiles"
    profiles.mkdir(parents=True)
    _use_resource_root(monkeypatch, package)
    assert "missing" in _catalog_error()


def test_catalog_filename_and_id_mismatch_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    package = tmp_path / "package"
    profiles = package / "profiles"
    profiles.mkdir(parents=True)
    (profiles / "custom.json").write_text(
        '{"schema_version":1,"id":"other","languages":["java"],'
        '"declarations":[{"kind":"sibling_method_reference",'
        '"annotation":"example.A","argument":"value"}]}'
    )
    _use_resource_root(monkeypatch, package)
    assert "does not match id" in _catalog_error()


def test_catalog_rejects_duplicate_identifiers_and_sorts_profiles() -> None:
    alpha = _profile("alpha")
    zeta = _profile("zeta")
    catalog = ExternalSemanticCatalog(profiles=(zeta, alpha))
    assert [profile.id for profile in catalog.profiles] == ["alpha", "zeta"]
    with pytest.raises(ValueError, match="Duplicate built-in external semantic profile"):
        ExternalSemanticCatalog(profiles=(alpha, alpha))


def _policy(
    profiles: tuple[ConfiguredExternalProfile, ...] = (),
    disable: tuple[str, ...] = (),
) -> Policy:
    return Policy(external_semantics=_options(profiles=profiles, disable=disable))


@pytest.mark.parametrize(
    "call", ("k8s.io/apimachinery/runtime.ToUnstructured", "std::fs::write", "a.B")
)
def test_qualified_api_names_accept_language_spellings(call: str) -> None:
    assert FieldConsumer(call=call).call == call


@pytest.mark.parametrize(
    "call", ("", "Factory", ".a.A", "a..A", "a A", "a.*", "a.?", "a.[A]", "a::", "::a")
)
def test_qualified_api_names_reject_invalid_spellings(call: str) -> None:
    with pytest.raises(ValidationError):
        FieldConsumer(call=call)


@pytest.mark.parametrize("member_name", ("model_dump_json", "_private", "$value", "A1"))
def test_member_names_accept_identifiers(member_name: str) -> None:
    assert MemberEncoder(member_name=member_name).member_name == member_name


@pytest.mark.parametrize(
    "member_name", ("", "1model", "model-dump", "model.dump", "model dump", "model?")
)
def test_member_names_reject_non_identifiers(member_name: str) -> None:
    with pytest.raises(ValidationError):
        MemberEncoder(member_name=member_name)


def test_new_declarations_construct_with_typed_defaults() -> None:
    erased = ErasedType(name="example.Value", aliases=("example.value::Value",))
    field_consumer = FieldConsumer(call="example.Api.consume")
    encoder = EncoderApi(call="example.Api.encode")
    assert (field_consumer.kind, field_consumer.consumption) == ("field_consumer", "json")
    assert (encoder.kind, encoder.argument_count) == ("encoder_api", None)
    assert EncoderApi(call="example.Api.encode", argument_count=0).argument_count == 0
    assert MemberEncoder(member_name="dump_json").kind == "member_encoder"
    assert DecoderApi(call="example.Api.decode").kind == "decoder_api"
    assert (erased.evidence, erased.aliases) == ("qualified_name", ("example.value::Value",))
    terminal = ErasedType(name="BaseModel", evidence="terminal_name")
    assert (terminal.evidence, terminal.aliases) == ("terminal_name", ())
    assert TypeParameterFactory(call="example.Api.TypeVar").kind == "type_parameter_factory"
    assert TypeAssertionApi(call="example.Api.cast").kind == "type_assertion_api"


def test_profile_parses_mixed_discriminated_declaration_kinds() -> None:
    profile = ExternalProfile.model_validate_json(
        '{"schema_version":1,"id":"mixed","languages":["java"],"declarations":['
        '{"kind":"sibling_method_reference","annotation":"example.A","argument":"value"},'
        '{"kind":"field_consumer","call":"example.Api.consume"},'
        '{"kind":"encoder_api","call":"example.Api.encode","argument_count":1},'
        '{"kind":"member_encoder","member_name":"dump_json"},'
        '{"kind":"decoder_api","call":"example.Api.decode"},'
        '{"kind":"erased_type","name":"example.Value","aliases":["example.value::Value"]},'
        '{"kind":"type_parameter_factory","call":"example.Api.TypeVar"},'
        '{"kind":"type_assertion_api","call":"example.Api.cast"}]}'
    )
    kinds = ",".join(declaration.kind for declaration in profile.declarations)
    assert kinds == (
        "sibling_method_reference,field_consumer,encoder_api,member_encoder,"
        "decoder_api,erased_type,type_parameter_factory,type_assertion_api"
    )


def test_builtin_external_profiles_compile_typed_indexes() -> None:
    semantics = ExternalSemantics.from_policy(Policy())
    k8s_call = "k8s.io/apimachinery/pkg/runtime.DefaultUnstructuredConverter.ToUnstructured"
    go = semantics.for_language(Language.GO)
    assert set(go.field_consumers) == {k8s_call}
    k8s = go.field_consumers[k8s_call]
    assert k8s.key is None
    assert k8s.declaration == FieldConsumer(call=k8s_call)
    java = semantics.for_language(Language.JAVA)
    gson_encode = "com.google.gson.Gson.toJson"
    gson_decode = "com.google.gson.Gson.fromJson"
    jackson = "com.fasterxml.jackson.databind.ObjectMapper."
    assert set(java.encoder_apis) == {
        gson_encode,
        f"{jackson}writeValueAsBytes",
        f"{jackson}writeValueAsString",
    }
    assert set(java.decoder_apis) == {
        gson_decode,
        f"{jackson}readTree",
        f"{jackson}readValue",
    }
    assert java.encoder_apis[gson_encode].declaration == EncoderApi(
        call=gson_encode,
        argument_count=1,
    )
    assert java.encoder_apis[f"{jackson}writeValueAsString"].declaration.argument_count is None
    assert all(entry.key is None for entry in java.encoder_apis.values())
    assert all(entry.key is None for entry in java.decoder_apis.values())


def test_undeclared_language_returns_empty_immutable_index_views() -> None:
    view = ExternalSemantics.from_policy(Policy()).for_language(Language("kotlin"))
    assert view.sibling_method_references == ()
    indexes = (
        view.field_consumers,
        view.encoder_apis,
        view.member_encoders,
        view.decoder_apis,
        view.erased_types,
        view.erased_type_names,
        view.type_parameter_factories,
        view.type_assertion_apis,
    )
    assert all(index == {} for index in indexes)
    assert all(isinstance(index, MappingProxyType) for index in indexes)


def test_erased_type_indexes_share_alias_keys_and_terminal_names() -> None:
    origin = "external_semantics/custom.json"
    declaration = ErasedType(
        name="serde_json::Value",
        aliases=("serde_json::value::Value", "other.Value"),
    )
    terminal = ErasedType(name="BaseModel", evidence="terminal_name")
    policy = _policy((_configured_declarations("erased", (declaration, terminal)),))
    view = ExternalSemantics.from_policy(policy).for_language(Language.JAVA)
    spellings = ("serde_json::Value", "serde_json::value::Value", "other.Value")
    indexed = [view.erased_types[spelling] for spelling in spellings]
    assert all(entry is indexed[0] for entry in indexed)
    assert indexed[0].declaration == declaration
    assert indexed[0].key == (origin, "erased", 0)
    assert set(view.erased_type_names) == {"BaseModel"}
    assert view.erased_type_names["BaseModel"].declaration == terminal
    assert view.erased_type_names["BaseModel"].key == (origin, "erased", 1)


@pytest.mark.parametrize(
    ("first", "second"),
    (
        (FieldConsumer(call="example.Shared"),) * 2,
        (EncoderApi(call="example.Shared"),) * 2,
        (MemberEncoder(member_name="dump_json"),) * 2,
        (DecoderApi(call="example.Shared"),) * 2,
        (ErasedType(name="example.Shared"),) * 2,
        (
            ErasedType(name="example.A", aliases=("example.Shared",)),
            ErasedType(name="example.Shared"),
        ),
        (TypeParameterFactory(call="example.Shared"),) * 2,
        (TypeAssertionApi(call="example.Shared"),) * 2,
    ),
)
def test_conflicting_same_kind_declarations_fail_closed(
    first: ExternalDeclaration,
    second: ExternalDeclaration,
) -> None:
    policy = _policy(
        (
            _configured_declarations("first", (first,), origin="external_semantics/first.json"),
            _configured_declarations("second", (second,), origin="external_semantics/second.json"),
        )
    )
    assert "Conflicting external semantic declaration" in _semantics_error(policy)


def test_same_api_name_across_kinds_and_languages_coexists() -> None:
    shared = "example.Shared"
    origin = "external_semantics/custom.json"
    declarations: tuple[ExternalDeclaration, ...] = (
        FieldConsumer(call=shared),
        EncoderApi(call=shared),
        DecoderApi(call=shared),
        TypeParameterFactory(call=shared),
        TypeAssertionApi(call=shared),
    )
    semantics = ExternalSemantics.from_policy(
        _policy(
            (
                _configured_declarations("shared-java", declarations),
                _configured_declarations(
                    "shared-python",
                    (FieldConsumer(call=shared),),
                    language="python",
                ),
            )
        )
    )
    java = semantics.for_language(Language.JAVA)
    for index in (
        java.field_consumers,
        java.encoder_apis,
        java.decoder_apis,
        java.type_parameter_factories,
        java.type_assertion_apis,
    ):
        assert shared in index
    assert java.field_consumers[shared].key == (origin, "shared-java", 0)
    python = semantics.for_language(Language.PYTHON)
    assert python.field_consumers[shared].key == (origin, "shared-python", 0)
    assert python.encoder_apis == {}


def test_new_builtin_profiles_can_be_disabled_and_replaced() -> None:
    disabled_gson = ExternalSemantics.from_policy(_policy(disable=("gson",)))
    gson_disabled = disabled_gson.for_language(Language.JAVA)
    assert set(gson_disabled.encoder_apis) == {
        "com.fasterxml.jackson.databind.ObjectMapper.writeValueAsBytes",
        "com.fasterxml.jackson.databind.ObjectMapper.writeValueAsString",
    }
    assert set(gson_disabled.decoder_apis) == {
        "com.fasterxml.jackson.databind.ObjectMapper.readTree",
        "com.fasterxml.jackson.databind.ObjectMapper.readValue",
    }
    k8s_call = "k8s.io/apimachinery/pkg/runtime.DefaultUnstructuredConverter.ToUnstructured"
    assert set(disabled_gson.for_language(Language.GO).field_consumers) == {k8s_call}
    disabled_go = ExternalSemantics.from_policy(_policy(disable=("k8s-apimachinery",)))
    assert disabled_go.for_language(Language.GO).field_consumers == {}
    replacement = EncoderApi(call="example.Custom.toJson", argument_count=2)
    replaced = ExternalSemantics.from_policy(
        _policy(
            (
                _configured_declarations(
                    "gson",
                    (replacement,),
                    origin="external_semantics/gson.json",
                ),
            ),
            disable=("gson",),
        )
    )
    view = replaced.for_language(Language.JAVA)
    assert "com.google.gson.Gson.toJson" not in view.encoder_apis
    entry = view.encoder_apis["example.Custom.toJson"]
    assert entry.declaration == replacement
    assert entry.key == ("external_semantics/gson.json", "gson", 0)


@pytest.mark.parametrize(
    ("declaration", "identity"),
    (
        (
            SiblingMethodReference(annotation="example.First", argument="value"),
            "example.First",
        ),
        (FieldConsumer(call="example.First"), "example.First"),
        (EncoderApi(call="example.First"), "example.First"),
        (MemberEncoder(member_name="dump_json"), "dump_json"),
        (DecoderApi(call="example.First"), "example.First"),
        (ErasedType(name="example.First"), "example.First"),
        (TypeParameterFactory(call="example.First"), "example.First"),
        (TypeAssertionApi(call="example.First"), "example.First"),
    ),
)
def test_external_semantics_warnings_describe_each_declaration_identity(
    declaration: ExternalDeclaration,
    identity: str,
) -> None:
    origin = "external_semantics/custom.json"
    policy = _policy((_configured_declarations("custom", (declaration,)),))
    warnings = external_semantics_warnings(policy, frozenset())
    assert len(warnings) == 1
    warning = warnings[0]
    assert (warning.rule, warning.path, warning.line, warning.column) == (
        "policy.external_semantics",
        origin,
        1,
        1,
    )
    assert (warning.severity, warning.scope) == ("warning", "file")
    assert warning.message == (
        f"external semantic declaration {declaration.kind} {identity!r} in profile 'custom' "
        "matches no selected source syntax"
    )
