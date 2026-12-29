"""Verify external suppression declarations across runtime comment and annotation channels."""

from dataclasses import dataclass

import pytest

from pluvy.diagnostics import Finding
from pluvy.external_semantics.declarations import (
    AnnotationSuppression,
    CommentSuppression,
    ConfiguredExternalProfile,
    ExternalDeclaration,
    ExternalProfile,
    ExternalSemanticsOptions,
)
from pluvy.languages.python.syntax import PythonSuppressions
from pluvy.plugins.builtins import builtin_registry, tree_parser
from pluvy.policy.models import Policy
from pluvy.source import Language, Source
from pluvy.suppressions import SuppressionRule

_ORIGIN = "external_semantics/custom.json"
_FOREIGN_MESSAGE = "Fix the contract; do not suppress a checker diagnostic"
_DISABLED_MESSAGE = "Do not disable type checking"
_CONFLICT_PATTERN = r"conflicts with enabled built-in"


@dataclass(frozen=True)
class _LanguageFixture:
    language: Language
    path: str
    marker: str
    prefix: str
    statement: str
    suffix: str = ""

    def comment_source(self, text: str) -> str:
        return f"{self.prefix}{self.marker} {text}\n{self.statement}{self.suffix}"

    @property
    def comment_line(self) -> int:
        return self.prefix.count("\n") + 1


_PYTHON = _LanguageFixture(Language.PYTHON, "test.py", "#", "", "value = 1\n")
_GO = _LanguageFixture(Language.GO, "test.go", "//", "package sample\n", "var value = 1\n")
_JAVA = _LanguageFixture(
    Language.JAVA,
    "Test.java",
    "//",
    "class Test {\n",
    "int value = 1;\n",
    "}\n",
)
_JAVASCRIPT = _LanguageFixture(
    Language.JAVASCRIPT,
    "test.js",
    "//",
    "",
    "const value = 1;\n",
)
_TYPESCRIPT = _LanguageFixture(
    Language.TYPESCRIPT,
    "test.ts",
    "//",
    "",
    "const value = 1;\n",
)
_TSX = _LanguageFixture(Language.TSX, "test.tsx", "//", "", "const value = 1;\n")
_RUST = _LanguageFixture(
    Language.RUST,
    "test.rs",
    "//",
    "",
    "const VALUE: i32 = 1;\n",
)
_LANGUAGES = (_PYTHON, _GO, _JAVA, _JAVASCRIPT, _TYPESCRIPT, _TSX, _RUST)
_LANGUAGE_IDS = tuple(fixture.language.value for fixture in _LANGUAGES)
_FIXTURE_IDS = [fixture.language.value for fixture in _LANGUAGES]

_FOREIGN_MARKERS = (
    "noqa",
    "noqa: F401",
    "pyright:ignore",
    "pyright : ignore",
    "mypy: ignore",
    "eslint-disable",
    "eslint-disable-line",
    "eslint-disable-next-line @typescript-eslint/no-explicit-any",
    "nolint",
    "nolint:all",
    "lint:ignore",
)
_CORE_MARKERS = ("type: ignore", "@ts-ignore", "@ts-nocheck", "@ts-expect-error")


