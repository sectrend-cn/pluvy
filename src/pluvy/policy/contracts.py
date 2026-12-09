"""Strict option contracts and checker-owned registration metadata."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Self

from pydantic import (
    BaseModel,
    ConfigDict,
    SerializationInfo,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

type _SerializedValue = (
    str | int | float | bool | None | list[_SerializedValue] | dict[str, _SerializedValue]
)


class Contract(BaseModel):
    """Reject unknown policy fields and preserve validated field types."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class CheckerOptions(Contract):
    """Enable one logical checker and keep an implicit switch indistinguishable.

    An omitted ``enabled`` switch means the checker keeps its registered
    default; an explicit ``true`` or ``false`` is a policy decision. Writing
    JSON therefore omits the switch unless the policy declared it, so a JSON
    round trip cannot turn a preset into explicit overrides.
    """

    enabled: bool = True

    @model_serializer(mode="wrap", when_used="json")
    def _serialize(
        self, handler: SerializerFunctionWrapHandler, info: SerializationInfo
    ) -> dict[str, _SerializedValue]:
        """Omit the implicit switch's own output key for this JSON dump."""
        serialized: dict[str, _SerializedValue] = handler(self)
        if "enabled" not in self.model_fields_set:
            alias = type(self).model_fields["enabled"].serialization_alias or "enabled"
            by_alias = info.by_alias
            if by_alias is None:
                by_alias = bool(type(self).model_config.get("serialize_by_alias", False))
            serialized.pop(alias if by_alias else "enabled", None)
        return serialized


class CheckerOverride(Contract):
    """Switch registered checkers for the paths or languages it names.

    An override needs at least one switch and may not both enable and disable
    the same checker. Empty ``languages`` and ``paths`` apply everywhere; a
    non-empty filter only applies where that scope is known.
    """

    enable: tuple[str, ...] = ()
    disable: tuple[str, ...] = ()
    languages: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()

    @field_validator("enable", "disable", "languages", "paths")
    @classmethod
    def reject_empty_entries(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        """Reject blank scopes and checker names before they reach resolution."""
        if any(not value for value in values):
            raise ValueError("Checker override entries must be non-empty")
        return values

    @field_validator("languages")
    @classmethod
    def validate_languages(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        """Apply the same identity predicate as ``pluvy.source.Language``.

        Language identity stays a canonical source contract; this contract only
        rejects values that could never name a registered language, and leaves
        membership to analyzer registration.
        """
        if any(not value.isidentifier() for value in values):
            raise ValueError(f"Invalid override language: {', '.join(values)}")
        return values

    @model_validator(mode="after")
    def validate_switches(self) -> Self:
        """Require one unambiguous switch set per override block."""
        if not self.enable and not self.disable:
            raise ValueError("Checker override must enable or disable a checker")
        conflict = set(self.enable).intersection(self.disable)
        if conflict:
            raise ValueError(f"Checker override conflicts: {', '.join(sorted(conflict))}")
        return self


@dataclass(frozen=True)
class CheckerDefinition:
    """Own a configuration key and the diagnostics governed by its switch."""

    name: str
    diagnostics: tuple[str, ...] = ()

    @property
    def rule_ids(self) -> tuple[str, ...]:
        return self.diagnostics or (self.name,)

    def configure(self, enabled: bool) -> CheckerState:
        return CheckerState(self, enabled)


@dataclass(frozen=True)
class CheckerState:
    """Expose execution switches without carrying or erasing option payloads."""

    definition: CheckerDefinition
    enabled: bool


class CheckerConfiguration(Contract):
    """Compose checker registrations while each owner retains its concrete fields."""

    model_config = ConfigDict(populate_by_name=True)

    def checker_states(self) -> tuple[CheckerState, ...]:
        """Allow typed policy fragments to contribute through cooperative composition."""
        return ()

    def explicit_states(self) -> tuple[CheckerState, ...]:
        """Report switches the policy declared instead of leaving them at the default."""
        return tuple(
            state
            for state in self.checker_states()
            if "enabled" in self._options(state.definition.name).model_fields_set
        )

    def _options(self, checker: str) -> CheckerOptions:
        value = getattr(self, self._fields()[checker])
        if not isinstance(value, CheckerOptions):
            raise TypeError(f"Checker options must inherit CheckerOptions: {checker}")
        return value

    def _fields(self) -> dict[str, str]:
        return {
            field.serialization_alias or name: name
            for name, field in type(self).model_fields.items()
        }

    @model_validator(mode="after")
    def validate_registrations(self) -> Self:
        names: set[str] = set()
        rules: set[str] = set()
        for state in self.checker_states():
            definition = state.definition
            if not definition.name or definition.name in names:
                raise ValueError(f"Duplicate or empty checker identity: {definition.name!r}")
            declared = definition.rule_ids
            if any(not rule for rule in declared) or len(set(declared)) != len(declared):
                raise ValueError(f"Invalid checker diagnostics: {definition.name}")
            if rules.intersection(declared):
                raise ValueError(f"Conflicting checker diagnostics: {definition.name}")
            names.add(definition.name)
            rules.update(declared)
        self._validate_fields(names)
        return self

    def _validate_fields(self, registered: set[str]) -> None:
        if set(self._fields()) != registered:
            raise ValueError("Checker fields and registrations differ")
