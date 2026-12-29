"""Verify disk and staged project policy loading of external semantic profiles."""

import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from pydantic import ValidationError

from pluvy.cli import main
from pluvy.diagnostics import GateError, Report
from pluvy.engine import check
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    ExternalProfile,
    ExternalSemanticsOptions,
    SiblingMethodReference,
)
from pluvy.external_semantics.selection import ExternalSemantics
from pluvy.policy.models import Policy
from pluvy.policy.validation import external_semantics_warnings
from pluvy.project_policy import ProjectPolicy
from pluvy.snapshots import Selection
from pluvy.source import Language, Source


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(("git", "-C", str(root), *arguments), check=True, capture_output=True, text=True)


def _profile_json(identifier: str, annotation: str = "example.Annotation") -> str:
    return (
        '{"schema_version":1,'
        f'"id":"{identifier}",'
        '"languages":["java"],'
        '"declarations":[{"kind":"sibling_method_reference",'
        f'"annotation":"{annotation}",'
        '"argument":"value"}]}'
    )


def _write_profile(
    root: Path,
    relative: str,
    identifier: str,
    annotation: str = "example.Annotation",
) -> None:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_profile_json(identifier, annotation))


def _commit(root: Path, relative: str) -> None:
    _git(root, "add", relative)
    _git(root, "commit", "-qm", "external semantic profile fixture")


def _load_disk(root: Path, config: str = ".pluvy/pluvy.json") -> Policy:
    return ProjectPolicy(Selection(root, "all"), config).load()


def _load_staged(root: Path, config: str = ".pluvy/pluvy.json") -> Policy:
    return ProjectPolicy(Selection(root, "staged"), config).load()


def _load_disk_mode(root: Path, mode: str) -> Policy:
    selection = Selection(root, "all") if mode == "all" else Selection(root, "base", "HEAD")
    return ProjectPolicy(selection, ".pluvy/pluvy.json").load()


def _failure_message(loader: Callable[[], Policy]) -> str:
    try:
        policy = loader()
    except (GateError, ValueError) as error:
        return str(error)
    raise AssertionError(f"expected project policy failure, loaded {policy!r}")


def _write_profiles_with_invalid(root: Path, invalid_json: str) -> str:
    _write_profile(root, ".pluvy/external_semantics/alpha.json", "alpha")
    origin = ".pluvy/external_semantics/broken.json"
    (root / origin).write_text(invalid_json)
    return origin


_VALID_DECLARATION = (
    '{"kind":"sibling_method_reference","annotation":"example.Annotation","argument":"value"}'
)

_INVALID_PROFILE_CASES = [
    pytest.param("{", "JSON", id="corrupt-json"),
    pytest.param(
        '{"schema_version":1,"id":"broken","languages":["java"]}',
        "declarations",
        id="missing-declarations",
    ),
    pytest.param(
        '{"schema_version":1,"id":"broken","languages":["java"],'
        '"declarations":[{"kind":"unknown"}]}',
        "kind",
        id="invalid-kind",
    ),
    pytest.param(
        '{"schema_version":1,"id":"broken","languages":["java","java"],'
        f'"declarations":[{_VALID_DECLARATION}]}}',
        "languages",
        id="duplicate-languages",
    ),
    pytest.param(
        '{"schema_version":2,"id":"broken","languages":["java"],'
        f'"declarations":[{_VALID_DECLARATION}]}}',
        "schema_version",
        id="schema-version",
    ),
]


@pytest.mark.parametrize(
    ("config", "external_dir"),
    [
        (".pluvy/pluvy.json", ".pluvy/external_semantics"),
        ("custom/policy.json", "custom/external_semantics"),
        ("policy.json", "external_semantics"),
    ],
)
def test_disk_profiles_resolve_relative_to_config_file(
    repository: Path,
    config: str,
    external_dir: str,
) -> None:
    if config != ".pluvy/pluvy.json":
        target = repository / config
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('{"include":["app.py"]}')
    origin = f"{external_dir}/custom.json"
    _write_profile(repository, origin, "custom")
    policy = _load_disk(repository, config)
    profiles = policy.external_semantics.profiles
    assert [item.origin for item in profiles] == [origin]
    assert profiles[0].profile.id == "custom"
    references = (
        ExternalSemantics.from_policy(policy).for_language(Language.JAVA).sibling_method_references
    )
    assert (origin, "custom", 0) in {reference.key for reference in references}


