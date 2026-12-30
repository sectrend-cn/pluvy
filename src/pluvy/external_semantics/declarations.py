"""Strict external semantic profile declarations and policy document contracts."""

import re
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, Field, field_validator, model_validator

from pluvy.policy.contracts import Contract

type ProfileId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]*$")]
type LanguageId = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]

_IDENTIFIER_SEGMENT = r"[A-Za-z_$][A-Za-z0-9_$]*"
_MEMBER_NAME_PATTERN = rf"^{_IDENTIFIER_SEGMENT}$"
_QUALIFIED_SEPARATOR = re.compile(r"\.|::")
_API_SEGMENT = r"[^\s*?\[\]:.]+"
_ANNOTATION_NAME_PATTERN = rf"^{_IDENTIFIER_SEGMENT}(?:\.{_IDENTIFIER_SEGMENT})*\z"
_API_NAME_PATTERN = rf"^{_API_SEGMENT}(?:(?:\.|::){_API_SEGMENT})*\z"
_RUST_PATH_NAME_PATTERN = rf"^{_IDENTIFIER_SEGMENT}(?:::{_IDENTIFIER_SEGMENT})*\z"
_MARKER_WORD = r"[A-Za-z0-9_]"
_MARKER_START = r"[A-Za-z0-9_@]"
_MARKER_ALLOWED = r"[A-Za-z0-9_@:-]"
_COMMENT_MARKER_PATTERN = (
    rf"^(?:{_MARKER_WORD}|{_MARKER_START}{_MARKER_ALLOWED}*{_MARKER_WORD}"
    rf"|{_MARKER_START}{_MARKER_ALLOWED}*(?: {_MARKER_ALLOWED}+)* {_MARKER_ALLOWED}*{_MARKER_WORD})"
    r"\z"
)


def _validate_qualified_api_name(value: str) -> str:
    """Require at least two nonempty segments without whitespace or wildcards."""
    if any(character.isspace() or character in "*?[]" for character in value):
        raise ValueError("Qualified API names must not contain whitespace, wildcards or brackets")
    segments = _QUALIFIED_SEPARATOR.split(value)
    if len(segments) < 2 or any(not segment for segment in segments):
        raise ValueError(
            "Qualified API names must have at least two nonempty dot or :: separated segments"
        )
    if any(":" in segment for segment in segments):
        raise ValueError("Qualified API names must not contain stray colons")
    return value


type QualifiedApiName = Annotated[
    str,
    Field(min_length=1),
    AfterValidator(_validate_qualified_api_name),
]
type ApiName = Annotated[str, Field(pattern=_API_NAME_PATTERN)]
type AnnotationName = Annotated[str, Field(pattern=_ANNOTATION_NAME_PATTERN)]
type RustPathName = Annotated[str, Field(pattern=_RUST_PATH_NAME_PATTERN)]
type LiteralSuffix = Annotated[str, Field(pattern=r"^[A-Za-z0-9-]+\z")]
type MemberName = Annotated[str, Field(pattern=_MEMBER_NAME_PATTERN)]


class SiblingMethodReference(Contract):
    """Declare an annotation argument whose literals reference a sibling method."""

    kind: Literal["sibling_method_reference"] = "sibling_method_reference"
    annotation: AnnotationName
    argument: str = Field(min_length=1)
    default_to_annotated_name: bool = False
    target: Literal["sibling_method"] = "sibling_method"

    @field_validator("annotation")
    @classmethod
    def validate_annotation(cls, value: str) -> str:
        """Require a qualified annotation name with at least two identifier segments."""
        if len(value.split(".")) < 2:
            raise ValueError("Annotation names must be qualified names")
        return value


class FieldConsumer(Contract):
    """Declare a third-party API that consumes structured fields."""

    kind: Literal["field_consumer"] = "field_consumer"
    call: QualifiedApiName
    consumption: Literal["json"] = "json"


class EncoderApi(Contract):
    """Declare a third-party API that encodes values into serialized output."""

    kind: Literal["encoder_api"] = "encoder_api"
    call: QualifiedApiName
    argument_count: Annotated[int, Field(ge=0)] | None = None
    result_shape: Literal["single", "payload_error"] = "single"


