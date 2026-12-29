"""Validate built-in external semantic catalog loading failures and identity rules."""

import importlib.resources
from collections.abc import Iterator
from pathlib import Path

import pytest

import pluvy.external_semantics.catalog as catalog_module
from pluvy.external_semantics.catalog import ExternalSemanticCatalog
from pluvy.external_semantics.declarations import ExternalProfile, SiblingMethodReference


def _profile(identifier: str) -> ExternalProfile:
    return ExternalProfile(
        schema_version=1,
        id=identifier,
        languages=("java",),
        declarations=(SiblingMethodReference(annotation="example.Annotation", argument="value"),),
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


def _catalog_error() -> str:
    try:
        catalog = ExternalSemanticCatalog.builtin()
    except ValueError as error:
        return str(error)
    raise AssertionError(f"expected catalog failure, got {catalog!r}")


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
        '"declarations":[{"kind":"sibling_method_reference",'
        '"annotation":"example.A","argument":"value"}]}'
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