def test_base_mode_uses_disk_profiles_including_untracked(repository: Path) -> None:
    origin = ".pluvy/external_semantics/custom.json"
    _write_profile(repository, origin, "custom")
    policy = ProjectPolicy(
        Selection(repository, "base", "HEAD"),
        ".pluvy/pluvy.json",
    ).load()
    assert [item.origin for item in policy.external_semantics.profiles] == [origin]


def test_missing_external_directory_means_no_project_profiles(repository: Path) -> None:
    policy = _load_disk(repository)
    assert policy.external_semantics.profiles == ()


@pytest.mark.parametrize("outside", ["absolute", "parent"])
def test_project_policy_rejects_config_outside_root(repository: Path, outside: str) -> None:
    config = str(repository / ".pluvy/pluvy.json") if outside == "absolute" else "../policy.json"
    assert "path inside --root" in _failure_message(lambda: _load_disk(repository, config))


def test_disk_rejects_symlink_external_directory(repository: Path) -> None:
    target = repository / "target_profiles"
    target.mkdir()
    (repository / ".pluvy/external_semantics").symlink_to(target, target_is_directory=True)
    assert "symlink" in _failure_message(lambda: _load_disk(repository))


def test_disk_rejects_non_directory_external_path(repository: Path) -> None:
    (repository / ".pluvy/external_semantics").write_text("not a directory")
    assert "not a directory" in _failure_message(lambda: _load_disk(repository))


@pytest.mark.parametrize("entry", ["subdirectory", "symlink"])
def test_disk_rejects_non_regular_profile_entries(repository: Path, entry: str) -> None:
    directory = repository / ".pluvy/external_semantics"
    directory.mkdir(parents=True)
    if entry == "subdirectory":
        (directory / "nested").mkdir()
    else:
        (directory / "custom.json").symlink_to(repository / "app.py")
    assert "not a regular file" in _failure_message(lambda: _load_disk(repository))


def test_disk_rejects_fifo_profile_entry(repository: Path) -> None:
    directory = repository / ".pluvy/external_semantics"
    directory.mkdir(parents=True)
    os.mkfifo(directory / "custom.json")
    assert "not a regular file" in _failure_message(lambda: _load_disk(repository))


def test_disk_rejects_non_json_profile_entry(repository: Path) -> None:
    directory = repository / ".pluvy/external_semantics"
    directory.mkdir(parents=True)
    (directory / "notes.txt").write_text("notes")
    assert "not a JSON file" in _failure_message(lambda: _load_disk(repository))


def test_disk_rejects_filename_and_id_mismatch(repository: Path) -> None:
    directory = repository / ".pluvy/external_semantics"
    directory.mkdir(parents=True)
    (directory / "actual.json").write_text(_profile_json("other"))
    assert "does not match its id" in _failure_message(lambda: _load_disk(repository))


def test_disk_rejects_corrupt_profile_json(repository: Path) -> None:
    directory = repository / ".pluvy/external_semantics"
    directory.mkdir(parents=True)
    (directory / "custom.json").write_text("{")
    message = _failure_message(lambda: _load_disk(repository))
    assert ".pluvy/external_semantics/custom.json" in message
    assert "JSON" in message


@pytest.mark.parametrize("mode", ["all", "base"])
@pytest.mark.parametrize(("invalid_json", "detail"), _INVALID_PROFILE_CASES)
def test_disk_profile_errors_include_origin_and_detail(
    repository: Path,
    mode: str,
    invalid_json: str,
    detail: str,
) -> None:
    origin = _write_profiles_with_invalid(repository, invalid_json)
    failure = pytest.raises(GateError, _load_disk_mode, repository, mode)
    message = str(failure.value)
    assert origin in message
    assert detail in message
    assert isinstance(failure.value.__cause__, ValidationError)


