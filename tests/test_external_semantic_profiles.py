"""Validate external semantic profile contracts, compilation and resource catalogs."""

import importlib.resources
from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import ValidationError

import pluvy.external_semantics.catalog as catalog_module
from pluvy.analysis.context import TreeContext
from pluvy.analysis.session import AnalysisSession
from pluvy.diagnostics import AnalysisError
from pluvy.external_semantics.catalog import ExternalSemanticCatalog
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    ExternalProfile,
    ExternalSemanticsOptions,
    SiblingMethodReference,
)
from pluvy.external_semantics.selection import (
    DeclarationKey,
    ExternalSemantics,
    ExternalSemanticUsage,
)
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Policy, PolicyDocument
from pluvy.source import Language, Source

_LANGUAGES = (
    Language.PYTHON,
    Language.GO,
    Language.JAVA,
    Language.JAVASCRIPT,
    Language.TYPESCRIPT,
    Language.TSX,
    Language.RUST,
)


def _profile(
    identifier: str,
    *,
    language: str = "java",
    annotation: str = "example.Annotation",
) -> ExternalProfile:
    return ExternalProfile(
        schema_version=1,
        id=identifier,
        languages=(language,),
        declarations=(SiblingMethodReference(annotation=annotation, argument="value"),),
    )


def _configured(
    identifier: str,
    *,
    origin: str | None = "external_semantics/custom.json",
    language: str = "java",
    annotation: str = "example.Annotation",
) -> ConfiguredExternalProfile:
    return ConfiguredExternalProfile(
        profile=_profile(identifier, language=language, annotation=annotation),
        origin=origin,
    )


def _options(
    profiles: tuple[ConfiguredExternalProfile, ...] = (),
    disable: tuple[str, ...] = (),
) -> ExternalSemanticsOptions:
    return ExternalSemanticsOptions(
        disable_builtin_profiles=disable,
        profiles=profiles,
    )


@pytest.fixture(autouse=True)
def _guard_catalog_cache() -> Iterator[None]:
    catalog_module._builtin_catalog.cache_clear()
    try:
        yield
    finally:
        catalog_module._builtin_catalog.cache_clear()


def _use_resource_root(monkeypatch: pytest.MonkeyPatch, package: Path) -> None:
    def fake_files(name: str) -> Path:
        assert name == "pluvy.external_semantics"
        return package

    monkeypatch.setattr(importlib.resources, "files", fake_files)


def _semantics_error(policy: Policy) -> str:
    try:
        semantics = ExternalSemantics.from_policy(policy)
    except ValueError as error:
        return str(error)
    raise AssertionError(f"expected external semantic failure, got {semantics!r}")


def _catalog_error() -> str:
    try:
        catalog = ExternalSemanticCatalog.builtin()
    except ValueError as error:
        return str(error)
    raise AssertionError(f"expected catalog failure, got {catalog!r}")


def _context_semantics_error(context: TreeContext) -> str:
    try:
        semantics = context.require_external_semantics()
    except AnalysisError as error:
        return str(error)
    raise AssertionError(f"expected context failure, got {semantics!r}")


def test_builtin_junit5_profile_compiles_for_all_seven_languages() -> None:
    semantics = ExternalSemantics.from_policy(Policy())
    references = semantics.for_language(Language.JAVA).sibling_method_references
    assert len(references) == 1
    reference = references[0]
    assert reference.key is None
    assert reference.declaration.kind == "sibling_method_reference"
    assert reference.declaration.annotation == "org.junit.jupiter.params.provider.MethodSource"
    assert reference.declaration.argument == "value"
    assert reference.declaration.default_to_annotated_name is True
    assert reference.declaration.target == "sibling_method"
    for lang in _LANGUAGES:
        view = semantics.for_language(lang)
        expected = 1 if lang is Language.JAVA else 0
        assert len(view.sibling_method_references) == expected
    assert semantics.for_language(Language("kotlin")).sibling_method_references == ()


