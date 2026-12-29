"""Validate suppression external semantic declarations, channels and built-in profiles."""

import pytest
from pydantic import ValidationError

from pluvy.external_semantics import views as views_module
from pluvy.external_semantics.catalog import ExternalSemanticCatalog
from pluvy.external_semantics.declarations import (
    AnnotationSuppression,
    CommentSuppression,
    ConfiguredExternalProfile,
    ExternalDeclaration,
    ExternalProfile,
    ExternalSemanticsOptions,
)
from pluvy.external_semantics.selection import (
    DeclarationKey,
    ExternalSemantics,
    IndexedDeclaration,
    IndexedSiblingMethodReference,
    LanguageExternalSemantics,
)
from pluvy.policy.models import Policy
from pluvy.source import Language

_ORIGIN = "external_semantics/custom.json"
_NON_JAVA_LANGUAGES = (
    Language.PYTHON,
    Language.GO,
    Language.JAVASCRIPT,
    Language.TYPESCRIPT,
    Language.TSX,
    Language.RUST,
)
_LANGUAGES = (*_NON_JAVA_LANGUAGES, Language.JAVA)


def _builtin_ids() -> tuple[str, ...]:
    return tuple(profile.id for profile in ExternalSemanticCatalog.builtin().profiles)


def _profile(
    identifier: str,
    declarations: tuple[ExternalDeclaration, ...],
    *,
    origin: str | None = _ORIGIN,
    language: str = "java",
) -> ConfiguredExternalProfile:
    return ConfiguredExternalProfile(
        profile=ExternalProfile(
            schema_version=1,
            id=identifier,
            languages=(language,),
            declarations=declarations,
        ),
        origin=origin,
    )


def _policy(profiles: tuple[ConfiguredExternalProfile, ...] = ()) -> Policy:
    return Policy(
        external_semantics=ExternalSemanticsOptions(
            disable_builtin_profiles=_builtin_ids(),
            profiles=profiles,
        )
    )


def _semantics_error(policy: Policy) -> str:
    try:
        semantics = ExternalSemantics.from_policy(policy)
    except ValueError as error:
        return str(error)
    raise AssertionError(f"expected external semantic failure, got {semantics!r}")


@pytest.mark.parametrize(
    "marker",
    (
        "noqa",
        "pyright: ignore",
        "@ts-ignore",
        "CHECKSTYLE: OFF",
        "lint:ignore",
        "eslint-disable",
        "@SuppressWarnings",
    ),
)
def test_comment_suppression_markers_accept_literal_directives(marker: str) -> None:
    declaration = CommentSuppression(marker=marker)
    assert (declaration.kind, declaration.marker) == ("comment_suppression", marker)
    assert (declaration.evidence, declaration.case_sensitive, declaration.whitespace) == (
        "token",
        True,
        "exact",
    )
    assert (declaration.suffixes, declaration.channel) == ((), "comments")


@pytest.mark.parametrize(
    "marker",
    (
        "",
        " noqa",
        "noqa ",
        "a  b",
        "CHECKSTYLE:  OFF",
        "-",
        ":",
        "@",
        "-line",
        ":ignore",
        "noqa-",
        "noqa:",
        "noqa@",
        "a(b",
        "a)b",
        "a[b",
        "a]b",
        "a{b",
        "a}b",
        "a*b",
        "a+b",
        "a?b",
        "a.b",
        "a|b",
        "a^b",
        "a$b",
        "a\\b",
        "a/b",
        "nöqa",
        "禁止",
    ),
)
def test_comment_suppression_markers_reject_unsafe_or_blank_markers(marker: str) -> None:
    with pytest.raises(ValidationError):
        CommentSuppression(marker=marker)


def test_comment_suppression_suffixes_accept_and_reject_literals() -> None:
    declaration = CommentSuppression(marker="eslint-disable", suffixes=("-line", "-next-line"))
    assert declaration.suffixes == ("-line", "-next-line")
    with pytest.raises(ValidationError):
        CommentSuppression(marker="eslint-disable", suffixes=("-line", "-line"))


