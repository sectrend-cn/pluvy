"""Compile policy external semantic declarations into immutable per-language views."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from pluvy.external_semantics.catalog import ExternalSemanticCatalog
from pluvy.external_semantics.declarations import (
    AnnotationSuppression,
    AssertionApi,
    CommentSuppression,
    ConfiguredExternalProfile,
    DecoderApi,
    EncoderApi,
    ErasedType,
    ExpectationApi,
    ExternalDeclaration,
    ExternalProfile,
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
from pluvy.external_semantics.views import (
    DeclarationKey,
    IndexedAnnotationSuppression,
    IndexedDeclaration,
    IndexedSiblingMethodReference,
    LanguageExternalSemantics,
)
from pluvy.policy.models import Policy
from pluvy.source import Language

__all__ = (
    "DeclarationKey",
    "IndexedDeclaration",
    "IndexedSiblingMethodReference",
    "LanguageExternalSemantics",
)


def _terminal_name(value: str) -> str:
    """Return the last dot or :: separated segment of a qualified name."""
    return value.replace("::", ".").rsplit(".", maxsplit=1)[-1]


def _normalized_comment_marker(marker: str) -> str:
    """Normalize colon whitespace and case for comment marker conflicts."""
    return ": ".join(part.strip() for part in marker.casefold().split(":"))


@dataclass(frozen=True)
class _Profile:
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
        self._test_annotations: dict[str, IndexedDeclaration[TestAnnotation]] = {}
        self._test_annotation_names: dict[str, IndexedDeclaration[TestAnnotation]] = {}
        self._test_decorator_exclusions: dict[str, IndexedDeclaration[TestDecoratorExclusion]] = {}
        self._test_call_declarations: dict[str, IndexedDeclaration[TestCallDeclaration]] = {}
        self._test_attributes: dict[str, IndexedDeclaration[TestAttribute]] = {}
        self._test_attribute_suffixes: dict[str, IndexedDeclaration[TestAttribute]] = {}
        self._assertion_apis: dict[str, IndexedDeclaration[AssertionApi]] = {}
        self._raises_apis: dict[str, IndexedDeclaration[RaisesApi]] = {}
        self._expectation_apis: dict[str, IndexedDeclaration[ExpectationApi]] = {}
        self._annotation_suppressions: dict[str, IndexedAnnotationSuppression] = {}
        self._annotation_suppression_names: dict[str, IndexedAnnotationSuppression] = {}
        self._comment_suppressions: list[IndexedDeclaration[CommentSuppression]] = []
        self._disabled_type_comment_suppressions: list[IndexedDeclaration[CommentSuppression]] = []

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
            case _:
                self._add_extension(declaration, key)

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
            test_annotations=self._test_annotations,
            test_annotation_names=self._test_annotation_names,
            test_decorator_exclusions=self._test_decorator_exclusions,
            test_call_declarations=self._test_call_declarations,
            test_attributes=self._test_attributes,
            test_attribute_suffixes=self._test_attribute_suffixes,
            assertion_apis=self._assertion_apis,
            raises_apis=self._raises_apis,
            expectation_apis=self._expectation_apis,
            annotation_suppressions=self._annotation_suppressions,
            annotation_suppression_names=self._annotation_suppression_names,
            comment_suppressions=tuple(self._comment_suppressions),
            disabled_type_comment_suppressions=tuple(self._disabled_type_comment_suppressions),
        )

    def _add_extension(self, declaration: ExternalDeclaration, key: DeclarationKey | None) -> None:
        match declaration:
            case AssertionApi():
                self._reserve((declaration.kind, declaration.owner), declaration.owner)
                self._assertion_apis[declaration.owner] = IndexedDeclaration(declaration, key)
            case RaisesApi():
                call = _terminal_name(declaration.call)
                self._reserve((declaration.kind, declaration.evidence, call), call)
                self._raises_apis[call] = IndexedDeclaration(declaration, key)
            case ExpectationApi():
                self._reserve((declaration.kind, declaration.factory), declaration.factory)
                self._expectation_apis[declaration.factory] = IndexedDeclaration(declaration, key)
            case CommentSuppression():
                marker = _normalized_comment_marker(declaration.marker)
                self._reserve((declaration.kind, marker), declaration.marker)
                target = (
                    self._comment_suppressions
                    if declaration.channel == "comments"
                    else self._disabled_type_comment_suppressions
                )
                target.append(IndexedDeclaration(declaration, key))
            case AnnotationSuppression():
                resolved = declaration.evidence == "resolved"
                annotation = declaration.annotation
                spelling = annotation if resolved else _terminal_name(annotation)
                mapping = (
                    self._annotation_suppressions
                    if resolved
                    else self._annotation_suppression_names
                )
                self._reserve((declaration.kind, declaration.evidence, spelling), spelling)
                mapping[spelling] = IndexedDeclaration(declaration, key)
            case _:
                self._add_test(declaration, key)

    def _add_test(self, declaration: ExternalDeclaration, key: DeclarationKey | None) -> None:
        match declaration:
            case TestAnnotation():
                resolved = declaration.evidence == "resolved"
                annotation = declaration.annotation
                spelling = annotation if resolved else _terminal_name(annotation)
                annotation_index = (
                    self._test_annotations if resolved else self._test_annotation_names
                )
                self._reserve((declaration.kind, declaration.evidence, spelling), spelling)
                annotation_index[spelling] = IndexedDeclaration(declaration, key)
            case TestDecoratorExclusion():
                decorator = _terminal_name(declaration.decorator)
                self._reserve((declaration.kind, declaration.evidence, decorator), decorator)
                self._test_decorator_exclusions[decorator] = IndexedDeclaration(declaration, key)
            case TestCallDeclaration():
                call = declaration.call
                self._reserve((declaration.kind, declaration.evidence, call), call)
                self._test_call_declarations[call] = IndexedDeclaration(declaration, key)
            case TestAttribute():
                path = declaration.path
                attribute_index = (
                    self._test_attributes
                    if declaration.evidence == "path"
                    else self._test_attribute_suffixes
                )
                self._reserve((declaration.kind, declaration.evidence, path), path)
                attribute_index[path] = IndexedDeclaration(declaration, key)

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
        declarations: dict[Language, _LanguageDeclarations] = {}
        for item in cls._activate(policy, builtins):
            origin = item.origin
            for language_id in item.profile.languages:
                language = Language(language_id)
                collector = declarations.setdefault(language, _LanguageDeclarations(language))
                for index, declaration in enumerate(item.profile.declarations):
                    key: DeclarationKey | None = (
                        None if origin is None else (origin, item.profile.id, index)
                    )
                    collector.add(declaration, key)
        views = {language: declarations[language].build() for language in declarations}
        return cls(MappingProxyType(views))

    def for_language(self, language: Language) -> LanguageExternalSemantics:
        """Return the compiled view, or a typed empty view for undeclared languages."""
        return self._views.get(language, _EMPTY_LANGUAGE_SEMANTICS)

    @classmethod
    def _activate(cls, policy: Policy, catalog: ExternalSemanticCatalog) -> tuple[_Profile, ...]:
        options = policy.external_semantics
        known = {profile.id for profile in catalog.profiles}
        for profile_id in options.disable_builtin_profiles:
            if profile_id not in known:
                raise ValueError(f"Unknown built-in external semantic profile: {profile_id}")
        disabled = frozenset(options.disable_builtin_profiles)
        enabled = tuple(
            _Profile(profile, None) for profile in catalog.profiles if profile.id not in disabled
        )
        enabled_ids = {profile.profile.id for profile in enabled}
        custom = cls._custom_profiles(options.profiles, enabled_ids)
        return (*enabled, *custom)

    @classmethod
    def _custom_profiles(
        cls,
        configured: tuple[ConfiguredExternalProfile, ...],
        enabled_ids: set[str],
    ) -> tuple[_Profile, ...]:
        seen: set[str] = set()
        active: list[_Profile] = []
        for item in configured:
            identifier = item.profile.id
            if identifier in seen:
                raise ValueError(f"Duplicate external semantic profile identifier: {identifier}")
            if identifier in enabled_ids:
                raise ValueError(
                    f"External semantic profile conflicts with enabled built-in: {identifier}"
                )
            seen.add(identifier)
            active.append(_Profile(item.profile, item.origin))
        return tuple(active)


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