@pytest.mark.parametrize(
    "payload",
    [
        (
            '{"schema_version":2,"id":"custom","languages":["java"],'
            '"declarations":[{"annotation":"a.A","argument":"value"}]}'
        ),
        (
            '{"schema_version":true,"id":"custom","languages":["java"],'
            '"declarations":[{"annotation":"a.A","argument":"value"}]}'
        ),
        (
            '{"schema_version":1.0,"id":"custom","languages":["java"],'
            '"declarations":[{"annotation":"a.A","argument":"value"}]}'
        ),
        (
            '{"schema_version":1,"id":"Custom","languages":["java"],'
            '"declarations":[{"annotation":"a.A","argument":"value"}]}'
        ),
        (
            '{"schema_version":1,"id":"custom","languages":[],'
            '"declarations":[{"annotation":"a.A","argument":"value"}]}'
        ),
        (
            '{"schema_version":1,"id":"custom","languages":["java","java"],'
            '"declarations":[{"annotation":"a.A","argument":"value"}]}'
        ),
        (
            '{"schema_version":1,"id":"custom","languages":["c++"],'
            '"declarations":[{"annotation":"a.A","argument":"value"}]}'
        ),
        '{"schema_version":1,"id":"custom","languages":["java"],"declarations":[]}',
        (
            '{"schema_version":1,"id":"custom","languages":["java"],'
            '"declarations":[{"annotation":"","argument":"value"}]}'
        ),
        (
            '{"schema_version":1,"id":"custom","languages":["java"],'
            '"declarations":[{"annotation":"a A","argument":"value"}]}'
        ),
        (
            '{"schema_version":1,"id":"custom","languages":["java"],'
            '"declarations":[{"annotation":"a.*","argument":"value"}]}'
        ),
        (
            '{"schema_version":1,"id":"custom","languages":["java"],'
            '"declarations":[{"annotation":"Factory","argument":"value"}]}'
        ),
        (
            '{"schema_version":1,"id":"custom","languages":["java"],'
            '"declarations":[{"annotation":"a..A","argument":"value"}]}'
        ),
        (
            '{"schema_version":1,"id":"custom","languages":["java"],'
            '"declarations":[{"annotation":".a.A","argument":"value"}]}'
        ),
        (
            '{"schema_version":1,"id":"custom","languages":["java"],'
            '"declarations":[{"annotation":"a.A.","argument":"value"}]}'
        ),
        (
            '{"schema_version":1,"id":"custom","languages":["java"],'
            '"declarations":[{"annotation":"a.A","argument":""}]}'
        ),
        (
            '{"schema_version":1,"id":"custom","languages":["java"],'
            '"declarations":[{"annotation":"a.A","argument":"value","kind":"other"}]}'
        ),
        (
            '{"schema_version":1,"id":"custom","languages":["java"],'
            '"declarations":[{"annotation":"a.A","argument":"value",'
            '"default_to_annotated_name":"true"}]}'
        ),
        (
            '{"schema_version":1,"id":"custom","languages":["java"],"extra":1,'
            '"declarations":[{"annotation":"a.A","argument":"value"}]}'
        ),
    ],
)
def test_invalid_profile_documents_are_rejected(payload: str) -> None:
    with pytest.raises(ValidationError):
        ExternalProfile.model_validate_json(payload)


def test_document_rejects_inline_profiles_while_policy_runtime_accepts_them() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        PolicyDocument.model_validate_json('{"external_semantics":{"profiles":[]}}')
    document = PolicyDocument.model_validate_json(
        '{"external_semantics":{"disable_builtin_profiles":["junit5"]}}'
    )
    assert document.external_semantics.disable_builtin_profiles == ("junit5",)
    profile = _configured("custom")
    policy = Policy(external_semantics=_options((profile,)))
    assert policy.external_semantics.profiles == (profile,)


def test_with_profiles_shares_validated_values() -> None:
    profile = _profile("custom")
    profiles = (
        ConfiguredExternalProfile(profile=profile, origin="external_semantics/custom.json"),
    )
    document = PolicyDocument.model_validate_json(
        '{"include":["app.py"],"exclude":["generated/*"],"third_party_modules":["vendor"],'
        '"external_semantics":{"disable_builtin_profiles":["junit5"]}}'
    )
    policy = document.with_profiles(profiles)
    assert policy.include == document.include
    assert policy.exclude == document.exclude
    assert policy.third_party_modules == document.third_party_modules
    assert policy.checkers == document.checkers
    assert policy.external_semantics.profiles == profiles
    assert (
        policy.external_semantics.disable_builtin_profiles
        == document.external_semantics.disable_builtin_profiles
    )
    assert policy.external_semantics.profiles[0].profile == profile


