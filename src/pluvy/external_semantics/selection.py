"""Compile policy external semantic declarations into immutable per-language views."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from pluvy.external_semantics.catalog import ExternalSemanticCatalog
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    DecoderApi,
    EncoderApi,
    ErasedType,
    ExternalDeclaration,
    ExternalProfile,
    FieldConsumer,
    MemberEncoder,
    SiblingMethodReference,
    TypeAssertionApi,
    TypeParameterFactory,
)
from pluvy.policy.models import Policy
from pluvy.source import Language

type DeclarationKey = tuple[str, str, int]


@dataclass(frozen=True)
class IndexedDeclaration[DeclarationT: ExternalDeclaration]:
    """Bind one compiled declaration to its liveness key when project-owned."""

    declaration: DeclarationT
    key: DeclarationKey | None = None


type IndexedSiblingMethodReference = IndexedDeclaration[SiblingMethodReference]


@dataclass(frozen=True)
class LanguageExternalSemantics:
    """Immutable external semantic declarations indexed by active language identity."""

    sibling_method_references: tuple[IndexedSiblingMethodReference, ...] = ()
    field_consumers: Mapping[str, IndexedDeclaration[FieldConsumer]] = MappingProxyType({})
    encoder_apis: Mapping[str, IndexedDeclaration[EncoderApi]] = MappingProxyType({})
    member_encoders: Mapping[str, IndexedDeclaration[MemberEncoder]] = MappingProxyType({})
    decoder_apis: Mapping[str, IndexedDeclaration[DecoderApi]] = MappingProxyType({})
    erased_types: Mapping[str, IndexedDeclaration[ErasedType]] = MappingProxyType({})
    erased_type_names: Mapping[str, IndexedDeclaration[ErasedType]] = MappingProxyType({})
    type_parameter_factories: Mapping[str, IndexedDeclaration[TypeParameterFactory]] = (
        MappingProxyType({})
    )
    type_assertion_apis: Mapping[str, IndexedDeclaration[TypeAssertionApi]] = MappingProxyType({})

    def __post_init__(self) -> None:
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
            self, "type_assertion_apis", MappingProxyType(dict(self.type_assertion_apis))
        )


@dataclass(frozen=True)
class _ActiveProfile:
    profile: ExternalProfile
    origin: str | None


_EMPTY_LANGUAGE_SEMANTICS = LanguageExternalSemantics()


class _LanguageDeclarations:
    """Collect one language's declarations while rejecting duplicate semantic keys."""

    def __init__(self, language: Language) -> None:
        self._language = language
        self._seen: set[tuple[str, ...]] = set()
        self._sibling_method_references: list[IndexedSiblingMethodReference] = []
        self._field_consumers: dict[str, IndexedDeclaration[FieldConsumer]] = {}
        self._encoder_apis: dict[str, IndexedDeclaration[EncoderApi]] = {}
        self._member_encoders: dict[str, IndexedDeclaration[MemberEncoder]] = {}
        self._decoder_apis: dict[str, IndexedDeclaration[DecoderApi]] = {}
        self._erased_types: dict[str, IndexedDeclaration[ErasedType]] = {}
        self._erased_type_names: dict[str, IndexedDeclaration[ErasedType]] = {}
        self._type_parameter_factories: dict[str, IndexedDeclaration[TypeParameterFactory]] = {}
        self._type_assertion_apis: dict[str, IndexedDeclaration[TypeAssertionApi]] = {}

    def add(self, declaration: ExternalDeclaration, key: DeclarationKey | None) -> None:
        """Register one declaration in the index matching its concrete kind."""
        match declaration:
            case SiblingMethodReference():
                self._reserve((declaration.kind, declaration.annotation), declaration.annotation)
                self._sibling_method_references.append(IndexedDeclaration(declaration, key))
            case FieldConsumer():
                self._register_call(declaration, self._field_consumers, key)
            case EncoderApi():
                self._register_call(declaration, self._encoder_apis, key)
            case MemberEncoder():
                self._register(
                    declaration,
                    declaration.member_name,
                    (declaration.kind, declaration.member_name),
                    self._member_encoders,
                    key,
                )
            case DecoderApi():
                self._register_call(declaration, self._decoder_apis, key)
            case ErasedType():
                self._register_erased_type(declaration, key)
            case TypeParameterFactory():
                self._register_call(declaration, self._type_parameter_factories, key)
            case TypeAssertionApi():
                self._register_call(declaration, self._type_assertion_apis, key)

    def build(self) -> LanguageExternalSemantics:
        """Return the immutable view for this language's collected declarations."""
        return LanguageExternalSemantics(
            sibling_method_references=tuple(self._sibling_method_references),
            field_consumers=self._field_consumers,
            encoder_apis=self._encoder_apis,
            member_encoders=self._member_encoders,
            decoder_apis=self._decoder_apis,
            erased_types=self._erased_types,
            erased_type_names=self._erased_type_names,
            type_parameter_factories=self._type_parameter_factories,
            type_assertion_apis=self._type_assertion_apis,
        )

    def _reserve(self, semantic: tuple[str, ...], identity: str) -> None:
        if semantic in self._seen:
            raise ValueError(
                f"Conflicting external semantic declaration for {self._language}: {identity}"
            )
        self._seen.add(semantic)

    def _register[DeclarationT: ExternalDeclaration](
        self,
        declaration: DeclarationT,
        identity: str,
        semantic: tuple[str, ...],
        mapping: dict[str, IndexedDeclaration[DeclarationT]],
        key: DeclarationKey | None,
    ) -> None:
        self._reserve(semantic, identity)
        mapping[identity] = IndexedDeclaration(declaration, key)

    def _register_call[
        DeclarationT: (
            FieldConsumer | EncoderApi | DecoderApi | TypeParameterFactory | TypeAssertionApi
        )
    ](
        self,
        declaration: DeclarationT,
        mapping: dict[str, IndexedDeclaration[DeclarationT]],
        key: DeclarationKey | None,
    ) -> None:
        call = declaration.call
        self._register(declaration, call, (declaration.kind, call), mapping, key)

    def _register_erased_type(self, declaration: ErasedType, key: DeclarationKey | None) -> None:
        indexed = IndexedDeclaration(declaration, key)
        if declaration.evidence == "qualified_name":
            target = self._erased_types
            spellings: tuple[str, ...] = (declaration.name, *declaration.aliases)
        else:
            target = self._erased_type_names
            spellings = (declaration.name,)
        for spelling in spellings:
            self._reserve((declaration.kind, declaration.evidence, spelling), spelling)
        for spelling in spellings:
            target[spelling] = indexed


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
        declarations: dict[Language, _LanguageDeclarations] = {}
        for item in active:
            cls._add_profile(declarations, item)
        views = {language: declarations[language].build() for language in declarations}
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
    def _add_profile(
        cls,
        declarations: dict[Language, _LanguageDeclarations],
        active: _ActiveProfile,
    ) -> None:
        for language_id in active.profile.languages:
            language = Language(language_id)
            collector = declarations.setdefault(language, _LanguageDeclarations(language))
            for index, declaration in enumerate(active.profile.declarations):
                key = cls._declaration_key(active, index)
                collector.add(declaration, key)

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
