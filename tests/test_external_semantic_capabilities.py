"""Verify language-independent capabilities and the built-in seven-language matrix."""

from dataclasses import dataclass
from types import MappingProxyType

import pytest

from pluvy.diagnostics import AnalysisError
from pluvy.external_semantics import capabilities as capabilities_module
from pluvy.external_semantics.capabilities import (
    ConsumerCapability,
    DeclarationCapability,
    DeclarationVariant,
    ExternalSemanticCapabilities,
)
from pluvy.external_semantics.catalog import ExternalSemanticCatalog
from pluvy.external_semantics.declarations import (
    AnnotationSuppression,
    AssertionApi,
    CommentSuppression,
    ConfiguredExternalProfile,
    DecoderApi,
    EncoderApi,
    ErasedType,
    ExpectationApi,
    ExternalDeclaration,
    ExternalProfile,
    ExternalSemanticsOptions,
    FieldConsumer,
    MemberEncoder,
    RaisesApi,
    SiblingMethodReference,
    TypeAssertionApi,
    TypeParameterFactory,
)
from pluvy.external_semantics.declarations import (
    TestAnnotation as _TestAnnotation,
)
from pluvy.external_semantics.declarations import (
    TestAttribute as _TestAttribute,
)
from pluvy.external_semantics.declarations import (
    TestCallDeclaration as _TestCallDeclaration,
)
from pluvy.external_semantics.declarations import (
    TestDecoratorExclusion as _TestDecoratorExclusion,
)
from pluvy.plugins.builtins import builtin_registry
from pluvy.plugins.capabilities import builtin_external_semantic_capabilities
from pluvy.policy.models import Policy
from pluvy.source import Language

_ALL = (
    Language.PYTHON,
    Language.GO,
    Language.JAVA,
    Language.JAVASCRIPT,
    Language.TYPESCRIPT,
    Language.TSX,
    Language.RUST,
)
_JS = (Language.JAVASCRIPT, Language.TYPESCRIPT, Language.TSX)


def _variants(*variants: DeclarationVariant) -> frozenset[DeclarationVariant]:
    return frozenset(variants)


def _consumers(*consumers: ConsumerCapability) -> frozenset[ConsumerCapability]:
    return frozenset(consumers)


_BROAD = _consumers("type.broad")
_SUPPRESSION = _consumers("type.suppression")
_TEST = _consumers("test.tautology", "test.vacuous", "test.deletion")


@dataclass(frozen=True)
class _MatrixRow:
    languages: tuple[Language, ...]
    declaration: ExternalDeclaration
    consumers: frozenset[ConsumerCapability]


def _row(
    languages: tuple[Language, ...],
    declaration: ExternalDeclaration,
    consumers: frozenset[ConsumerCapability],
) -> _MatrixRow:
    return _MatrixRow(languages, declaration, consumers)