def _configured(
    identifier: str,
    languages: tuple[str, ...],
    declarations: tuple[ExternalDeclaration, ...],
) -> ConfiguredExternalProfile:
    return ConfiguredExternalProfile(
        profile=ExternalProfile(
            schema_version=1,
            id=identifier,
            languages=languages,
            declarations=declarations,
        ),
        origin=_ORIGIN,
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


def _type_suppressions(
    fixture: _LanguageFixture,
    code: str,
    policy: Policy | None = None,
) -> tuple[Finding, ...]:
    selected = Policy() if policy is None else policy
    source = Source(fixture.path, code.encode(), fixture.language)
    findings = builtin_registry().analyze(source, selected)
    return tuple(finding for finding in findings if finding.rule == "type.suppression")


def _java_directive(marker: str) -> str:
    return (
        "class Test {\n"
        f"// pluvy: ignore-next-line type.broad -- Kept inline {marker}.\n"
        "void run(Object value) { consume(value); }\n"
        "}\n"
    )


def _java_annotation_source(
    imports: str,
    member_declaration: str,
    annotation: str,
) -> str:
    return (
        f"{imports}class Example {{\n{member_declaration}    {annotation}\n"
        "    void run() {}\n}\n"
    )


@pytest.mark.parametrize("fixture", _LANGUAGES, ids=_FIXTURE_IDS)
@pytest.mark.parametrize("marker", _FOREIGN_MARKERS)
def test_builtin_foreign_suppressions_match_comments_in_every_language(
    fixture: _LanguageFixture,
    marker: str,
) -> None:
    findings = _type_suppressions(fixture, fixture.comment_source(marker))
    assert [(finding.line, finding.message) for finding in findings] == [
        (fixture.comment_line, _FOREIGN_MESSAGE)
    ]


@pytest.mark.parametrize("fixture", _LANGUAGES, ids=_FIXTURE_IDS)
@pytest.mark.parametrize("text", ("xnoqa", "noqaX"))
def test_builtin_foreign_suppression_markers_require_word_boundaries(
    fixture: _LanguageFixture,
    text: str,
) -> None:
    assert _type_suppressions(fixture, fixture.comment_source(text)) == ()


@pytest.mark.parametrize("fixture", _LANGUAGES, ids=_FIXTURE_IDS)
@pytest.mark.parametrize("marker", _CORE_MARKERS)
def test_core_comment_markers_survive_disabled_foreign_profile(
    fixture: _LanguageFixture,
    marker: str,
) -> None:
    policy = _policy(disable=("foreign-suppressions",))
    findings = _type_suppressions(fixture, fixture.comment_source(marker), policy)
    assert [(finding.line, finding.message) for finding in findings] == [
        (fixture.comment_line, _FOREIGN_MESSAGE)
    ]


@pytest.mark.parametrize("fixture", _LANGUAGES, ids=_FIXTURE_IDS)
@pytest.mark.parametrize("marker", ("noqa", "nolint", "eslint-disable"))
def test_disabled_foreign_profile_stops_declared_comment_markers(
    fixture: _LanguageFixture,
    marker: str,
) -> None:
    policy = _policy(disable=("foreign-suppressions",))
    assert _type_suppressions(fixture, fixture.comment_source(marker), policy) == ()


_MUTE_DISABLED_TYPES = _configured(
    "custom-disabled-types",
    _LANGUAGE_IDS,
    (CommentSuppression(marker="mute-it", channel="disabled_types"),),
)


@pytest.mark.parametrize("fixture", _LANGUAGES, ids=_FIXTURE_IDS)
def test_disabled_types_comment_suppression_matches_in_every_language(
    fixture: _LanguageFixture,
) -> None:
    policy = _policy(_MUTE_DISABLED_TYPES)
    findings = _type_suppressions(fixture, fixture.comment_source("mute-it"), policy)
    assert [(finding.line, finding.message) for finding in findings] == [
        (fixture.comment_line, _DISABLED_MESSAGE)
    ]
    assert _type_suppressions(fixture, fixture.comment_source("unrelated"), policy) == ()


def test_single_comment_node_hitting_two_declarations_reports_once() -> None:
    profile = _configured(
        "custom-two",
        ("python",),
        (
            CommentSuppression(marker="mute-it", channel="disabled_types"),
            CommentSuppression(marker="mute-it-too", channel="disabled_types"),
        ),
    )
    code = _PYTHON.comment_source("mute-it mute-it-too")
    findings = _type_suppressions(_PYTHON, code, _policy(profile))
    assert [(finding.line, finding.message) for finding in findings] == [(1, _DISABLED_MESSAGE)]


def test_declared_disabled_types_marker_stays_on_declared_language() -> None:
    profile = _configured(
        "custom-java-only",
        ("java",),
        (CommentSuppression(marker="mute-it", channel="disabled_types"),),
    )
    policy = _policy(profile)
    assert _type_suppressions(_PYTHON, _PYTHON.comment_source("mute-it"), policy) == ()
    java_findings = _type_suppressions(_JAVA, _JAVA.comment_source("mute-it"), policy)
    assert [(finding.line, finding.message) for finding in java_findings] == [
        (_JAVA.comment_line, _DISABLED_MESSAGE)
    ]


@pytest.mark.parametrize("marker", ("NOSONAR", "nosonar", "CHECKSTYLE:OFF", "noinspection"))
def test_candidate_directive_with_builtin_disabled_type_marker_reports_once(marker: str) -> None:
    findings = _type_suppressions(_JAVA, _java_directive(marker))
    assert [(finding.rule, finding.line, finding.message) for finding in findings] == [
        ("type.suppression", 2, _DISABLED_MESSAGE)
    ]


def test_candidate_directive_with_custom_java_marker_reports_once() -> None:
    profile = _configured(
        "custom-java",
        ("java",),
        (CommentSuppression(marker="mute-it", channel="disabled_types"),),
    )
    findings = _type_suppressions(_JAVA, _java_directive("mute-it"), _policy(profile))
    assert [(finding.rule, finding.line, finding.message) for finding in findings] == [
        ("type.suppression", 2, _DISABLED_MESSAGE)
    ]


def test_candidate_directive_with_custom_python_marker_reports_once() -> None:
    profile = _configured(
        "custom-python",
        ("python",),
        (CommentSuppression(marker="mute-it", channel="disabled_types"),),
    )
    code = "# pluvy: ignore-next-line type.annotation -- Kept inline mute-it.\nx: object = 1\n"
    findings = _type_suppressions(_PYTHON, code, _policy(profile))
    assert [(finding.rule, finding.line, finding.message) for finding in findings] == [
        ("type.suppression", 1, _DISABLED_MESSAGE)
    ]


@pytest.mark.parametrize(
    ("comment", "expected"),
    (
        ("nosonar", 1),
        ("NoSonar", 1),
        ("NOINSPECTION", 1),
        ("xnoSonar", 0),
        ("noinspectionX", 0),
        ("sonar", 0),
        ("CHECKSTYLE:OFF", 1),
        ("checkstyle : off", 1),
        ("CHECKSTYLE :  Off", 1),
        ("CHECKSTYLE OFF", 0),
    ),
)
def test_disabled_type_comment_matchers_follow_case_and_colon_rules(
    comment: str,
    expected: int,
) -> None:
    findings = _type_suppressions(_JAVA, _JAVA.comment_source(comment))
    assert len(findings) == expected
    if expected:
        assert [finding.message for finding in findings] == [_DISABLED_MESSAGE]


@pytest.mark.parametrize(
    ("comment", "expected"),
    (
        ("lint:ignore", 1),
        ("lint : ignore", 0),
        ("eslint-disable", 1),
        ("eslint-disable-line", 1),
        ("eslint-disable-lineX", 1),
        ("eslint-disable-next-line", 1),
        ("eslint-disable-next-lineX", 1),
        ("eslint-disable-next-line2", 1),
        ("eslint-disable-xxx", 1),
        ("xeslint-disable", 0),
        ("@ts-ignore", 1),
    ),
)
def test_comment_matchers_require_exact_literals_and_suffix_boundaries(
    comment: str,
    expected: int,
) -> None:
    findings = _type_suppressions(_PYTHON, _PYTHON.comment_source(comment))
    assert len(findings) == expected
    if expected:
        assert [finding.message for finding in findings] == [_FOREIGN_MESSAGE]


_HYPHEN_SUFFIX_COMMENT_LINT = _configured(
    "custom-hyphen-comment",
    ("python",),
    (CommentSuppression(marker="lint", suffixes=("off-",)),),
)

_HYPHEN_SUFFIX_DISABLED_TYPES_LINT = _configured(
    "custom-hyphen-disabled",
    ("python", "java"),
    (CommentSuppression(marker="lint", suffixes=("off-",), channel="disabled_types"),),
)


@pytest.mark.parametrize(
    ("comment", "expected"),
    (
        ("lintoff-rule", 1),
        ("lintoff-", 0),
        ("lintoff", 0),
        ("lint-off", 1),
    ),
)
def test_custom_hyphen_suffix_comment_marker_requires_word_boundary(
    comment: str,
    expected: int,
) -> None:
    findings = _type_suppressions(
        _PYTHON,
        _PYTHON.comment_source(comment),
        _policy(_HYPHEN_SUFFIX_COMMENT_LINT),
    )
    assert len(findings) == expected
    if expected:
        assert [(finding.line, finding.message) for finding in findings] == [
            (_PYTHON.comment_line, _FOREIGN_MESSAGE)
        ]


@pytest.mark.parametrize(
    "fixture",
    (_PYTHON, _JAVA),
    ids=(_PYTHON.language.value, _JAVA.language.value),
)
def test_custom_hyphen_suffix_disabled_types_marker_requires_word_boundary(
    fixture: _LanguageFixture,
) -> None:
    policy = _policy(_HYPHEN_SUFFIX_DISABLED_TYPES_LINT)
    findings = _type_suppressions(fixture, fixture.comment_source("lintoff-rule"), policy)
    assert [(finding.line, finding.message) for finding in findings] == [
        (fixture.comment_line, _DISABLED_MESSAGE)
    ]
    assert _type_suppressions(fixture, fixture.comment_source("lintoff-"), policy) == ()


@pytest.mark.parametrize(
    ("comment", "expected"),
    (
        ("/* CHECKSTYLE:\n OFF */", _DISABLED_MESSAGE),
        ("/* mypy:\nignore */", _FOREIGN_MESSAGE),
        ("/* pyright:\u00a0ignore */", _FOREIGN_MESSAGE),
        ("/* checkstyle\u00a0:\u00a0off */", _DISABLED_MESSAGE),
        ("/* lint : ignore */", None),
    ),
)
def test_external_matchers_accept_whitespace_around_colon(
    comment: str,
    expected: str | None,
) -> None:
    code = f"class Example {{\n    {comment}\n    int value = 1;\n}}\n"
    findings = _type_suppressions(_JAVA, code)
    assert [finding.message for finding in findings] == ([] if expected is None else [expected])


@pytest.mark.parametrize(
    ("comment", "expected"),
    (
        ("noqa: F401", 1),
        ("noqaé", 0),
        ("énoqa", 0),
        ("xnoqa", 0),
        ("noqaX", 0),
    ),
)
def test_comment_marker_boundaries_follow_unicode_word_characters(
    comment: str,
    expected: int,
) -> None:
    findings = _type_suppressions(_PYTHON, _PYTHON.comment_source(comment))
    assert len(findings) == expected
    if expected:
        assert [finding.message for finding in findings] == [_FOREIGN_MESSAGE]


@pytest.mark.parametrize(
    ("comment", "expected"),
    (
        ("İNOSONAR", 0),
        ("İCHECKSTYLE: OFF", 0),
        ("İ CHECKSTYLE: OFF", 1),
        ("NOSONARİ", 0),
        ("NoSonAr", 1),
        ("NOİNSPECTION", 1),
        ("noınspection", 1),
        ("noİnspection", 1),
        ("NOİNſPECTION", 1),
        ("NOSONAR\u0345", 1),
        ("/* CHEC\u212aSTYLE: OFF */", 1),
    ),
)
def test_disabled_type_matchers_stay_aligned_with_expanding_casefold(
    comment: str,
    expected: int,
) -> None:
    findings = _type_suppressions(_JAVA, _JAVA.comment_source(comment))
    assert len(findings) == expected
    if expected:
        assert [finding.message for finding in findings] == [_DISABLED_MESSAGE]


_CASE_INSENSITIVE_LINT = _configured(
    "custom-lint",
    ("python",),
    (
        CommentSuppression(
            marker="lint: ci",
            case_sensitive=False,
            whitespace="around_colon",
            channel="comments",
        ),
    ),
)


@pytest.mark.parametrize(
    ("comment", "expected"),
    (
        ("/* LINT: CİHAZ */", 0),
        ("/* LINT: CI */", 1),
        ("/* Lint : cI */", 1),
        ("/* LİNT: Cİ */", 1),
    ),
)
def test_case_insensitive_custom_marker_ignores_expanding_fold_characters(
    comment: str,
    expected: int,
) -> None:
    findings = _type_suppressions(
        _PYTHON,
        _PYTHON.comment_source(comment),
        _policy(_CASE_INSENSITIVE_LINT),
    )
    assert len(findings) == expected
    if expected:
        assert [finding.message for finding in findings] == [_FOREIGN_MESSAGE]


def test_at_prefixed_custom_marker_matches_comment() -> None:
    profile = _configured(
        "custom-at",
        ("python",),
        (CommentSuppression(marker="@mute-it"),),
    )
    findings = _type_suppressions(_PYTHON, _PYTHON.comment_source("@mute-it"), _policy(profile))
    assert [(finding.line, finding.message) for finding in findings] == [(1, _FOREIGN_MESSAGE)]


@pytest.mark.parametrize(
    "annotation",
    ('@SuppressWarnings("unchecked")', '@java.lang.SuppressWarnings("unchecked")'),
)
def test_java_core_suppress_warnings_survives_disabled_builtin_profile(annotation: str) -> None:
    policy = _policy(disable=("java-static-analysis",))
    code = f"class Example {{\n    {annotation}\n    int value;\n}}\n"
    findings = _type_suppressions(_JAVA, code, policy)
    assert [(finding.line, finding.message) for finding in findings] == [(2, _DISABLED_MESSAGE)]


@pytest.mark.parametrize(
    "annotation",
    (
        '@SuppressFBWarnings("X")',
        '@edu.umd.cs.findbugs.annotations.SuppressFBWarnings("X")',
    ),
)
def test_builtin_java_suppression_annotations_match_simple_and_qualified_names(
    annotation: str,
) -> None:
    code = f"class Example {{\n    {annotation}\n    int value;\n}}\n"
    findings = _type_suppressions(_JAVA, code)
    assert [(finding.line, finding.message) for finding in findings] == [(2, _DISABLED_MESSAGE)]


def test_java_string_literal_does_not_trigger_suppressions() -> None:
    code = 'class Example {\n    String value = "Object NOSONAR @SuppressWarnings";\n}\n'
    assert _type_suppressions(_JAVA, code) == ()


@pytest.mark.parametrize(
    ("imports", "member", "annotation", "expected"),
    (
        ("import annotations.Mute;\n", "", "@Mute", 1),
        ("", "", "@annotations.Mute", 1),
        ("import annotations.*;\n", "", "@Mute", 1),
        ("", "", "@Mute", 0),
        ("import other.Mute;\n", "", "@Mute", 0),
        ("import annotations.Mute;\n", "class Mute {}\n", "@Mute", 0),
    ),
)
def test_resolved_annotation_suppression_requires_proven_import(
    imports: str,
    member: str,
    annotation: str,
    expected: int,
) -> None:
    profile = _configured(
        "custom-annotation",
        ("java",),
        (AnnotationSuppression(annotation="annotations.Mute"),),
    )
    code = _java_annotation_source(imports, member, annotation)
    findings = _type_suppressions(_JAVA, code, _policy(profile))
    assert len(findings) == expected
    if expected:
        assert [finding.message for finding in findings] == [_DISABLED_MESSAGE]


@pytest.mark.parametrize("imports", ("", "import other.Mute;\n"))
def test_simple_name_annotation_suppression_matches_regardless_of_import(imports: str) -> None:
    profile = _configured(
        "custom-annotation",
        ("java",),
        (AnnotationSuppression(annotation="Mute", evidence="simple_name"),),
    )
    code = _java_annotation_source(imports, "", "@Mute")
    findings = _type_suppressions(_JAVA, code, _policy(profile))
    assert [finding.message for finding in findings] == [_DISABLED_MESSAGE]


def test_unprepared_tree_context_attaches_semantics_and_usage() -> None:
    source = Source("sample.py", b"# noqa\nvalue = 1\n", Language.PYTHON)
    context = tree_parser(Language.PYTHON).parse(source, Policy())
    assert context.external_semantics is None
    assert context.external_semantic_usage is None
    findings = SuppressionRule(PythonSuppressions()).check(context)
    assert [
        (finding.rule, finding.line, finding.column, finding.message) for finding in findings
    ] == [("type.suppression", 1, 1, _FOREIGN_MESSAGE)]
    assert context.external_semantics is not None
    assert context.external_semantic_usage is not None


def test_unprepared_context_with_invalid_custom_profile_fails_closed() -> None:
    profile = _configured(
        "foreign-suppressions",
        ("python",),
        (CommentSuppression(marker="custom"),),
    )
    policy = _policy(profile)
    source = Source("sample.py", b"# custom\nvalue = 1\n", Language.PYTHON)
    context = tree_parser(Language.PYTHON).parse(source, policy)
    assert context.external_semantics is None
    with pytest.raises(ValueError, match=_CONFLICT_PATTERN):
        findings = SuppressionRule(PythonSuppressions()).check(context)
        assert findings == ()
