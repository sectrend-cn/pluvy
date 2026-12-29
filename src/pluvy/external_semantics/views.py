"""Immutable per-language read-only views over compiled external semantic declarations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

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

type DeclarationKey = tuple[str, str, int]


@dataclass(frozen=True)
class IndexedDeclaration[DeclarationT: ExternalDeclaration]:
    """Bind one compiled declaration to its liveness key when project-owned."""

    declaration: DeclarationT
    key: DeclarationKey | None = None


type IndexedSiblingMethodReference = IndexedDeclaration[SiblingMethodReference]
type IndexedFieldConsumer = IndexedDeclaration[FieldConsumer]
type IndexedEncoderApi = IndexedDeclaration[EncoderApi]
type IndexedMemberEncoder = IndexedDeclaration[MemberEncoder]
type IndexedDecoderApi = IndexedDeclaration[DecoderApi]
type IndexedErasedType = IndexedDeclaration[ErasedType]
type IndexedTypeParameterFactory = IndexedDeclaration[TypeParameterFactory]
type IndexedTypeAssertionApi = IndexedDeclaration[TypeAssertionApi]
type IndexedTestAnnotation = IndexedDeclaration[TestAnnotation]
type IndexedTestDecoratorExclusion = IndexedDeclaration[TestDecoratorExclusion]
type IndexedTestCallDeclaration = IndexedDeclaration[TestCallDeclaration]
type IndexedTestAttribute = IndexedDeclaration[TestAttribute]
type IndexedAssertionApi = IndexedDeclaration[AssertionApi]
type IndexedRaisesApi = IndexedDeclaration[RaisesApi]
type IndexedExpectationApi = IndexedDeclaration[ExpectationApi]
type IndexedCommentSuppression = IndexedDeclaration[CommentSuppression]
type IndexedAnnotationSuppression = IndexedDeclaration[AnnotationSuppression]


@dataclass(frozen=True)
class LanguageExternalSemantics:
    """Immutable external semantic declarations indexed by active language identity."""

    sibling_method_references: tuple[IndexedSiblingMethodReference, ...] = ()
    field_consumers: Mapping[str, IndexedFieldConsumer] = MappingProxyType({})
    encoder_apis: Mapping[str, IndexedEncoderApi] = MappingProxyType({})
    member_encoders: Mapping[str, IndexedMemberEncoder] = MappingProxyType({})
    decoder_apis: Mapping[str, IndexedDecoderApi] = MappingProxyType({})
    erased_types: Mapping[str, IndexedErasedType] = MappingProxyType({})
    erased_type_names: Mapping[str, IndexedErasedType] = MappingProxyType({})
    type_parameter_factories: Mapping[str, IndexedTypeParameterFactory] = MappingProxyType({})
    type_assertion_apis: Mapping[str, IndexedTypeAssertionApi] = MappingProxyType({})
    test_annotations: Mapping[str, IndexedTestAnnotation] = MappingProxyType({})
    test_annotation_names: Mapping[str, IndexedTestAnnotation] = MappingProxyType({})
    test_decorator_exclusions: Mapping[str, IndexedTestDecoratorExclusion] = MappingProxyType({})
    test_call_declarations: Mapping[str, IndexedTestCallDeclaration] = MappingProxyType({})
    test_attributes: Mapping[str, IndexedTestAttribute] = MappingProxyType({})
    test_attribute_suffixes: Mapping[str, IndexedTestAttribute] = MappingProxyType({})
    assertion_apis: Mapping[str, IndexedAssertionApi] = MappingProxyType({})
    raises_apis: Mapping[str, IndexedRaisesApi] = MappingProxyType({})
    expectation_apis: Mapping[str, IndexedExpectationApi] = MappingProxyType({})
    annotation_suppressions: Mapping[str, IndexedAnnotationSuppression] = MappingProxyType({})
    annotation_suppression_names: Mapping[str, IndexedAnnotationSuppression] = MappingProxyType({})
    comment_suppressions: tuple[IndexedCommentSuppression, ...] = ()
    disabled_type_comment_suppressions: tuple[IndexedCommentSuppression, ...] = ()

    def __post_init__(self) -> None:
        self._freeze_declaration_indexes()
        self._freeze_extension_indexes()

    def _freeze_declaration_indexes(self) -> None:
        object.__setattr__(self, "sibling_method_references", tuple(self.sibling_method_references))
        object.__setattr__(self, "field_consumers", MappingProxyType(dict(self.field_consumers)))
        object.__setattr__(self, "encoder_apis", MappingProxyType(dict(self.encoder_apis)))
        object.__setattr__(self, "member_encoders", MappingProxyType(dict(self.member_encoders)))
        object.__setattr__(self, "decoder_apis", MappingProxyType(dict(self.decoder_apis)))
        object.__setattr__(self, "erased_types", MappingProxyType(dict(self.erased_types)))
        object.__setattr__(
            self, "erased_type_names", MappingProxyType(dict(self.erased_type_names))
        )
        object.__setattr__(
            self,
            "type_parameter_factories",
            MappingProxyType(dict(self.type_parameter_factories)),
        )
        object.__setattr__(
            self,
            "type_assertion_apis",
            MappingProxyType(dict(self.type_assertion_apis)),
        )

    def _freeze_extension_indexes(self) -> None:
        object.__setattr__(self, "test_annotations", MappingProxyType(dict(self.test_annotations)))
        object.__setattr__(
            self, "test_annotation_names", MappingProxyType(dict(self.test_annotation_names))
        )
        object.__setattr__(
            self,
            "test_decorator_exclusions",
            MappingProxyType(dict(self.test_decorator_exclusions)),
        )
        object.__setattr__(
            self,
            "test_call_declarations",
            MappingProxyType(dict(self.test_call_declarations)),
        )
        object.__setattr__(self, "test_attributes", MappingProxyType(dict(self.test_attributes)))
        object.__setattr__(
            self,
            "test_attribute_suffixes",
            MappingProxyType(dict(self.test_attribute_suffixes)),
        )
        object.__setattr__(self, "assertion_apis", MappingProxyType(dict(self.assertion_apis)))
        object.__setattr__(self, "raises_apis", MappingProxyType(dict(self.raises_apis)))
        object.__setattr__(self, "expectation_apis", MappingProxyType(dict(self.expectation_apis)))
        object.__setattr__(
            self,
            "annotation_suppressions",
            MappingProxyType(dict(self.annotation_suppressions)),
        )
        object.__setattr__(
            self,
            "annotation_suppression_names",
            MappingProxyType(dict(self.annotation_suppression_names)),
        )
        object.__setattr__(self, "comment_suppressions", tuple(self.comment_suppressions))
        object.__setattr__(
            self,
            "disabled_type_comment_suppressions",
            tuple(self.disabled_type_comment_suppressions),
        )