@pytest.mark.parametrize(("invalid_json", "detail"), _INVALID_PROFILE_CASES)
def test_staged_profile_errors_include_origin_and_detail(
    repository: Path,
    invalid_json: str,
    detail: str,
) -> None:
    origin = _write_profiles_with_invalid(repository, invalid_json)
    _commit(repository, ".pluvy/external_semantics/alpha.json")
    _commit(repository, origin)
    failure = pytest.raises(GateError, _load_staged, repository)
    message = str(failure.value)
    assert origin in message
    assert detail in message
    assert isinstance(failure.value.__cause__, ValidationError)


@pytest.mark.parametrize("mode", ["all", "staged"])
@pytest.mark.parametrize(
    ("invalid_json", "detail"),
    [
        pytest.param("{", "JSON", id="corrupt-json"),
        pytest.param(
            '{"schema_version":1,"id":"broken","languages":["java"],'
            '"declarations":[{"kind":"unknown"}]}',
            "kind",
            id="invalid-kind",
        ),
    ],
)
def test_cli_profile_errors_include_origin_and_detail(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    mode: str,
    invalid_json: str,
    detail: str,
) -> None:
    origin = _write_profiles_with_invalid(repository, invalid_json)
    _commit(repository, ".pluvy/external_semantics/alpha.json")
    _commit(repository, origin)
    flag = "--all" if mode == "all" else "--staged"
    assert main(["--root", str(repository), flag]) == 2
    stderr = capsys.readouterr().err
    assert origin in stderr
    assert detail in stderr


def test_disk_rejects_non_utf8_profile_filename(repository: Path) -> None:
    directory = repository / ".pluvy/external_semantics"
    directory.mkdir(parents=True)
    raw = os.path.join(os.fsencode(directory), b"\xff.json")
    descriptor = os.open(raw, os.O_CREAT | os.O_WRONLY, 0o600)
    os.close(descriptor)
    assert "not valid UTF-8" in _failure_message(lambda: _load_disk(repository))


def test_staged_reads_committed_profiles_from_index_and_ignores_worktree(
    repository: Path,
) -> None:
    relative = ".pluvy/external_semantics/custom.json"
    _write_profile(repository, relative, "custom", "example.Indexed")
    profile = repository / relative
    _commit(repository, relative)
    profile.write_text(_profile_json("custom", "example.Worktree"))
    (profile.parent / "unstaged.json").write_text("not json")
    loaded = _load_staged(repository).external_semantics.profiles
    assert len(loaded) == 1
    assert loaded[0].origin == relative
    declaration = loaded[0].profile.declarations[0]
    assert isinstance(declaration, SiblingMethodReference)
    assert declaration.annotation == "example.Indexed"


@pytest.mark.parametrize("action", ["add", "modify", "delete"])
def test_staged_rejects_external_profile_index_changes(
    repository: Path,
    action: str,
) -> None:
    relative = ".pluvy/external_semantics/custom.json"
    if action in {"modify", "delete"}:
        _write_profile(repository, relative, "custom")
        _commit(repository, relative)
    if action == "add":
        _write_profile(repository, relative, "custom")
        _git(repository, "add", relative)
    elif action == "modify":
        (repository / relative).write_text(_profile_json("custom", "example.Changed"))
        _git(repository, "add", relative)
    else:
        _git(repository, "rm", "-q", relative)
    assert "External semantic profiles changed in index" in _failure_message(
        lambda: _load_staged(repository)
    )
    assert main(["--root", str(repository), "--staged"]) == 2


def test_staged_rejects_changed_config_with_normalized_equivalent_path(
    repository: Path,
) -> None:
    (repository / ".pluvy/pluvy.json").write_text('{"include": []}')
    _git(repository, "add", ".pluvy/pluvy.json")
    assert "Policy changed in index" in _failure_message(
        lambda: _load_staged(repository, "./.pluvy/pluvy.json")
    )


