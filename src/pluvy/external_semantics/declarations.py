"""Strict external semantic profile declarations and policy document contracts."""

import re
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, Field, field_validator, model_validator

from pluvy.policy.contracts import Contract

type ProfileId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]*$")]
type LanguageId = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]

_MEMBER_NAME_PATTERN = r"^[A-Za-z_$][A-Za-z0-9_$]*$"
_QUALIFIED_SEPARATOR = re.compile(r"\.|::")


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
type MemberName = Annotated[str, Field(pattern=_MEMBER_NAME_PATTERN)]


class SiblingMethodReference(Contract):
    """Declare an annotation argument whose literals reference a sibling method."""

    kind: Literal["sibling_method_reference"] = "sibling_method_reference"
    annotation: str
    argument: str = Field(min_length=1)
    default_to_annotated_name: bool = False
    target: Literal["sibling_method"] = "sibling_method"

    @field_validator("annotation")
    @classmethod
    def validate_annotation(cls, value: str) -> str:
        """Require a fully qualified annotation name without empty segments or wildcards."""
        segments = value.split(".")
        invalid = (
            len(segments) < 2
            or any(not segment for segment in segments)
            or any(character.isspace() or character in "*?" for character in value)
        )
        if invalid:
            raise ValueError(
                "Annotation names must be qualified names without empty segments, "
                "whitespace or wildcards"
            )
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


type ExternalDeclaration = Annotated[
    SiblingMethodReference
    | FieldConsumer
    | EncoderApi
    | MemberEncoder
    | DecoderApi
    | ErasedType
    | TypeParameterFactory
    | TypeAssertionApi,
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