class MemberEncoder(Contract):
    """Declare an encoding member matched by its explicit terminal name."""

    kind: Literal["member_encoder"] = "member_encoder"
    member_name: MemberName


class DecoderApi(Contract):
    """Declare a third-party API that decodes serialized input into values."""

    kind: Literal["decoder_api"] = "decoder_api"
    call: QualifiedApiName


class ErasedType(Contract):
    """Declare a type-erased library spelling proven by qualified or terminal evidence."""

    kind: Literal["erased_type"] = "erased_type"
    name: str
    evidence: Literal["qualified_name", "terminal_name"] = "qualified_name"
    aliases: tuple[QualifiedApiName, ...] = ()

    @model_validator(mode="after")
    def validate_erased_type(self) -> Self:
        """Bind the spelling grammar and aliases to the declared evidence kind."""
        if self.evidence == "qualified_name":
            if _validate_qualified_api_name(self.name) in self.aliases:
                raise ValueError("Erased type aliases must not repeat the declared name")
            if len(set(self.aliases)) != len(self.aliases):
                raise ValueError("Erased type aliases must be unique")
        else:
            if re.fullmatch(_MEMBER_NAME_PATTERN, self.name) is None:
                raise ValueError("Terminal-name erased types require a valid member name")
            if self.aliases:
                raise ValueError("Terminal-name erased types must not declare aliases")
        return self


class TypeParameterFactory(Contract):
    """Declare a third-party API that creates type parameters."""

    kind: Literal["type_parameter_factory"] = "type_parameter_factory"
    call: QualifiedApiName


class TypeAssertionApi(Contract):
    """Declare a third-party API that asserts or casts a value's static type."""

    kind: Literal["type_assertion_api"] = "type_assertion_api"
    call: QualifiedApiName


class TestAnnotation(Contract):
    """Declare an annotation that marks a test declaration."""

    kind: Literal["test_annotation"] = "test_annotation"
    annotation: AnnotationName
    evidence: Literal["resolved", "simple_name"] = "resolved"

    @model_validator(mode="after")
    def validate_resolved_annotation(self) -> Self:
        """Require a qualified annotation name for resolved evidence."""
        if self.evidence == "resolved" and len(self.annotation.split(".")) < 2:
            raise ValueError("Resolved test annotations require a qualified annotation name")
        return self


class TestDecoratorExclusion(Contract):
    """Declare a decorator that excludes a test declaration from recognition."""

    kind: Literal["test_decorator_exclusion"] = "test_decorator_exclusion"
    decorator: AnnotationName
    evidence: Literal["simple_name"] = "simple_name"


class TestCallDeclaration(Contract):
    """Declare a global call that creates a test declaration."""

    kind: Literal["test_call_declaration"] = "test_call_declaration"
    call: MemberName
    evidence: Literal["global"] = "global"


class TestAttribute(Contract):
    """Declare a Rust attribute path that marks a test declaration."""

    kind: Literal["test_attribute"] = "test_attribute"
    path: RustPathName
    evidence: Literal["path", "suffix"] = "path"


class AssertionApi(Contract):
    """Declare a third-party assertion API and its message argument position."""

    kind: Literal["assertion_api"] = "assertion_api"
    owner: QualifiedApiName
    evidence: Literal["resolved"] = "resolved"
    argument_count: Literal[3] = 3
    message_position: Literal["first", "last"]

    @field_validator("argument_count", mode="before")
    @classmethod
    def validate_argument_count(cls, value: int) -> Literal[3]:
        """Require the literal JSON integer argument count 3."""
        if type(value) is int and value == 3:
            return 3
        raise ValueError("Assertion API argument_count must be the integer 3")


class RaisesApi(Contract):
    """Declare a call that asserts a raised failure."""

    kind: Literal["raises_api"] = "raises_api"
    call: ApiName
    evidence: Literal["member_name"] = "member_name"