def test_runtime_policy_serializes_without_profiles(tmp_path: Path) -> None:
    profile = _configured("custom")
    populated_path = Path(tmp_path / "populated.json")
    populated_path.write_text(
        Policy(external_semantics=_options((profile,))).model_dump_json(by_alias=True)
    )
    populated_text = populated_path.read_text()
    assert '"profiles"' not in populated_text
    document = PolicyDocument.model_validate_json(populated_text)
    assert document.external_semantics.disable_builtin_profiles == ()
    empty_path = Path(tmp_path / "empty.json")
    empty_path.write_text(Policy().model_dump_json())
    assert '"profiles"' not in empty_path.read_text()
    assert PolicyDocument.model_validate_json(empty_path.read_text()) == PolicyDocument()


def test_disable_builtin_profiles_filters_and_unknown_identifier_fails_closed() -> None:
    disabled = Policy(external_semantics=_options(disable=("junit5",)))
    assert (
        ExternalSemantics.from_policy(disabled)
        .for_language(Language.JAVA)
        .sibling_method_references
        == ()
    )
    replacement = Policy(
        external_semantics=_options(
            profiles=(
                _configured(
                    "junit5",
                    origin="external_semantics/junit5.json",
                    annotation="example.Replacement",
                ),
            ),
            disable=("junit5",),
        )
    )
    references = (
        ExternalSemantics.from_policy(replacement)
        .for_language(Language.JAVA)
        .sibling_method_references
    )
    assert [reference.declaration.annotation for reference in references] == ["example.Replacement"]
    assert references[0].key == ("external_semantics/junit5.json", "junit5", 0)
    unknown = Policy(external_semantics=_options(disable=("missing",)))
    assert "Unknown built-in external semantic profile" in _semantics_error(unknown)


def test_duplicate_custom_identifiers_and_builtin_identifier_conflicts_fail_closed() -> None:
    duplicate = Policy(
        external_semantics=_options(
            profiles=(
                _configured("custom"),
                _configured("custom", annotation="example.Other"),
            )
        )
    )
    assert "Duplicate external semantic profile identifier" in _semantics_error(duplicate)
    builtin_conflict = Policy(external_semantics=_options(profiles=(_configured("junit5"),)))
    assert "conflicts with enabled built-in" in _semantics_error(builtin_conflict)


def test_conflicting_semantic_keys_fail_closed_but_languages_stay_separate() -> None:
    conflict = Policy(
        external_semantics=_options(
            profiles=(
                _configured(
                    "first",
                    origin="external_semantics/first.json",
                    annotation="example.Shared",
                ),
                _configured(
                    "second",
                    origin="external_semantics/second.json",
                    annotation="example.Shared",
                ),
            )
        )
    )
    assert "Conflicting external semantic declaration" in _semantics_error(conflict)
    separated = Policy(
        external_semantics=_options(
            profiles=(
                _configured(
                    "java-profile",
                    origin="external_semantics/java-profile.json",
                    language="java",
                    annotation="example.Shared",
                ),
                _configured(
                    "python-profile",
                    origin="external_semantics/python-profile.json",
                    language="python",
                    annotation="example.Shared",
                ),
            ),
            disable=("junit5",),
        )
    )
    semantics = ExternalSemantics.from_policy(separated)
    assert len(semantics.for_language(Language.JAVA).sibling_method_references) == 1
    assert len(semantics.for_language(Language.PYTHON).sibling_method_references) == 1


