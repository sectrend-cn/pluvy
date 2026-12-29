"""Language-independent external semantic declaration capability contracts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, get_args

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
from pluvy.source import Language

type DeclarationKind = Literal[
    "sibling_method_reference",
    "field_consumer",
    "encoder_api",
    "member_encoder",
    "decoder_api",
    "erased_type",
    "type_parameter_factory",
    "type_assertion_api",
    "test_annotation",
    "test_decorator_exclusion",
    "test_call_declaration",
    "test_attribute",
    "assertion_api",
    "raises_api",
    "expectation_api",
    "comment_suppression",
    "annotation_suppression",
]
type DeclarationVariant = Literal[
    "default",
    "sibling_method",
    "json",
    "single",
    "payload_error",
    "qualified_name",
    "terminal_name",
    "resolved",
    "simple_name",
    "global",
    "path",
    "suffix",
    "first",
    "last",
    "member_name",
    "token",
    "exact",
    "around_colon",
    "comments",
    "disabled_types",
]
type ConsumerCapability = Literal[
    "unused.function",
    "unused.field",
    "unused.return",
    "type.annotation",
    "type.broad",
    "type.boundary",
    "type.assertion",
    "type.suppression",
    "test.tautology",
    "test.vacuous",
    "test.deletion",
]

_DECLARATION_KINDS: frozenset[DeclarationKind] = frozenset(get_args(DeclarationKind.__value__))
_DECLARATION_VARIANTS: frozenset[DeclarationVariant] = frozenset(
    get_args(DeclarationVariant.__value__)
)
_CONSUMER_CAPABILITIES: frozenset[ConsumerCapability] = frozenset(
    get_args(ConsumerCapability.__value__)
)


@dataclass(frozen=True)
class DeclarationCapability:
    """Declare the consumer rules that support one closed declaration variant set."""

    kind: DeclarationKind
    variants: frozenset[DeclarationVariant]
    consumers: frozenset[ConsumerCapability]

    def __post_init__(self) -> None:
        if self.kind not in _DECLARATION_KINDS:
            raise ValueError(f"Unsupported external semantic declaration kind: {self.kind!r}")
        if not self.variants or not self.variants <= _DECLARATION_VARIANTS:
            raise ValueError("External semantic declaration variants must be closed and non-empty")
        if not self.consumers or not self.consumers <= _CONSUMER_CAPABILITIES:
            raise ValueError("External semantic declaration consumers must be closed and non-empty")


@dataclass(frozen=True)
class ExternalSemanticCapabilities:
    """Own a unique set of declaration capabilities for one language analyzer."""

    declarations: tuple[DeclarationCapability, ...] = ()

    def __post_init__(self) -> None:
        identities = [(capability.kind, capability.variants) for capability in self.declarations]
        if len(set(identities)) != len(identities):
            raise ValueError("Duplicate external semantic declaration capability")

    @staticmethod
    def variants_of(declaration: ExternalDeclaration) -> frozenset[DeclarationVariant]:
        """Resolve the closed variant set requested by one concrete declaration."""
        match declaration:
            case SiblingMethodReference():
                return frozenset({declaration.target})
            case FieldConsumer():
                return frozenset({declaration.consumption})
            case EncoderApi():
                return frozenset({declaration.result_shape})
            case (
                ErasedType()
                | TestAnnotation()
                | TestDecoratorExclusion()
                | TestCallDeclaration()
                | TestAttribute()
                | RaisesApi()
                | AnnotationSuppression()
            ):
                return frozenset({declaration.evidence})
            case AssertionApi():
                return frozenset({declaration.evidence, declaration.message_position})
            case ExpectationApi():
                return frozenset({declaration.factory_evidence, declaration.matcher_evidence})
            case CommentSuppression():
                return frozenset(
                    {declaration.evidence, declaration.whitespace, declaration.channel}
                )
            case MemberEncoder() | DecoderApi() | TypeParameterFactory() | TypeAssertionApi():
                return frozenset({"default"})
            case _:
                raise AssertionError(f"Unsupported external semantic declaration: {declaration!r}")

    def consumers_for(self, declaration: ExternalDeclaration) -> frozenset[ConsumerCapability]:
        """Return the consumer union of every capability covering all requested variants."""
        variants = self.variants_of(declaration)
        return frozenset(
            consumer
            for capability in self.declarations
            if capability.kind == declaration.kind and variants <= capability.variants
            for consumer in capability.consumers
        )

    def without_consumers(
        self, removed: frozenset[ConsumerCapability]
    ) -> ExternalSemanticCapabilities:
        """Strip removed consumers and drop entries left empty."""
        retained: list[DeclarationCapability] = []
        for capability in self.declarations:
            consumers = capability.consumers - removed
            if consumers:
                retained.append(
                    DeclarationCapability(capability.kind, capability.variants, consumers)
                )
        return ExternalSemanticCapabilities(tuple(retained))


type ExternalSemanticCapabilityMap = Mapping[Language, ExternalSemanticCapabilities]