@pytest.mark.parametrize(
    ("relative", "message"),
    [
        (".pluvy/external_semantics/notes.txt", "not a JSON file"),
        (".pluvy/external_semantics/nested/custom.json", "must not nest directories"),
    ],
)
def test_staged_rejects_nested_or_non_json_committed_entries(
    repository: Path,
    relative: str,
    message: str,
) -> None:
    target = repository / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_profile_json("custom") if relative.endswith(".json") else "notes")
    _commit(repository, relative)
    assert message in _failure_message(lambda: _load_staged(repository))


def test_staged_rejects_committed_file_at_external_directory_path(repository: Path) -> None:
    relative = ".pluvy/external_semantics"
    (repository / relative).write_text("not a directory")
    _commit(repository, relative)
    assert "not a directory" in _failure_message(lambda: _load_staged(repository))


def test_staged_rejects_committed_profile_symlink(repository: Path) -> None:
    relative = ".pluvy/external_semantics/link.json"
    target = repository / ".pluvy/target.json"
    target.write_text(_profile_json("link"))
    link = repository / relative
    link.parent.mkdir(parents=True)
    link.symlink_to("../target.json")
    _commit(repository, relative)
    assert "regular staged file" in _failure_message(lambda: _load_staged(repository))


@pytest.mark.parametrize(
    "policy_body",
    [
        '{"external_semantics":{"profiles":[]}}',
        '{"external_semantics":{"disable_builtin_profiles":["unknown"]}}',
    ],
)
def test_cli_rejects_invalid_external_semantics_policy(
    repository: Path,
    policy_body: str,
) -> None:
    (repository / ".pluvy/pluvy.json").write_text(policy_body)
    assert main(["--root", str(repository), "--all"]) == 2


def test_cli_rejects_corrupt_external_profile(repository: Path) -> None:
    directory = repository / ".pluvy/external_semantics"
    directory.mkdir(parents=True)
    (directory / "custom.json").write_text("{")
    assert main(["--root", str(repository), "--all"]) == 2


_CUSTOM_JAVA = """import example.Factory;
class E {
    @Factory("cases")
    void test(int n) {
        assert n > 0;
    }

    private static int[] cases() {
        return new int[]{0};
    }
}
"""

_JUNIT_JAVA = """import org.junit.jupiter.params.provider.MethodSource;
class E {
    @MethodSource("cases")
    void test() {
    }

    private static int[] cases() {
        return new int[]{0};
    }
}
"""


