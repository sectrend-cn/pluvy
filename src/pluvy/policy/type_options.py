"""Type and syntax checker switches shared across language implementations."""

from typing import Annotated

from pydantic import Field, field_validator

from pluvy.policy.contracts import (
    CheckerConfiguration,
    CheckerDefinition,
    CheckerOptions,
    CheckerState,
)

ANNOTATION = CheckerDefinition("type.annotation")

SIGNATURE = CheckerDefinition("type.signature")

ASSERTION = CheckerDefinition("type.assertion")

SUPPRESSION = CheckerDefinition("type.suppression")

WILDCARD = CheckerDefinition("imports.wildcard")

NULLABLE = "type.nullable"

UNION = "type.union"

TYPE_CONTRACT = CheckerDefinition("type.contract", (NULLABLE, UNION))

type ExternalDirective = Annotated[str, Field(min_length=1)]


class TypeContractOptions(CheckerOptions):
    """Limit nullable declarations, nullish fallbacks and union membership."""

    max_members: int = Field(default=4, ge=1)
    optional_fields: int = Field(default=3, ge=1)
    null_defaults: int = Field(default=3, ge=1)


class TypeSuppressionOptions(CheckerOptions):
    """Keep project-approved external tool directives explicit and limited.

    Entries name one directive of the shared external-tool suppression syntax, for
    example ``type: ignore`` or ``noqa``. Matching ignores the whitespace that
    syntax already absorbs: entries and matched directives are compared after
    trailing and repeated whitespace is collapsed to one space. An entry that is
    empty or blank after that normalization fails configuration validation. Only
    directives the shared syntax recognizes can be allowed; ``pluvy:`` directives,
    language-owned markers and ``type.suppression`` itself stay reportable.
    """

    external_directives: tuple[ExternalDirective, ...] = ()

    @field_validator("external_directives")
    @classmethod
    def normalize_directives(cls, directives: tuple[str, ...]) -> tuple[str, ...]:
        """Reject blank entries and store the documented comparison form."""
        normalized = tuple(" ".join(directive.split()) for directive in directives)
        if any(not directive for directive in normalized):
            raise ValueError("External directives must name a directive")
        return normalized


class TypeCheckers(CheckerConfiguration):
    """Register owned checker fields and project their execution switches."""

    type_annotation: CheckerOptions = Field(
        default=CheckerOptions(),
        validation_alias=ANNOTATION.name,
        serialization_alias=ANNOTATION.name,
    )
    type_signature: CheckerOptions = Field(
        default=CheckerOptions(),
        validation_alias=SIGNATURE.name,
        serialization_alias=SIGNATURE.name,
    )
    type_assertion: CheckerOptions = Field(
        default=CheckerOptions(),
        validation_alias=ASSERTION.name,
        serialization_alias=ASSERTION.name,
    )
    type_suppression: TypeSuppressionOptions = Field(
        default=TypeSuppressionOptions(),
        validation_alias=SUPPRESSION.name,
        serialization_alias=SUPPRESSION.name,
    )
    imports_wildcard: CheckerOptions = Field(
        default=CheckerOptions(),
        validation_alias=WILDCARD.name,
        serialization_alias=WILDCARD.name,
    )
    type_contract: TypeContractOptions = Field(
        default=TypeContractOptions(),
        validation_alias=TYPE_CONTRACT.name,
        serialization_alias=TYPE_CONTRACT.name,
    )

    def checker_states(self) -> tuple[CheckerState, ...]:
        return (
            *super().checker_states(),
            ANNOTATION.configure(self.type_annotation.enabled),
            SIGNATURE.configure(self.type_signature.enabled),
            ASSERTION.configure(self.type_assertion.enabled),
            SUPPRESSION.configure(self.type_suppression.enabled),
            WILDCARD.configure(self.imports_wildcard.enabled),
            TYPE_CONTRACT.configure(self.type_contract.enabled),
        )