def test_custom_profile_keys_track_origin_and_open_language_views() -> None:
    profile = ExternalProfile(
        schema_version=1,
        id="custom",
        languages=("java",),
        declarations=(
            SiblingMethodReference(annotation="example.First", argument="value"),
            SiblingMethodReference(annotation="example.Second", argument="value"),
        ),
    )
    memory = _configured(
        "kotlin-profile",
        origin=None,
        language="kotlin",
        annotation="example.Kotlin",
    )
    policy = Policy(
        external_semantics=_options(
            profiles=(
                ConfiguredExternalProfile(
                    profile=profile,
                    origin="external_semantics/custom.json",
                ),
                memory,
            ),
            disable=("junit5",),
        )
    )
    semantics = ExternalSemantics.from_policy(policy)
    assert set(semantics._views) == {Language.JAVA, Language("kotlin")}
    references = semantics.for_language(Language.JAVA).sibling_method_references
    assert [reference.key for reference in references] == [
        ("external_semantics/custom.json", "custom", 0),
        ("external_semantics/custom.json", "custom", 1),
    ]
    assert [reference.declaration.annotation for reference in references] == [
        "example.First",
        "example.Second",
    ]
    kotlin = semantics.for_language(Language("kotlin")).sibling_method_references
    assert len(kotlin) == 1
    assert kotlin[0].key is None
    assert kotlin[0].declaration.annotation == "example.Kotlin"


def test_usage_records_independent_session_keys() -> None:
    first: DeclarationKey = ("external_semantics/a.json", "a", 0)
    second: DeclarationKey = ("external_semantics/b.json", "b", 0)
    usage = ExternalSemanticUsage()
    assert usage.matched() == frozenset()
    usage.record(first)
    usage.record(first)
    other = ExternalSemanticUsage()
    other.record(second)
    assert usage.matched() == frozenset({first})
    assert other.matched() == frozenset({second})


def test_tree_context_requires_external_semantics_and_usage_wiring() -> None:
    source = Source("app.py", b"value = 1\n", Language.PYTHON)
    context = TreeContext(source, tree_parser(Language.PYTHON).tree(source), Policy())
    assert "External semantics" in _context_semantics_error(context)
    with pytest.raises(AnalysisError, match="External semantic usage"):
        context.record_external_semantic_match(("external_semantics/a.json", "a", 0))


def test_analysis_session_attaches_external_semantics_and_usage() -> None:
    session = AnalysisSession(Policy())
    source = Source("app.py", b"value = 1\n", Language.PYTHON)
    context = session.context(source, tree_parser(Language.PYTHON))
    semantics = context.require_external_semantics()
    assert semantics is session.external_semantics
    assert context.external_semantic_usage is session.external_semantic_usage
    key: DeclarationKey = ("external_semantics/custom.json", "custom", 0)
    context.record_external_semantic_match(key)
    assert session.external_semantic_usage.matched() == frozenset({key})


def test_catalog_missing_profiles_directory_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    package = tmp_path / "package"
    package.mkdir()
    _use_resource_root(monkeypatch, package)
    assert "directory is missing" in _catalog_error()


def test_catalog_corrupt_profile_resource_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    package = tmp_path / "package"
    profiles = package / "profiles"
    profiles.mkdir(parents=True)
    (profiles / "broken.json").write_text("{")
    _use_resource_root(monkeypatch, package)
    assert "Invalid external semantic profile resource" in _catalog_error()


def test_catalog_empty_profiles_directory_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    package = tmp_path / "package"
    profiles = package / "profiles"
    profiles.mkdir(parents=True)
    _use_resource_root(monkeypatch, package)
    assert "missing" in _catalog_error()


def test_catalog_filename_and_id_mismatch_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    package = tmp_path / "package"
    profiles = package / "profiles"
    profiles.mkdir(parents=True)
    (profiles / "custom.json").write_text(
        '{"schema_version":1,"id":"other","languages":["java"],'
        '"declarations":[{"annotation":"example.A","argument":"value"}]}'
    )
    _use_resource_root(monkeypatch, package)
    assert "does not match id" in _catalog_error()


def test_catalog_rejects_duplicate_identifiers_and_sorts_profiles() -> None:
    alpha = _profile("alpha")
    zeta = _profile("zeta")
    catalog = ExternalSemanticCatalog(profiles=(zeta, alpha))
    assert [profile.id for profile in catalog.profiles] == ["alpha", "zeta"]
    with pytest.raises(ValueError, match="Duplicate built-in external semantic profile"):
        ExternalSemanticCatalog(profiles=(alpha, alpha))