def test_disk_custom_profile_recognizes_annotation_without_java_changes(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    origin = ".pluvy/external_semantics/custom.json"
    _write_profile(repository, origin, "custom", "example.Factory")
    (repository / "E.java").write_text(_CUSTOM_JAVA)
    policy = _load_disk(repository)
    source = Source("E.java", _CUSTOM_JAVA.encode(), Language.JAVA)
    assert check(source, policy) == ()

    assert main(["--root", str(repository), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.findings == ()


def test_disabling_builtin_junit5_restores_unused_factory_report(
    repository: Path,
) -> None:
    _write_profile(repository, ".pluvy/external_semantics/custom.json", "custom", "example.X")
    (repository / ".pluvy/pluvy.json").write_text(
        '{"external_semantics":{"disable_builtin_profiles":["junit5"]}}'
    )
    source = Source("E.java", _JUNIT_JAVA.encode(), Language.JAVA)
    assert check(source, Policy()) == ()
    findings = check(source, _load_disk(repository))
    assert [(finding.rule, finding.line, finding.severity) for finding in findings] == [
        ("unused.function", 7, "error")
    ]
    assert "'cases'" in findings[0].message


def test_external_semantics_warnings_only_report_unmatched_project_declarations() -> None:
    profile = ExternalProfile(
        schema_version=1,
        id="custom",
        languages=("java",),
        declarations=(
            SiblingMethodReference(annotation="example.First", argument="value"),
            SiblingMethodReference(annotation="example.Second", argument="value"),
        ),
    )
    configured = ConfiguredExternalProfile(
        profile=profile,
        origin=".pluvy/external_semantics/custom.json",
    )
    memory = ConfiguredExternalProfile(
        profile=ExternalProfile(
            schema_version=1,
            id="memory",
            languages=("java",),
            declarations=(SiblingMethodReference(annotation="example.Memory", argument="value"),),
        ),
        origin=None,
    )
    policy = Policy(
        external_semantics=ExternalSemanticsOptions(
            profiles=(configured, memory),
        )
    )
    matched = frozenset({(".pluvy/external_semantics/custom.json", "custom", 0)})
    warnings = external_semantics_warnings(policy, matched)
    assert [(warning.path, warning.line, warning.column) for warning in warnings] == [
        (".pluvy/external_semantics/custom.json", 1, 1)
    ]
    assert warnings[0].rule == "policy.external_semantics"
    assert (warnings[0].severity, warnings[0].scope) == ("warning", "file")
    assert "'example.Second'" in warnings[0].message
    assert external_semantics_warnings(policy, frozenset()) != ()
    assert external_semantics_warnings(Policy(), frozenset()) == ()


def test_custom_profile_unmatched_declaration_warns_at_profile_start(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    origin = ".pluvy/external_semantics/custom.json"
    _write_profile(repository, origin, "custom", "example.Factory")
    assert main(["--root", str(repository), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    warnings = [
        finding for finding in report.findings if finding.rule == "policy.external_semantics"
    ]
    assert len(warnings) == 1
    warning = warnings[0]
    assert (warning.path, warning.line, warning.column) == (origin, 1, 1)
    assert (warning.severity, warning.scope) == ("warning", "file")
    assert "'example.Factory'" in warning.message


@pytest.mark.parametrize(
    ("source_text", "expected_exit"),
    [
        pytest.param("import example.Factory;\nclass E {}\n", 0, id="import-only"),
        pytest.param(
            "import example.Factory;\nclass E {\n"
            '    @Factory("ca" + "ses")\n'
            "    void test() {}\n"
            "    private static int[] cases() { return new int[]{0}; }\n"
            "}\n",
            1,
            id="concatenated",
        ),
        pytest.param(
            "import example.Factory;\nclass E {\n"
            '    @Factory("cases\\u0032")\n'
            "    void test() {}\n"
            "    private static int[] cases() { return new int[]{0}; }\n"
            "}\n",
            1,
            id="escaped",
        ),
    ],
)
def test_import_only_and_dynamic_annotation_arguments_do_not_match_custom_declaration(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    source_text: str,
    expected_exit: int,
) -> None:
    _write_profile(
        repository,
        ".pluvy/external_semantics/custom.json",
        "custom",
        "example.Factory",
    )
    (repository / "E.java").write_text(source_text)
    assert main(["--root", str(repository), "--all", "--format", "json"]) == expected_exit
    report = Report.model_validate_json(capsys.readouterr().out)
    assert [finding.rule for finding in report.findings if finding.severity == "warning"] == [
        "policy.external_semantics"
    ]


@pytest.mark.parametrize("mode", ["staged", "base"])
def test_external_semantics_liveness_warning_is_silent_in_change_modes(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    mode: str,
) -> None:
    origin = ".pluvy/external_semantics/custom.json"
    _write_profile(repository, origin, "custom", "example.Factory")
    _commit(repository, origin)
    app = repository / "app.py"
    app.write_text("def run() -> int:\n    return 2\n")
    arguments = ["--root", str(repository), "--format", "json"]
    if mode == "staged":
        _git(repository, "add", "app.py")
        arguments.append("--staged")
    else:
        arguments.extend(["--base", "HEAD"])
    assert main(arguments) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert not any(finding.rule == "policy.external_semantics" for finding in report.findings)