class ExpectationApi(Contract):
    """Declare an expectation factory and its classified matcher member names."""

    kind: Literal["expectation_api"] = "expectation_api"
    factory: MemberName
    factory_evidence: Literal["global"] = "global"
    matcher_evidence: Literal["member_name"] = "member_name"
    equality_matchers: tuple[MemberName, ...] = ()
    always_true_matchers: tuple[MemberName, ...] = ()
    negated_throw_matchers: tuple[MemberName, ...] = ()
    snapshot_matchers: tuple[MemberName, ...] = ()

    @model_validator(mode="after")
    def validate_matchers(self) -> Self:
        """Reject matcher names repeated within or across matcher classes."""
        matchers = (
            *self.equality_matchers,
            *self.always_true_matchers,
            *self.negated_throw_matchers,
            *self.snapshot_matchers,
        )
        if len(set(matchers)) != len(matchers):
            raise ValueError("Expectation API matchers must be unique across all classes")
        return self


class CommentSuppression(Contract):
    """Declare a literal comment marker that suppresses analysis findings."""

    kind: Literal["comment_suppression"] = "comment_suppression"
    marker: Annotated[str, Field(pattern=_COMMENT_MARKER_PATTERN)]
    evidence: Literal["token"] = "token"
    case_sensitive: bool = True
    whitespace: Literal["exact", "around_colon"] = "exact"
    suffixes: tuple[LiteralSuffix, ...] = ()
    channel: Literal["comments", "disabled_types"] = "comments"

    @model_validator(mode="after")
    def validate_suffixes(self) -> Self:
        """Reject duplicate literal suffixes on one comment marker."""
        if len(set(self.suffixes)) != len(self.suffixes):
            raise ValueError("Comment suppression suffixes must be unique")
        return self


class AnnotationSuppression(Contract):
    """Declare an annotation that disables type checking on its target."""

    kind: Literal["annotation_suppression"] = "annotation_suppression"
    annotation: AnnotationName
    evidence: Literal["resolved", "simple_name"] = "resolved"

    @model_validator(mode="after")
    def validate_resolved_annotation(self) -> Self:
        """Require a qualified annotation name for resolved evidence."""
        if self.evidence == "resolved" and len(self.annotation.split(".")) < 2:
            raise ValueError("Resolved annotation suppressions require a qualified annotation name")
        return self


type ExternalDeclaration = Annotated[
    SiblingMethodReference
    | FieldConsumer
    | EncoderApi
    | MemberEncoder
    | DecoderApi
    | ErasedType
    | TypeParameterFactory
    | TypeAssertionApi
    | TestAnnotation
    | TestDecoratorExclusion
    | TestCallDeclaration
    | TestAttribute
    | AssertionApi
    | RaisesApi
    | ExpectationApi
    | CommentSuppression
    | AnnotationSuppression,
    Field(discriminator="kind"),
]


class ExternalProfile(Contract):
    """Bundle semantic declarations for one or more languages under a stable identity."""

    schema_version: Literal[1]
    id: ProfileId
    languages: tuple[LanguageId, ...] = Field(min_length=1)
    declarations: tuple[ExternalDeclaration, ...] = Field(min_length=1)

    @field_validator("schema_version", mode="before")
    @classmethod
    def validate_schema_version(cls, value: int) -> Literal[1]:
        """Require the literal JSON integer schema version 1."""
        if type(value) is int and value == 1:
            return 1
        raise ValueError("External profile schema_version must be the integer 1")

    @field_validator("languages")
    @classmethod
    def validate_languages(cls, value: tuple[LanguageId, ...]) -> tuple[LanguageId, ...]:
        """Reject duplicate language identifiers in one profile."""
        if len(set(value)) != len(value):
            raise ValueError("External profile languages must be unique")
        return value


class ConfiguredExternalProfile(Contract):
    """Attach an external profile to its project-relative file origin when applicable."""

    profile: ExternalProfile
    origin: str | None = None


class ExternalSemanticsDocument(Contract):
    """Disk policy options limited to disabling built-in external semantic profiles."""

    disable_builtin_profiles: tuple[ProfileId, ...] = ()


class ExternalSemanticsOptions(ExternalSemanticsDocument):
    """Runtime options adding directory-loaded project profiles."""

    profiles: tuple[ConfiguredExternalProfile, ...] = Field(default=(), exclude=True)
