"""Compile policy external semantic declarations into immutable per-language views."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from pluvy.external_semantics.catalog import ExternalSemanticCatalog
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    ExternalProfile,
    SiblingMethodReference,
)
from pluvy.policy.models import Policy
from pluvy.source import Language

type DeclarationKey = tuple[str, str, int]


@dataclass(frozen=True)
class IndexedSiblingMethodReference:
    """Bind one compiled declaration to its liveness key when project-owned."""

    declaration: SiblingMethodReference
    key: DeclarationKey | None = None


@dataclass(frozen=True)
class LanguageExternalSemantics:
    """Immutable external semantic references active for one language identity."""

    sibling_method_references: tuple[IndexedSiblingMethodReference, ...] = ()


@dataclass(frozen=True)
class _ActiveProfile:
    profile: ExternalProfile
    origin: str | None


_EMPTY_LANGUAGE_SEMANTICS = LanguageExternalSemantics()


@dataclass(frozen=True)
class ExternalSemantics:
    """Immutable compiled views keyed by open language identity values."""

    _views: Mapping[Language, LanguageExternalSemantics]

    def __post_init__(self) -> None:
        object.__setattr__(self, "_views", MappingProxyType(dict(self._views)))

    @classmethod
    def from_policy(
        cls,
        policy: Policy,
        catalog: ExternalSemanticCatalog | None = None,
    ) -> ExternalSemantics:
        """Validate and compile all enabled built-in and project profiles."""
        builtins = catalog if catalog is not None else ExternalSemanticCatalog.builtin()
        active = cls._active_profiles(policy, builtins)
        entries = cls._compile_entries(active)
        views = {
            language: LanguageExternalSemantics(tuple(references))
            for language, references in entries.items()
        }
        return cls(MappingProxyType(views))

    def for_language(self, language: Language) -> LanguageExternalSemantics:
        """Return the compiled view, or a typed empty view for undeclared languages."""
        return self._views.get(language, _EMPTY_LANGUAGE_SEMANTICS)

    @classmethod
    def _active_profiles(
        cls,
        policy: Policy,
        catalog: ExternalSemanticCatalog,
    ) -> tuple[_ActiveProfile, ...]:
        options = policy.external_semantics
        known = {profile.id for profile in catalog.profiles}
        for profile_id in options.disable_builtin_profiles:
            if profile_id not in known:
                raise ValueError(f"Unknown built-in external semantic profile: {profile_id}")
        disabled = frozenset(options.disable_builtin_profiles)
        enabled = tuple(
            _ActiveProfile(profile, None)
            for profile in catalog.profiles
            if profile.id not in disabled
        )
        enabled_ids = {profile.profile.id for profile in enabled}
        custom = cls._custom_profiles(options.profiles, enabled_ids)
        return (*enabled, *custom)

    @classmethod
    def _custom_profiles(
        cls,
        configured: tuple[ConfiguredExternalProfile, ...],
        enabled_ids: set[str],
    ) -> tuple[_ActiveProfile, ...]:
        seen: set[str] = set()
        active: list[_ActiveProfile] = []
        for item in configured:
            identifier = item.profile.id
            if identifier in seen:
                raise ValueError(f"Duplicate external semantic profile identifier: {identifier}")
            if identifier in enabled_ids:
                raise ValueError(
                    f"External semantic profile conflicts with enabled built-in: {identifier}"
                )
            seen.add(identifier)
            active.append(_ActiveProfile(item.profile, item.origin))
        return tuple(active)

    @classmethod
    def _compile_entries(
        cls,
        active: tuple[_ActiveProfile, ...],
    ) -> dict[Language, list[IndexedSiblingMethodReference]]:
        entries: dict[Language, list[IndexedSiblingMethodReference]] = {}
        seen: set[tuple[Language, str]] = set()
        for item in active:
            cls._add_profile(entries, seen, item)
        return entries

    @classmethod
    def _add_profile(
        cls,
        entries: dict[Language, list[IndexedSiblingMethodReference]],
        seen: set[tuple[Language, str]],
        active: _ActiveProfile,
    ) -> None:
        for language_id in active.profile.languages:
            language = Language(language_id)
            references = entries.setdefault(language, [])
            for index, declaration in enumerate(active.profile.declarations):
                semantic_key = language, declaration.annotation
                if semantic_key in seen:
                    raise ValueError(
                        "Conflicting external semantic declaration for "
                        f"{language}: {declaration.annotation}"
                    )
                seen.add(semantic_key)
                key = cls._declaration_key(active, index)
                references.append(IndexedSiblingMethodReference(declaration, key))

    @classmethod
    def _declaration_key(cls, active: _ActiveProfile, index: int) -> DeclarationKey | None:
        if active.origin is None:
            return None
        return active.origin, active.profile.id, index


class ExternalSemanticUsage:
    """Mutable per-session record of matched project-owned declarations."""

    def __init__(self) -> None:
        self._matched: set[DeclarationKey] = set()

    def record(self, key: DeclarationKey) -> None:
        """Record one matched project declaration key."""
        self._matched.add(key)

    def matched(self) -> frozenset[DeclarationKey]:
        """Return the immutable set of keys matched so far in this session."""
        return frozenset(self._matched)