@pytest.mark.parametrize("suffix", ("", "_x", "a.b", "a b", "a*", "a?", "a/", "é"))
def test_comment_suppression_rejects_invalid_suffix_literals(suffix: str) -> None:
    with pytest.raises(ValidationError):
        CommentSuppression(marker="eslint-disable", suffixes=(suffix,))


def test_comment_suppression_accepts_known_channels() -> None:
    assert CommentSuppression(marker="noqa", channel="comments").channel == "comments"
    assert (
        CommentSuppression(marker="NOSONAR", channel="disabled_types").channel == "disabled_types"
    )


@pytest.mark.parametrize(
    "payload",
    (
        '{"marker":"noqa","channel":"other"}',
        '{"marker":"noqa","whitespace":"around"}',
        '{"marker":"noqa","case_sensitive":"false"}',
    ),
)
def test_comment_suppression_rejects_invalid_fields_from_json(payload: str) -> None:
    with pytest.raises(ValidationError):
        CommentSuppression.model_validate_json(payload)


def test_annotation_suppression_requires_qualified_resolved_names() -> None:
    resolved = AnnotationSuppression(annotation="com.example.Suppress")
    assert (resolved.kind, resolved.evidence) == ("annotation_suppression", "resolved")
    with pytest.raises(ValidationError):
        AnnotationSuppression(annotation="Suppress")
    simple = AnnotationSuppression(annotation="Suppress", evidence="simple_name")
    assert (simple.annotation, simple.evidence) == ("Suppress", "simple_name")
    qualified_simple = AnnotationSuppression(
        annotation="com.example.Suppress", evidence="simple_name"
    )
    assert qualified_simple.annotation == "com.example.Suppress"
    with pytest.raises(ValidationError):
        AnnotationSuppression(annotation="bad name", evidence="simple_name")


@pytest.mark.parametrize(
    ("first", "second", "identity"),
    (
        (
            CommentSuppression(marker="NOSONAR"),
            CommentSuppression(marker="nosonar"),
            "nosonar",
        ),
        (
            CommentSuppression(marker="CHECKSTYLE: OFF"),
            CommentSuppression(marker="checkstyle:off"),
            "checkstyle:off",
        ),
        (
            CommentSuppression(marker="CHECKSTYLE: OFF"),
            CommentSuppression(marker="checkstyle : off"),
            "checkstyle : off",
        ),
        (
            CommentSuppression(marker="NOSONAR", channel="comments"),
            CommentSuppression(marker="NOSONAR", channel="disabled_types"),
            "NOSONAR",
        ),
        (
            AnnotationSuppression(annotation="pkg.Suppress", evidence="simple_name"),
            AnnotationSuppression(annotation="Suppress", evidence="simple_name"),
            "Suppress",
        ),
        (
            AnnotationSuppression(annotation="pkg.Suppress"),
            AnnotationSuppression(annotation="pkg.Suppress"),
            "pkg.Suppress",
        ),
    ),
)
def test_conflicting_suppression_declarations_fail_closed(
    first: ExternalDeclaration,
    second: ExternalDeclaration,
    identity: str,
) -> None:
    policy = _policy(
        (
            _profile("first", (first,), origin="external_semantics/first.json"),
            _profile("second", (second,), origin="external_semantics/second.json"),
        )
    )
    assert _semantics_error(policy) == (
        f"Conflicting external semantic declaration for java: {identity}"
    )


def test_comment_suppression_conflicts_stay_isolated_by_language() -> None:
    policy = _policy(
        (
            _profile(
                "java-comments",
                (CommentSuppression(marker="NOSONAR", channel="disabled_types"),),
                language="java",
            ),
            _profile(
                "python-comments",
                (CommentSuppression(marker="nosonar", channel="disabled_types"),),
                language="python",
            ),
        )
    )
    semantics = ExternalSemantics.from_policy(policy)
    java = semantics.for_language(Language.JAVA)
    python = semantics.for_language(Language.PYTHON)
    assert [entry.declaration.marker for entry in java.disabled_type_comment_suppressions] == [
        "NOSONAR"
    ]
    assert [entry.declaration.marker for entry in python.disabled_type_comment_suppressions] == [
        "nosonar"
    ]


