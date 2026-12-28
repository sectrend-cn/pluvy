"""Strict external semantic profile declarations and policy document contracts."""

from typing import Annotated, Literal

from pydantic import Field, field_validator

from pluvy.policy.contracts import Contract

type ProfileId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]*$")]
type LanguageId = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]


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


type ExternalDeclaration = SiblingMethodReference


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
