"""Load a project policy document with directory-owned external semantic profiles."""

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from pluvy.diagnostics import GateError
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    ExternalProfile,
)
from pluvy.policy.models import Policy, PolicyDocument
from pluvy.snapshots import Selection, git, read_disk, read_index

_PROFILE_SUFFIX = ".json"


@dataclass(frozen=True)
class ProjectPolicy:
    """Load one policy document with external profiles from disk or index snapshots."""

    selection: Selection
    config_path: str

    def load(self) -> Policy:
        """Validate the policy document and compile its directory-owned profiles."""
        config, external_dir = self._locations()
        staged = self.selection.mode == "staged"
        raw = (
            read_index(self.selection.root, config)
            if staged
            else read_disk(self.selection.root, config)
        )
        document = PolicyDocument.model_validate_json(raw)
        profiles = (
            self._staged_profiles(config, external_dir)
            if staged
            else self._disk_profiles(external_dir)
        )
        return document.with_profiles(profiles)

    def _locations(self) -> tuple[str, str]:
        path = Path(self.config_path)
        if path.is_absolute() or ".." in path.parts:
            raise GateError("Policy must be a path inside --root")
        config = path.as_posix()
        external = (Path(config).parent / "external_semantics").as_posix()
        return config, external

    def _disk_profiles(self, external_dir: str) -> tuple[ConfiguredExternalProfile, ...]:
        root = self.selection.root
        directory = _disk_directory(root, external_dir)
        if directory is None:
            return ()
        profiles: list[ConfiguredExternalProfile] = []
        for name in _directory_names(external_dir, directory):
            origin = (Path(external_dir) / name).as_posix()
            profile = _parse_profile(read_disk(root, origin), origin)
            if name != f"{profile.id}{_PROFILE_SUFFIX}":
                raise GateError(
                    f"External semantic profile filename does not match its id: {origin}"
                )
            profiles.append(ConfiguredExternalProfile(profile=profile, origin=origin))
        return tuple(profiles)

    def _staged_profiles(
        self, config: str, external_dir: str
    ) -> tuple[ConfiguredExternalProfile, ...]:
        root = self.selection.root
        changed = _nul_paths(git(root, ("diff", "--cached", "--name-only", "--no-renames", "-z")))
        _reject_staged_changes(changed, config, external_dir)
        paths = _staged_profile_paths(
            _nul_paths(git(root, ("ls-files", "--cached", "-z"))),
            external_dir,
        )
        profiles: list[ConfiguredExternalProfile] = []
        for path in paths:
            profile = _parse_profile(read_index(root, path), path)
            if Path(path).name != f"{profile.id}{_PROFILE_SUFFIX}":
                raise GateError(f"External semantic profile filename does not match its id: {path}")
            profiles.append(ConfiguredExternalProfile(profile=profile, origin=path))
        return tuple(profiles)


def _parse_profile(raw: bytes, origin: str) -> ExternalProfile:
    try:
        return ExternalProfile.model_validate_json(raw)
    except ValidationError as error:
        raise GateError(f"Invalid external semantic profile {origin}: {error}") from error


def _lstat(path: Path, display: str) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise GateError(
            f"Cannot inspect external semantic profile path {display}: {error}"
        ) from error


def _disk_directory(root: Path, external_dir: str) -> Path | None:
    current = root
    parts = Path(external_dir).parts
    for index, part in enumerate(parts):
        current = current / part
        info = _lstat(current, external_dir)
        if info is None:
            return None
        if stat.S_ISLNK(info.st_mode):
            raise GateError(f"Refusing external semantic profile symlink: {external_dir}")
        if not stat.S_ISDIR(info.st_mode):
            if index < len(parts) - 1:
                raise GateError(
                    f"External semantic profile ancestor is not a directory: {external_dir}"
                )
            raise GateError(f"External semantic profile path is not a directory: {external_dir}")
    if not current.resolve().is_relative_to(root.resolve()):
        raise GateError(f"Path escapes root: {external_dir}")
    return current


def _require_utf8(name: str) -> None:
    try:
        name.encode("utf-8")
    except UnicodeEncodeError as error:
        raise GateError(
            f"External semantic profile filename is not valid UTF-8: {name!r}"
        ) from error


def _directory_names(external_dir: str, directory: Path) -> tuple[str, ...]:
    try:
        names = sorted(os.listdir(directory))
    except OSError as error:
        raise GateError(f"Cannot enumerate external semantic profiles: {external_dir}") from error
    for name in names:
        _require_utf8(name)
        info = _lstat(directory / name, external_dir)
        if info is None or not stat.S_ISREG(info.st_mode):
            raise GateError(
                f"External semantic profile entry is not a regular file: {external_dir}/{name!r}"
            )
        if not name.endswith(_PROFILE_SUFFIX):
            raise GateError(
                f"External semantic profile entry is not a JSON file: {external_dir}/{name!r}"
            )
    return tuple(names)


def _nul_paths(output: bytes) -> tuple[str, ...]:
    if output and not output.endswith(b"\0"):
        raise GateError("Git returned a malformed filename list")
    try:
        return tuple(path.decode("utf-8") for path in output.split(b"\0") if path)
    except UnicodeDecodeError as error:
        raise GateError(f"Git returned a path that is not valid UTF-8: {error}") from error


def _reject_staged_changes(changed: tuple[str, ...], config: str, external_dir: str) -> None:
    if config in changed:
        raise GateError("Policy changed in index; review it and run --all before adoption")
    prefix = f"{external_dir}/"
    if any(path == external_dir or path.startswith(prefix) for path in changed):
        raise GateError(
            "External semantic profiles changed in index; review them and run --all before adoption"
        )


def _staged_profile_paths(paths: tuple[str, ...], external_dir: str) -> tuple[str, ...]:
    if external_dir in paths:
        raise GateError(f"External semantic profile path is not a directory: {external_dir}")
    prefix = f"{external_dir}/"
    selected = sorted(path for path in paths if path.startswith(prefix))
    for path in selected:
        relative = path[len(prefix) :]
        if "/" in relative:
            raise GateError(f"External semantic profiles must not nest directories: {path}")
        if not relative.endswith(_PROFILE_SUFFIX):
            raise GateError(f"External semantic profile entry is not a JSON file: {path}")
    return tuple(selected)