def test_comment_suppression_channels_split_and_preserve_order() -> None:
    declarations: tuple[ExternalDeclaration, ...] = (
        CommentSuppression(marker="alpha", channel="comments"),
        CommentSuppression(marker="beta", channel="disabled_types"),
        CommentSuppression(marker="gamma", channel="comments"),
        CommentSuppression(marker="delta", channel="disabled_types"),
    )
    view = ExternalSemantics.from_policy(
        _policy((_profile("channels", declarations),))
    ).for_language(Language.JAVA)
    assert [entry.declaration.marker for entry in view.comment_suppressions] == [
        "alpha",
        "gamma",
    ]
    assert [entry.declaration.marker for entry in view.disabled_type_comment_suppressions] == [
        "beta",
        "delta",
    ]
    assert [
        entry.key
        for entry in (*view.comment_suppressions, *view.disabled_type_comment_suppressions)
    ] == [
        (_ORIGIN, "channels", 0),
        (_ORIGIN, "channels", 2),
        (_ORIGIN, "channels", 1),
        (_ORIGIN, "channels", 3),
    ]


def test_annotation_suppression_indexes_split_resolved_and_simple_names() -> None:
    declarations = (
        AnnotationSuppression(annotation="pkg.Suppress"),
        AnnotationSuppression(annotation="pkg.Suppress", evidence="simple_name"),
    )
    view = ExternalSemantics.from_policy(
        _policy((_profile("annotations", declarations),))
    ).for_language(Language.JAVA)
    assert set(view.annotation_suppressions) == {"pkg.Suppress"}
    assert set(view.annotation_suppression_names) == {"Suppress"}
    resolved = view.annotation_suppressions["pkg.Suppress"]
    simple = view.annotation_suppression_names["Suppress"]
    assert resolved.declaration.evidence == "resolved"
    assert simple.declaration.evidence == "simple_name"
    assert resolved.key == (_ORIGIN, "annotations", 0)
    assert simple.key == (_ORIGIN, "annotations", 1)


def test_builtin_suppression_profiles_declare_expected_metadata() -> None:
    profiles = {profile.id: profile for profile in ExternalSemanticCatalog.builtin().profiles}
    foreign = profiles["foreign-suppressions"]
    assert foreign.languages == (
        "python",
        "go",
        "java",
        "javascript",
        "typescript",
        "tsx",
        "rust",
    )
    assert len(foreign.declarations) == 6
    assert all(declaration.kind == "comment_suppression" for declaration in foreign.declarations)
    static = profiles["java-static-analysis"]
    assert static.languages == ("java",)
    assert len(static.declarations) == 4
    assert [declaration.kind for declaration in static.declarations] == [
        "annotation_suppression",
        "comment_suppression",
        "comment_suppression",
        "comment_suppression",
    ]


def test_builtin_foreign_suppressions_compile_typed_comment_indexes() -> None:
    expected = (
        CommentSuppression(marker="noqa"),
        CommentSuppression(marker="pyright: ignore", whitespace="around_colon"),
        CommentSuppression(marker="mypy: ignore", whitespace="around_colon"),
        CommentSuppression(
            marker="eslint-disable",
            suffixes=("-line", "-next-line"),
        ),
        CommentSuppression(marker="nolint"),
        CommentSuppression(marker="lint:ignore"),
    )
    semantics = ExternalSemantics.from_policy(Policy())
    for language in _LANGUAGES:
        view = semantics.for_language(language)
        assert tuple(entry.declaration for entry in view.comment_suppressions) == expected
        assert all(entry.key is None for entry in view.comment_suppressions)
    for language in _NON_JAVA_LANGUAGES:
        view = semantics.for_language(language)
        assert view.disabled_type_comment_suppressions == ()
        assert view.annotation_suppressions == {}
        assert view.annotation_suppression_names == {}


