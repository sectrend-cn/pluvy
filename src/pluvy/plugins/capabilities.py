"""Compose the built-in per-language external semantic capability matrix."""

from dataclasses import dataclass

from pluvy.external_semantics.capabilities import (
    ConsumerCapability,
    DeclarationCapability,
    DeclarationKind,
    DeclarationVariant,
    ExternalSemanticCapabilities,
)
from pluvy.source import Language

_ALL_LANGUAGES: tuple[Language, ...] = (
    Language.PYTHON,
    Language.GO,
    Language.JAVA,
    Language.JAVASCRIPT,
    Language.TYPESCRIPT,
    Language.TSX,
    Language.RUST,
)
_JS_LANGUAGES: tuple[Language, ...] = (
    Language.JAVASCRIPT,
    Language.TYPESCRIPT,
    Language.TSX,
)


def _variants(*variants: DeclarationVariant) -> frozenset[DeclarationVariant]:
    return frozenset(variants)


def _consumers(*consumers: ConsumerCapability) -> frozenset[ConsumerCapability]:
    return frozenset(consumers)


_BROAD = _consumers("type.broad")
_TEST_CONSUMERS = _consumers("test.tautology", "test.vacuous", "test.deletion")
_SUPPRESSION = _consumers("type.suppression")


@dataclass(frozen=True)
class _CapabilityRow:
    """Declare one supported declaration variant set for a language group."""

    languages: tuple[Language, ...]
    kind: DeclarationKind
    variants: frozenset[DeclarationVariant]
    consumers: frozenset[ConsumerCapability]


_ROWS: tuple[_CapabilityRow, ...] = (
    _CapabilityRow(
        (Language.JAVA,),
        "sibling_method_reference",
        _variants("sibling_method"),
        _consumers("unused.function"),
    ),
    _CapabilityRow(
        (Language.GO,),
        "field_consumer",
        _variants("json"),
        _consumers("unused.field"),
    ),
    _CapabilityRow(_ALL_LANGUAGES, "encoder_api", _variants("single"), _BROAD),
    _CapabilityRow(
        (Language.GO,),
        "encoder_api",
        _variants("payload_error"),
        _BROAD,
    ),
    _CapabilityRow(_ALL_LANGUAGES, "member_encoder", _variants("default"), _BROAD),
    _CapabilityRow(_ALL_LANGUAGES, "decoder_api", _variants("default"), _BROAD),
    _CapabilityRow(
        (Language.PYTHON,),
        "erased_type",
        _variants("qualified_name"),
        _consumers("type.annotation", "type.broad", "type.boundary"),
    ),
    _CapabilityRow(
        (Language.RUST,),
        "erased_type",
        _variants("qualified_name"),
        _consumers("type.broad", "type.boundary"),
    ),
    _CapabilityRow(
        (Language.PYTHON,),
        "erased_type",
        _variants("terminal_name"),
        _consumers("type.annotation", "type.boundary"),
    ),
    _CapabilityRow(
        (Language.PYTHON,),
        "type_parameter_factory",
        _variants("default"),
        _consumers("unused.return"),
    ),
    _CapabilityRow(
        (Language.PYTHON,),
        "type_assertion_api",
        _variants("default"),
        _consumers("type.assertion"),
    ),
    _CapabilityRow(
        (Language.JAVA,),
        "test_annotation",
        _variants("resolved"),
        _TEST_CONSUMERS,
    ),
    _CapabilityRow(
        (Language.JAVA,),
        "test_annotation",
        _variants("simple_name"),
        _TEST_CONSUMERS,
    ),
    _CapabilityRow(
        (Language.PYTHON,),
        "test_decorator_exclusion",
        _variants("simple_name"),
        _TEST_CONSUMERS,
    ),
    _CapabilityRow(
        _JS_LANGUAGES,
        "test_call_declaration",
        _variants("global"),
        _TEST_CONSUMERS,
    ),
    _CapabilityRow(
        (Language.RUST,),
        "test_attribute",
        _variants("path"),
        _TEST_CONSUMERS,
    ),
    _CapabilityRow(
        (Language.RUST,),
        "test_attribute",
        _variants("suffix"),
        _TEST_CONSUMERS,
    ),
    _CapabilityRow(
        (Language.JAVA,),
        "assertion_api",
        _variants("resolved", "first"),
        _TEST_CONSUMERS,
    ),
    _CapabilityRow(
        (Language.JAVA,),
        "assertion_api",
        _variants("resolved", "last"),
        _TEST_CONSUMERS,
    ),
    _CapabilityRow(
        (Language.PYTHON,),
        "raises_api",
        _variants("member_name"),
        _TEST_CONSUMERS,
    ),
    _CapabilityRow(
        _JS_LANGUAGES,
        "expectation_api",
        _variants("global", "member_name"),
        _TEST_CONSUMERS,
    ),
    _CapabilityRow(
        _ALL_LANGUAGES,
        "comment_suppression",
        _variants("token", "exact", "comments"),
        _SUPPRESSION,
    ),
    _CapabilityRow(
        _ALL_LANGUAGES,
        "comment_suppression",
        _variants("token", "around_colon", "comments"),
        _SUPPRESSION,
    ),
    _CapabilityRow(
        _ALL_LANGUAGES,
        "comment_suppression",
        _variants("token", "exact", "disabled_types"),
        _SUPPRESSION,
    ),
    _CapabilityRow(
        _ALL_LANGUAGES,
        "comment_suppression",
        _variants("token", "around_colon", "disabled_types"),
        _SUPPRESSION,
    ),
    _CapabilityRow(
        (Language.JAVA,),
        "annotation_suppression",
        _variants("resolved"),
        _SUPPRESSION,
    ),
    _CapabilityRow(
        (Language.JAVA,),
        "annotation_suppression",
        _variants("simple_name"),
        _SUPPRESSION,
    ),
)


def builtin_external_semantic_capabilities() -> dict[Language, ExternalSemanticCapabilities]:
    """Build the capability map owned by the built-in analyzer composition."""
    grouped: dict[Language, list[DeclarationCapability]] = {}
    for row in _ROWS:
        capability = DeclarationCapability(row.kind, row.variants, row.consumers)
        for lang in row.languages:
            grouped.setdefault(lang, []).append(capability)
    return {lang: ExternalSemanticCapabilities(tuple(grouped[lang])) for lang in _ALL_LANGUAGES}
