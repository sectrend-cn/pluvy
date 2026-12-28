"""Load validated built-in external semantic profiles from packaged JSON resources."""

from __future__ import annotations

import importlib.resources
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources.abc import Traversable

from pydantic import ValidationError

from pluvy.external_semantics.declarations import ExternalProfile

_PROFILES_DIRECTORY = "profiles"
_PROFILE_SUFFIX = ".json"


@dataclass(frozen=True)
class ExternalSemanticCatalog:
    """Immutable catalog of uniquely identified profiles ordered by profile id."""

    profiles: tuple[ExternalProfile, ...]

    def __post_init__(self) -> None:
        ordered = tuple(sorted(self.profiles, key=lambda profile: profile.id))
        identifiers = [profile.id for profile in ordered]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("Duplicate built-in external semantic profile identifiers")
        object.__setattr__(self, "profiles", ordered)

    @classmethod
    def builtin(cls) -> ExternalSemanticCatalog:
        """Return the process-cached validated built-in profile catalog."""
        return _builtin_catalog()


@lru_cache(maxsize=1)
def _builtin_catalog() -> ExternalSemanticCatalog:
    try:
        root = importlib.resources.files("pluvy.external_semantics").joinpath(_PROFILES_DIRECTORY)
        if not root.is_dir():
            raise ValueError("Built-in external semantic profiles directory is missing")
        entries = sorted(root.iterdir(), key=lambda entry: entry.name)
    except OSError as error:
        raise ValueError(
            f"Cannot enumerate built-in external semantic profiles: {error}"
        ) from error
    profile_entries = tuple(entry for entry in entries if entry.name.endswith(_PROFILE_SUFFIX))
    if not profile_entries:
        raise ValueError("Built-in external semantic profile resources are missing")
    profiles = tuple(_profile_from_entry(entry) for entry in profile_entries)
    return ExternalSemanticCatalog(profiles)


def _profile_from_entry(entry: Traversable) -> ExternalProfile:
    try:
        content = entry.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        raise ValueError(
            f"Cannot read external semantic profile resource {entry.name!r}: {error}"
        ) from error
    try:
        profile = ExternalProfile.model_validate_json(content)
    except ValidationError as error:
        raise ValueError(
            f"Invalid external semantic profile resource {entry.name!r}: {error}"
        ) from error
    if entry.name != f"{profile.id}{_PROFILE_SUFFIX}":
        raise ValueError(
            f"External semantic profile resource {entry.name!r} does not match id {profile.id!r}"
        )
    return profile