def test_builtin_java_static_analysis_compiles_disabled_type_indexes() -> None:
    java = ExternalSemantics.from_policy(Policy()).for_language(Language.JAVA)
    expected = (
        CommentSuppression(marker="NOSONAR", case_sensitive=False, channel="disabled_types"),
        CommentSuppression(
            marker="CHECKSTYLE: OFF",
            case_sensitive=False,
            whitespace="around_colon",
            channel="disabled_types",
        ),
        CommentSuppression(marker="noinspection", case_sensitive=False, channel="disabled_types"),
    )
    assert tuple(entry.declaration for entry in java.disabled_type_comment_suppressions) == expected
    assert all(entry.key is None for entry in java.disabled_type_comment_suppressions)
    assert java.annotation_suppressions == {}
    assert set(java.annotation_suppression_names) == {"SuppressFBWarnings"}
    entry = java.annotation_suppression_names["SuppressFBWarnings"]
    assert entry.declaration == AnnotationSuppression(
        annotation="SuppressFBWarnings", evidence="simple_name"
    )
    assert entry.key is None


def test_disabling_builtin_suppression_profiles_clears_their_indexes() -> None:
    without_foreign = ExternalSemantics.from_policy(
        Policy(
            external_semantics=ExternalSemanticsOptions(
                disable_builtin_profiles=("foreign-suppressions",)
            )
        )
    )
    assert without_foreign.for_language(Language.PYTHON).comment_suppressions == ()
    java_without_foreign = without_foreign.for_language(Language.JAVA)
    assert java_without_foreign.comment_suppressions == ()
    assert [
        entry.declaration.marker
        for entry in java_without_foreign.disabled_type_comment_suppressions
    ] == ["NOSONAR", "CHECKSTYLE: OFF", "noinspection"]
    assert set(java_without_foreign.annotation_suppression_names) == {"SuppressFBWarnings"}
    without_static = ExternalSemantics.from_policy(
        Policy(
            external_semantics=ExternalSemanticsOptions(
                disable_builtin_profiles=("java-static-analysis",)
            )
        )
    )
    java_without_static = without_static.for_language(Language.JAVA)
    assert len(java_without_static.comment_suppressions) == 6
    assert java_without_static.disabled_type_comment_suppressions == ()
    assert java_without_static.annotation_suppression_names == {}
    assert java_without_static.annotation_suppressions == {}
    without_both = ExternalSemantics.from_policy(
        Policy(
            external_semantics=ExternalSemanticsOptions(
                disable_builtin_profiles=("foreign-suppressions", "java-static-analysis")
            )
        )
    )
    java_without_both = without_both.for_language(Language.JAVA)
    assert java_without_both.comment_suppressions == ()
    assert java_without_both.disabled_type_comment_suppressions == ()
    assert java_without_both.annotation_suppression_names == {}


def test_disabled_builtin_suppression_profile_can_be_replaced() -> None:
    replacement = _profile(
        "java-static-analysis",
        (CommentSuppression(marker="customNoSonar", channel="disabled_types"),),
        origin="external_semantics/java-static-analysis.json",
    )
    policy = Policy(
        external_semantics=ExternalSemanticsOptions(
            disable_builtin_profiles=("java-static-analysis",),
            profiles=(replacement,),
        )
    )
    java = ExternalSemantics.from_policy(policy).for_language(Language.JAVA)
    assert [entry.declaration.marker for entry in java.disabled_type_comment_suppressions] == [
        "customNoSonar"
    ]
    assert java.disabled_type_comment_suppressions[0].key == (
        "external_semantics/java-static-analysis.json",
        "java-static-analysis",
        0,
    )
    assert java.annotation_suppression_names == {}
    assert len(java.comment_suppressions) == 6


@pytest.mark.parametrize("identifier", ("unknown-profile", "foreign-suppressions-extra"))
def test_unknown_builtin_profile_identifier_fails_closed(identifier: str) -> None:
    policy = Policy(
        external_semantics=ExternalSemanticsOptions(disable_builtin_profiles=(identifier,))
    )
    assert _semantics_error(policy) == f"Unknown built-in external semantic profile: {identifier}"


def test_selection_reexports_view_symbols() -> None:
    assert DeclarationKey is views_module.DeclarationKey
    assert IndexedDeclaration is views_module.IndexedDeclaration
    assert IndexedSiblingMethodReference is views_module.IndexedSiblingMethodReference
    assert LanguageExternalSemantics is views_module.LanguageExternalSemantics