_MATRIX = (
    _row(
        (Language.JAVA,),
        SiblingMethodReference(annotation="pkg.Annotation", argument="value"),
        _consumers("unused.function"),
    ),
    _row(
        (Language.GO,),
        FieldConsumer(call="example/convert.Consume"),
        _consumers("unused.field"),
    ),
    _row(_ALL, EncoderApi(call="pkg.encode"), _BROAD),
    _row(
        (Language.GO,),
        EncoderApi(call="pkg.encode", result_shape="payload_error"),
        _BROAD,
    ),
    _row(_ALL, MemberEncoder(member_name="dump_json"), _BROAD),
    _row(_ALL, DecoderApi(call="pkg.decode"), _BROAD),
    _row(
        (Language.PYTHON,),
        ErasedType(name="pydantic.Value", evidence="qualified_name"),
        _consumers("type.annotation", "type.broad", "type.boundary"),
    ),
    _row(
        (Language.RUST,),
        ErasedType(name="serde_json::Value", evidence="qualified_name"),
        _consumers("type.broad", "type.boundary"),
    ),
    _row(
        (Language.PYTHON,),
        ErasedType(name="BaseModel", evidence="terminal_name"),
        _consumers("type.annotation", "type.boundary"),
    ),
    _row(
        (Language.PYTHON,),
        TypeParameterFactory(call="typing_extensions.TypeVar"),
        _consumers("unused.return"),
    ),
    _row(
        (Language.PYTHON,),
        TypeAssertionApi(call="typing_extensions.cast"),
        _consumers("type.assertion"),
    ),
    _row(
        (Language.JAVA,),
        _TestAnnotation(annotation="pkg.Test", evidence="resolved"),
        _TEST,
    ),
    _row(
        (Language.JAVA,),
        _TestAnnotation(annotation="Test", evidence="simple_name"),
        _TEST,
    ),
    _row(
        (Language.PYTHON,),
        _TestDecoratorExclusion(decorator="pytest.fixture"),
        _TEST,
    ),
    _row(_JS, _TestCallDeclaration(call="it"), _TEST),
    _row((Language.RUST,), _TestAttribute(path="tokio::test", evidence="path"), _TEST),
    _row((Language.RUST,), _TestAttribute(path="test", evidence="suffix"), _TEST),
    _row(
        (Language.JAVA,),
        AssertionApi(owner="pkg.Assertions", message_position="first"),
        _TEST,
    ),
    _row(
        (Language.JAVA,),
        AssertionApi(owner="pkg.Assertions", message_position="last"),
        _TEST,
    ),
    _row((Language.PYTHON,), RaisesApi(call="pytest.raises"), _TEST),
    _row(_JS, ExpectationApi(factory="expect"), _TEST),
    _row(
        _ALL,
        CommentSuppression(marker="noqa", whitespace="exact", channel="comments"),
        _SUPPRESSION,
    ),
    _row(
        _ALL,
        CommentSuppression(marker="pyright: ignore", whitespace="around_colon", channel="comments"),
        _SUPPRESSION,
    ),
    _row(
        _ALL,
        CommentSuppression(marker="NOSONAR", whitespace="exact", channel="disabled_types"),
        _SUPPRESSION,
    ),
    _row(
        _ALL,
        CommentSuppression(
            marker="CHECKSTYLE: OFF", whitespace="around_colon", channel="disabled_types"
        ),
        _SUPPRESSION,
    ),
    _row(
        (Language.JAVA,),
        AnnotationSuppression(annotation="pkg.Suppress", evidence="resolved"),
        _SUPPRESSION,
    ),
    _row(
        (Language.JAVA,),
        AnnotationSuppression(annotation="Suppress", evidence="simple_name"),
        _SUPPRESSION,
    ),
)

_VARIANT_CASES = (
    (
        SiblingMethodReference(annotation="pkg.Annotation", argument="value"),
        _variants("sibling_method"),
    ),
    (FieldConsumer(call="pkg.consume"), _variants("json")),
    (EncoderApi(call="pkg.encode"), _variants("single")),
    (EncoderApi(call="pkg.encode", result_shape="payload_error"), _variants("payload_error")),
    (MemberEncoder(member_name="dump_json"), _variants("default")),
    (DecoderApi(call="pkg.decode"), _variants("default")),
    (ErasedType(name="pkg.Value", evidence="qualified_name"), _variants("qualified_name")),
    (ErasedType(name="Value", evidence="terminal_name"), _variants("terminal_name")),
    (TypeParameterFactory(call="pkg.TypeVar"), _variants("default")),
    (TypeAssertionApi(call="pkg.cast"), _variants("default")),
    (_TestAnnotation(annotation="pkg.Test", evidence="resolved"), _variants("resolved")),
    (_TestAnnotation(annotation="Test", evidence="simple_name"), _variants("simple_name")),
    (_TestDecoratorExclusion(decorator="pkg.fixture"), _variants("simple_name")),
    (_TestCallDeclaration(call="it"), _variants("global")),
    (_TestAttribute(path="pkg::test", evidence="path"), _variants("path")),
    (_TestAttribute(path="test", evidence="suffix"), _variants("suffix")),
    (AssertionApi(owner="pkg.Assert", message_position="first"), _variants("resolved", "first")),
    (AssertionApi(owner="pkg.Assert", message_position="last"), _variants("resolved", "last")),
    (RaisesApi(call="pkg.raises"), _variants("member_name")),
    (
        ExpectationApi(factory="expect"),
        _variants("global", "member_name"),
    ),
    (
        CommentSuppression(marker="noqa", whitespace="exact", channel="comments"),
        _variants("token", "exact", "comments"),
    ),
    (
        CommentSuppression(marker="noqa", whitespace="around_colon", channel="disabled_types"),
        _variants("token", "around_colon", "disabled_types"),
    ),
    (
        AnnotationSuppression(annotation="pkg.Suppress", evidence="resolved"),
        _variants("resolved"),
    ),
    (
        AnnotationSuppression(annotation="Suppress", evidence="simple_name"),
        _variants("simple_name"),
    ),
)


