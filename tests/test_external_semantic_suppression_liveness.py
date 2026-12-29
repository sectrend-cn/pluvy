"""Verify suppression declaration liveness, warnings and full-audit reporting."""

from pathlib import Path

import pytest

from pluvy.analysis.session import AnalysisSession
from pluvy.cli import main
from pluvy.diagnostics import Finding, Report
from pluvy.external_semantics.declarations import (
    AnnotationSuppression,
    CommentSuppression,
    ConfiguredExternalProfile,
    ExternalDeclaration,
    ExternalProfile,
    ExternalSemanticsOptions,
)
from pluvy.external_semantics.selection import DeclarationKey
from pluvy.plugins.builtins import builtin_registry
from pluvy.policy.models import Policy
from pluvy.policy.validation import external_semantics_warnings
from pluvy.source import Language, Source

_ORIGIN = "external_semantics/custom.json"
_DISK_ORIGIN = ".pluvy/external_semantics/custom.json"
_FOREIGN_MESSAGE = "Fix the contract; do not suppress a checker diagnostic"
_DISABLED_MESSAGE = "Do not disable type checking"


def _configured(
    identifier: str,
    language: str,
    declarations: tuple[ExternalDeclaration, ...],
    origin: str = _ORIGIN,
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


def _policy(
    *profiles: ConfiguredExternalProfile,
    disable: tuple[str, ...] = (),
) -> Policy:
    return Policy(
        external_semantics=ExternalSemanticsOptions(
            disable_builtin_profiles=disable,
            profiles=profiles,
        )
    )


def _key(identifier: str, index: int) -> DeclarationKey:
    return (_ORIGIN, identifier, index)


def _analyze(
    filename: str,
    language: Language,
    code: str,
    policy: Policy,
) -> tuple[tuple[Finding, ...], frozenset[DeclarationKey]]:
    session = AnalysisSession(policy)
    source = Source(filename, code.encode(), language)
    findings = builtin_registry().analyze_sources((source,), policy, session=session)
    return findings, session.external_semantic_usage.matched()


def _write_profile(root: Path, marker: str) -> None:
    directory = root / ".pluvy/external_semantics"
    directory.mkdir(parents=True, exist_ok=True)
    content = (
        '{"schema_version":1,"id":"custom","languages":["python"],'
        '"declarations":[{"kind":"comment_suppression",'
        f'"marker":"{marker}","channel":"comments"}}]}}'
    )
    (directory / "custom.json").write_text(content)


def test_comment_suppression_records_liveness_and_warns_when_unmatched() -> None:
    profile = _configured("custom", "python", (CommentSuppression(marker="mute-it"),))
    policy = _policy(profile)
    hit_findings, hit_matched = _analyze(
        "Use.py", Language.PYTHON, "# mute-it\nvalue = 1\n", policy
    )
    assert [(finding.rule, finding.line, finding.message) for finding in hit_findings] == [
        ("type.suppression", 1, _FOREIGN_MESSAGE)
    ]
    assert hit_matched == frozenset({_key("custom", 0)})
    assert external_semantics_warnings(policy, hit_matched) == ()
    miss_findings, miss_matched = _analyze("Use.py", Language.PYTHON, "value = 1\n", policy)
    assert miss_findings == ()
    warnings = external_semantics_warnings(policy, miss_matched)
    assert [
        (warning.rule, warning.path, warning.line, warning.severity, warning.message)
        for warning in warnings
    ] == [
        (
            "policy.external_semantics",
            _ORIGIN,
            1,
            "warning",
            "external semantic declaration comment_suppression 'mute-it' "
            "in profile 'custom' matches no selected source syntax",
        )
    ]


def test_custom_hyphen_suffix_liveness_tracks_word_boundary_after_suffix() -> None:
    profile = _configured(
        "custom-hyphen",
        "python",
        (CommentSuppression(marker="lint", suffixes=("off-",)),),
        origin=_ORIGIN,
    )
    policy = _policy(profile)
    hit_findings, hit_matched = _analyze(
        "Use.py",
        Language.PYTHON,
        "# lintoff-rule\nvalue = 1\n",
        policy,
    )
    assert [(finding.rule, finding.line, finding.message) for finding in hit_findings] == [
        ("type.suppression", 1, _FOREIGN_MESSAGE)
    ]
    assert hit_matched == frozenset({_key("custom-hyphen", 0)})
    assert external_semantics_warnings(policy, hit_matched) == ()
    miss_findings, miss_matched = _analyze(
        "Use.py",
        Language.PYTHON,
        "# lintoff-\nvalue = 1\n",
        policy,
    )
    assert miss_findings == ()
    assert miss_matched == frozenset()
    warnings = external_semantics_warnings(policy, miss_matched)
    assert [
        (warning.rule, warning.path, warning.line, warning.severity) for warning in warnings
    ] == [("policy.external_semantics", _ORIGIN, 1, "warning")]
    assert warnings[0].message == (
        "external semantic declaration comment_suppression 'lint' "
        "in profile 'custom-hyphen' matches no selected source syntax"
    )


def test_case_insensitive_custom_marker_liveness_rejects_expanding_fold_characters() -> None:
    profile = _configured(
        "custom-lint",
        "python",
        (
            CommentSuppression(
                marker="lint: ci",
                case_sensitive=False,
                whitespace="around_colon",
                channel="comments",
            ),
        ),
        origin=_ORIGIN,
    )
    policy = _policy(profile)
    miss_findings, miss_matched = _analyze(
        "Use.py",
        Language.PYTHON,
        "# /* LINT: CİHAZ */\nvalue = 1\n",
        policy,
    )
    assert miss_findings == ()
    assert _key("custom-lint", 0) not in miss_matched
    warnings = external_semantics_warnings(policy, miss_matched)
    assert [
        (warning.rule, warning.path, warning.line, warning.severity, warning.message)
        for warning in warnings
    ] == [
        (
            "policy.external_semantics",
            _ORIGIN,
            1,
            "warning",
            "external semantic declaration comment_suppression 'lint: ci' "
            "in profile 'custom-lint' matches no selected source syntax",
        )
    ]
    hit_findings, hit_matched = _analyze(
        "Use.py",
        Language.PYTHON,
        "# /* LINT: CI */\nvalue = 1\n",
        policy,
    )
    assert [(finding.rule, finding.line, finding.message) for finding in hit_findings] == [
        ("type.suppression", 1, _FOREIGN_MESSAGE)
    ]
    assert _key("custom-lint", 0) in hit_matched
    assert external_semantics_warnings(policy, hit_matched) == ()


def test_case_insensitive_custom_marker_liveness_matches_ignore_case_equivalents() -> None:
    profile = _configured(
        "custom-lint",
        "python",
        (
            CommentSuppression(
                marker="lint: ci",
                case_sensitive=False,
                whitespace="around_colon",
                channel="comments",
            ),
        ),
        origin=_ORIGIN,
    )
    policy = _policy(profile)
    findings, matched = _analyze(
        "Use.py",
        Language.PYTHON,
        "# /* LİNT: Cİ */\nvalue = 1\n",
        policy,
    )
    assert [(finding.rule, finding.line, finding.message) for finding in findings] == [
        ("type.suppression", 1, _FOREIGN_MESSAGE)
    ]
    assert _key("custom-lint", 0) in matched
    assert external_semantics_warnings(policy, matched) == ()


def test_disabled_types_comment_suppression_records_liveness() -> None:
    profile = _configured(
        "custom",
        "python",
        (CommentSuppression(marker="mute-it", channel="disabled_types"),),
    )
    policy = _policy(profile)
    findings, matched = _analyze("Use.py", Language.PYTHON, "# mute-it\nvalue = 1\n", policy)
    assert [(finding.rule, finding.line, finding.message) for finding in findings] == [
        ("type.suppression", 1, _DISABLED_MESSAGE)
    ]
    assert matched == frozenset({_key("custom", 0)})
    assert external_semantics_warnings(policy, matched) == ()


def test_disabled_types_java_candidate_directive_records_liveness() -> None:
    profile = _configured(
        "custom-java",
        "java",
        (CommentSuppression(marker="mute-it", channel="disabled_types"),),
    )
    policy = _policy(profile)
    code = (
        "class Test {\n"
        "// pluvy: ignore-next-line type.broad -- Kept inline mute-it.\n"
        "void run(Object value) { consume(value); }\n"
        "}\n"
    )
    findings, matched = _analyze("Test.java", Language.JAVA, code, policy)
    assert [(finding.rule, finding.line, finding.message) for finding in findings] == [
        ("type.suppression", 2, _DISABLED_MESSAGE)
    ]
    assert matched == frozenset({_key("custom-java", 0)})
    assert external_semantics_warnings(policy, matched) == ()


def test_single_comment_hitting_two_declarations_records_both_keys() -> None:
    profile = _configured(
        "custom",
        "python",
        (
            CommentSuppression(marker="mute-it", channel="disabled_types"),
            CommentSuppression(marker="mute-it-too", channel="disabled_types"),
        ),
    )
    policy = _policy(profile)
    code = "# mute-it mute-it-too\nvalue = 1\n"
    findings, matched = _analyze("Use.py", Language.PYTHON, code, policy)
    assert [(finding.rule, finding.line, finding.message) for finding in findings] == [
        ("type.suppression", 1, _DISABLED_MESSAGE)
    ]
    assert matched == frozenset({_key("custom", 0), _key("custom", 1)})
    assert external_semantics_warnings(policy, matched) == ()


@pytest.mark.parametrize(
    ("imports", "member", "annotation", "expected"),
    (
        ("import annotations.Mute;\n", "", "@Mute", 1),
        ("", "", "@annotations.Mute", 1),
        ("import annotations.*;\n", "", "@Mute", 1),
        ("", "", "@Mute", 0),
        ("import annotations.Mute;\n", "class Mute {}\n", "@Mute", 0),
    ),
)
def test_resolved_annotation_suppression_liveness_records_only_real_matches(
    imports: str,
    member: str,
    annotation: str,
    expected: int,
) -> None:
    profile = _configured(
        "custom-annotation",
        "java",
        (AnnotationSuppression(annotation="annotations.Mute"),),
    )
    policy = _policy(profile)
    code = f"{imports}class Example {{\n{member}    {annotation}\n    void run() {{}}\n}}\n"
    findings, matched = _analyze("Example.java", Language.JAVA, code, policy)
    suppressions = tuple(finding for finding in findings if finding.rule == "type.suppression")
    assert len(suppressions) == expected
    expected_keys = frozenset({_key("custom-annotation", 0)}) if expected else frozenset()
    assert matched == expected_keys


def test_simple_name_annotation_suppression_records_liveness() -> None:
    profile = _configured(
        "custom-simple",
        "java",
        (AnnotationSuppression(annotation="Mute", evidence="simple_name"),),
    )
    policy = _policy(profile)
    code = "class Example {\n    @Mute\n    void run() {}\n}\n"
    findings, matched = _analyze("Example.java", Language.JAVA, code, policy)
    assert [finding.rule for finding in findings] == ["type.suppression"]
    assert matched == frozenset({_key("custom-simple", 0)})
    assert external_semantics_warnings(policy, matched) == ()


def test_builtin_suppress_fb_warnings_records_no_liveness_key() -> None:
    policy = Policy()
    code = 'class Example {\n    @SuppressFBWarnings("X")\n    int value;\n}\n'
    findings, matched = _analyze("Example.java", Language.JAVA, code, policy)
    assert [finding.rule for finding in findings if finding.rule == "type.suppression"] == [
        "type.suppression"
    ]
    assert matched == frozenset()
    assert external_semantics_warnings(policy, matched) == ()


def test_full_audit_stays_silent_when_custom_comment_suppression_matches(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_profile(repository, "mute-it")
    (repository / "app.py").write_text("# mute-it\nvalue = 1\n")
    exit_code = main(["--root", str(repository), "--all", "--format", "json"])
    assert exit_code == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert not any(finding.rule == "policy.external_semantics" for finding in report.findings)
    assert any(finding.rule == "type.suppression" for finding in report.findings)


def test_full_audit_warns_when_custom_comment_suppression_matches_nothing(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_profile(repository, "mute-it")
    (repository / "app.py").write_text("value = 1\n")
    assert main(["--root", str(repository), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    warnings = [
        finding for finding in report.findings if finding.rule == "policy.external_semantics"
    ]
    assert [
        (warning.path, warning.line, warning.column, warning.severity) for warning in warnings
    ] == [(_DISK_ORIGIN, 1, 1, "warning")]
    assert warnings[0].message == (
        "external semantic declaration comment_suppression 'mute-it' "
        "in profile 'custom' matches no selected source syntax"
    )


def test_full_audit_core_type_ignore_records_no_key_with_foreign_profile_disabled(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (repository / ".pluvy/pluvy.json").write_text(
        '{"external_semantics":{"disable_builtin_profiles":["foreign-suppressions"]}}\n'
    )
    _write_profile(repository, "mute-it")
    (repository / "app.py").write_text("# type: ignore\nvalue = 1\n")
    exit_code = main(["--root", str(repository), "--all", "--format", "json"])
    assert exit_code == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    suppressions = [finding for finding in report.findings if finding.rule == "type.suppression"]
    assert [(finding.path, finding.line, finding.message) for finding in suppressions] == [
        ("app.py", 1, _FOREIGN_MESSAGE)
    ]
    warnings = [
        finding for finding in report.findings if finding.rule == "policy.external_semantics"
    ]
    assert len(warnings) == 1
    assert warnings[0].message == (
        "external semantic declaration comment_suppression 'mute-it' "
        "in profile 'custom' matches no selected source syntax"
    )


def test_boundary_exempt_comment_records_liveness_before_finding_filter() -> None:
    profile = _configured(
        "custom-boundary",
        "python",
        (CommentSuppression(marker="mute-it", channel="disabled_types"),),
    )
    policy = Policy(
        third_party_modules=("vendor",),
        external_semantics=ExternalSemanticsOptions(profiles=(profile,)),
    )
    code = (
        "from vendor import send\n"
        "\n"
        "def forward(raw: dict[str,  # mute-it\n"
        "                    str]) -> None:\n"
        "    send(raw)\n"
    )
    findings, matched = _analyze("Use.py", Language.PYTHON, code, policy)
    assert not any(finding.rule == "type.suppression" for finding in findings)
    assert matched == frozenset({_key("custom-boundary", 0)})
    assert external_semantics_warnings(policy, matched) == ()