def _expected_capability(row: _MatrixRow) -> DeclarationCapability:
    return DeclarationCapability(
        row.declaration.kind,
        ExternalSemanticCapabilities.variants_of(row.declaration),
        row.consumers,
    )


def test_builtin_matrix_matches_exact_capability_rows() -> None:
    capabilities = builtin_external_semantic_capabilities()
    assert set(capabilities) == set(_ALL)
    for lang in _ALL:
        expected = frozenset(_expected_capability(row) for row in _MATRIX if lang in row.languages)
        assert frozenset(capabilities[lang].declarations) == expected


def test_builtin_matrix_consumers_match_each_declaration_row() -> None:
    capabilities = builtin_external_semantic_capabilities()
    for row in _MATRIX:
        for lang in row.languages:
            assert capabilities[lang].consumers_for(row.declaration) == row.consumers


def test_builtin_matrix_rejects_unsupported_language_declaration_combinations() -> None:
    capabilities = builtin_external_semantic_capabilities()
    python = capabilities[Language.PYTHON]
    rust = capabilities[Language.RUST]
    terminal = ErasedType(name="JsonValue", evidence="terminal_name")
    assert python.consumers_for(terminal) == _consumers("type.annotation", "type.boundary")
    assert "type.broad" not in python.consumers_for(terminal)
    assert rust.consumers_for(terminal) == frozenset()
    assert (
        python.consumers_for(SiblingMethodReference(annotation="pkg.Annotation", argument="value"))
        == frozenset()
    )
    encoder = EncoderApi(call="pkg.encode")
    payload_error = EncoderApi(call="pkg.encode", result_shape="payload_error")
    assert ExternalSemanticCapabilities.variants_of(encoder) == _variants("single")
    assert encoder.result_shape == "single"
    for lang in _ALL:
        expected = {DeclarationCapability("encoder_api", _variants("single"), _BROAD)}
        if lang == Language.GO:
            expected.add(DeclarationCapability("encoder_api", _variants("payload_error"), _BROAD))
        encoder_rows = frozenset(
            capability
            for capability in capabilities[lang].declarations
            if capability.kind == "encoder_api"
        )
        assert encoder_rows == frozenset(expected)
        assert capabilities[lang].consumers_for(payload_error) == (
            _BROAD if lang == Language.GO else frozenset()
        )


_PAYLOAD_ERROR_LANGUAGES = (
    "python",
    "java",
    "javascript",
    "typescript",
    "tsx",
    "rust",
)


@pytest.mark.parametrize("language", _PAYLOAD_ERROR_LANGUAGES)
def test_builtin_matrix_rejects_payload_error_for_non_go_languages(language: str) -> None:
    profile = ConfiguredExternalProfile(
        profile=ExternalProfile(
            schema_version=1,
            id="custom",
            languages=(language,),
            declarations=(EncoderApi(call="pkg.encode", result_shape="payload_error"),),
        ),
        origin="external_semantics/custom.json",
    )
    policy = Policy(
        external_semantics=ExternalSemanticsOptions(profiles=(profile,)),
    )
    with pytest.raises(AnalysisError) as error:
        builtin_registry().validate_external_semantics(policy)
    assert str(error.value) == (
        "External semantic capability failure (origin='external_semantics/custom.json', "
        f"profile='custom', index=0, language={language!r}, kind='encoder_api', "
        "variant='payload_error'): unsupported declaration"
    )


@pytest.mark.parametrize(("declaration", "expected"), _VARIANT_CASES)
def test_variants_of_every_declaration_kind(
    declaration: ExternalDeclaration,
    expected: frozenset[DeclarationVariant],
) -> None:
    assert ExternalSemanticCapabilities.variants_of(declaration) == expected


def test_declaration_capability_rejects_empty_sets() -> None:
    with pytest.raises(ValueError, match="variants"):
        DeclarationCapability("erased_type", frozenset(), _BROAD)
    with pytest.raises(ValueError, match="consumers"):
        DeclarationCapability("erased_type", _variants("qualified_name"), frozenset())


def test_declaration_capability_rejects_members_outside_closed_literals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(capabilities_module, "_DECLARATION_KINDS", frozenset({"erased_type"}))
    with pytest.raises(ValueError, match="kind"):
        DeclarationCapability(
            "sibling_method_reference",
            _variants("sibling_method"),
            _BROAD,
        )

    monkeypatch.setattr(capabilities_module, "_DECLARATION_VARIANTS", frozenset({"qualified_name"}))
    with pytest.raises(ValueError, match="variants"):
        DeclarationCapability(
            "erased_type",
            _variants("terminal_name"),
            _BROAD,
        )

    monkeypatch.setattr(
        capabilities_module, "_CONSUMER_CAPABILITIES", frozenset({"type.annotation"})
    )
    with pytest.raises(ValueError, match="consumers"):
        DeclarationCapability(
            "erased_type",
            _variants("qualified_name"),
            _BROAD,
        )


def test_external_capabilities_rejects_duplicate_kind_and_variants() -> None:
    broad = DeclarationCapability("erased_type", _variants("qualified_name"), _BROAD)
    annotation = DeclarationCapability(
        "erased_type", _variants("qualified_name"), _consumers("type.annotation")
    )
    with pytest.raises(ValueError, match="Duplicate"):
        ExternalSemanticCapabilities((broad, annotation))
    distinct = DeclarationCapability("erased_type", _variants("terminal_name"), _BROAD)
    assert len(ExternalSemanticCapabilities((broad, distinct)).declarations) == 2


def test_consumers_for_unions_subset_matches_and_returns_empty_when_unmatched() -> None:
    capabilities = ExternalSemanticCapabilities(
        (
            DeclarationCapability(
                "erased_type", _variants("qualified_name", "terminal_name"), _BROAD
            ),
            DeclarationCapability(
                "erased_type", _variants("qualified_name"), _consumers("type.annotation")
            ),
        )
    )
    qualified = ErasedType(name="pkg.Value", evidence="qualified_name")
    terminal = ErasedType(name="Value", evidence="terminal_name")
    unmatched = SiblingMethodReference(annotation="pkg.Annotation", argument="value")
    assert capabilities.consumers_for(qualified) == _consumers("type.annotation", "type.broad")
    assert capabilities.consumers_for(terminal) == _BROAD
    assert capabilities.consumers_for(unmatched) == frozenset()


def test_without_consumers_strips_and_drops_empty_capabilities() -> None:
    capabilities = ExternalSemanticCapabilities(
        (
            DeclarationCapability(
                "erased_type",
                _variants("qualified_name"),
                _consumers("type.annotation", "type.broad"),
            ),
            DeclarationCapability(
                "field_consumer",
                _variants("json"),
                _consumers("unused.field"),
            ),
        )
    )
    stripped = capabilities.without_consumers(_consumers("type.broad", "unused.field"))
    assert stripped.declarations == (
        DeclarationCapability(
            "erased_type", _variants("qualified_name"), _consumers("type.annotation")
        ),
    )
    dropped = capabilities.without_consumers(
        _consumers("type.annotation", "type.broad", "unused.field")
    )
    assert dropped.declarations == ()
    assert len(capabilities.declarations) == 2


def test_builtin_profiles_are_supported_by_declared_language_capabilities() -> None:
    capabilities = builtin_external_semantic_capabilities()
    profiles = ExternalSemanticCatalog.builtin().profiles
    assert len(profiles) == 14
    for profile in profiles:
        for language_id in profile.languages:
            lang = Language(language_id)
            declared = capabilities.get(lang)
            if declared is None:
                continue
            for declaration in profile.declarations:
                assert declared.consumers_for(declaration) != frozenset()


def test_builtin_registry_capability_map_is_complete_read_only_and_keeps_deletion() -> None:
    capabilities = builtin_registry().external_semantic_capabilities()
    assert set(capabilities) == set(_ALL)
    consumers = {
        consumer
        for declared in capabilities.values()
        for capability in declared.declarations
        for consumer in capability.consumers
    }
    assert "test.deletion" in consumers
    assert isinstance(capabilities, MappingProxyType)
