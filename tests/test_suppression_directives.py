"""External suppression directives stay reported unless the project names them exactly."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from pluvy.cli import main
from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.models import Language, Policy, Source
from pluvy.policy.models import Checkers
from pluvy.policy.type_options import TypeSuppressionOptions

_SUPPRESSION = "type.suppression"


def _policy(allowed: tuple[str, ...]) -> Policy:
    return Policy(
        checkers=Checkers(
            type_suppression=TypeSuppressionOptions(external_directives=allowed),
        )
    )


def _findings(
    code: str,
    language: Language = Language.PYTHON,
    path: str = "app.py",
    allowed: tuple[str, ...] = (),
) -> tuple[Finding, ...]:
    return check(Source(path, code.encode(), language), _policy(allowed))


def _suppressions(
    code: str,
    language: Language = Language.PYTHON,
    path: str = "app.py",
    allowed: tuple[str, ...] = (),
) -> list[tuple[int, int]]:
    return [
        (finding.line, finding.column)
        for finding in _findings(code, language, path, allowed)
        if finding.rule == _SUPPRESSION
    ]


@pytest.mark.parametrize(
    ("code", "language", "path", "line"),
    [
        ("# noqa: ANN401\nvalue: int = 1\n", Language.PYTHON, "app.py", 1),
        ("# type: ignore\nvalue: int = 1\n", Language.PYTHON, "app.py", 1),
        ("# pyright: ignore\nvalue: int = 1\n", Language.PYTHON, "app.py", 1),
        ("# mypy: ignore\nvalue: int = 1\n", Language.PYTHON, "app.py", 1),
        ("// @ts-ignore\nconst value = 1;\n", Language.TYPESCRIPT, "app.ts", 1),
        ("// @ts-nocheck\nconst value = 1;\n", Language.TYPESCRIPT, "app.ts", 1),
        ("// @ts-expect-error\nconst value = 1;\n", Language.TYPESCRIPT, "app.ts", 1),
        ("// eslint-disable\nconst value = 1;\n", Language.TYPESCRIPT, "app.ts", 1),
        ("// eslint-disable-next-line\nconst value = 1;\n", Language.TYPESCRIPT, "app.ts", 1),
        ("// eslint-disable-line\nconst value = 1;\n", Language.JAVASCRIPT, "app.js", 1),
        ("package demo\n// nolint\nvar other = 1\n", Language.GO, "demo.go", 2),
        ("package demo\n// lint:ignore\nvar other = 1\n", Language.GO, "demo.go", 2),
    ],
    ids=[
        "noqa",
        "type-ignore",
        "pyright",
        "mypy",
        "ts-ignore",
        "ts-nocheck",
        "ts-expect-error",
        "eslint-disable",
        "eslint-next-line",
        "eslint-line",
        "nolint",
        "lint-ignore",
    ],
)
def test_default_behavior_reports_one_finding_at_the_comment_start(
    code: str, language: Language, path: str, line: int
) -> None:
    assert _suppressions(code, language, path) == [(line, 1)]


def test_default_behavior_reports_a_comment_once_even_with_two_directives() -> None:
    assert _suppressions("# noqa: ANN401 # type: ignore\nvalue: int = 1\n") == [(1, 1)]
    block = "/*\n * noqa\n * type: ignore\n */\nconst value = 1;\n"
    assert _suppressions(block, Language.TYPESCRIPT, "app.ts") == [(1, 1)]


def test_allowlisted_directive_stops_reporting_and_others_stay() -> None:
    allowed = ("noqa",)
    allowed_code = "from typing import Any\n# noqa: ANN401\nvalue: int = 1\n"
    assert _suppressions(allowed_code, allowed=allowed) == []
    assert _suppressions("# type: ignore\nvalue: int = 1\n", allowed=allowed) == [(1, 3)]


def test_mixed_comment_reports_only_the_prohibited_directive_position() -> None:
    code = "# noqa: ANN401 # type: ignore\nvalue: int = 1\n"
    assert _suppressions(code, allowed=("noqa",)) == [(1, 18)]


def test_multiline_block_comment_reports_the_second_directive_position() -> None:
    code = "/*\n * noqa\n * type: ignore\n */\nconst value = 1;\n"
    assert _suppressions(code, Language.TYPESCRIPT, "app.ts", ("noqa",)) == [(3, 4)]


def test_allowlist_entry_matches_absorbed_whitespace() -> None:
    assert _suppressions("# type:   ignore\nvalue: int = 1\n", allowed=("type: ignore",)) == []
    normalized = Policy.model_validate_json(
        '{"checkers":{"type.suppression":{"external_directives":["  type:    ignore  "]}}}'
    )
    assert normalized.checkers.type_suppression.external_directives == ("type: ignore",)


def test_directive_matching_stays_case_sensitive() -> None:
    assert _suppressions("# noqa\nvalue: int = 1\n", allowed=("NOQA",)) == [(1, 3)]
    assert _suppressions("# noqa\nvalue: int = 1\n", allowed=("noqa",)) == []


def test_allowlist_matches_the_exact_directive_text() -> None:
    code = "// eslint-disable-next-line\nconst value = 1;\n"
    assert _suppressions(code, Language.TYPESCRIPT, "app.ts", ("eslint-disable",)) == [(1, 4)]
    assert _suppressions(code, Language.TYPESCRIPT, "app.ts", ("eslint-disable-next-line",)) == []


_INDENTED_BLOCK = "    /* noqa\n  汉 type: ignore */\nconst value = 1;\n"
_MIXED_FIRST_LINE_BLOCK = "    /* noqa type: ignore */\nconst value = 1;\n"


def test_block_comment_continuation_columns_start_at_the_physical_line() -> None:
    assert _suppressions(_INDENTED_BLOCK, Language.TYPESCRIPT, "app.ts", ("noqa",)) == [(2, 7)]
    assert _suppressions(_MIXED_FIRST_LINE_BLOCK, Language.TYPESCRIPT, "app.ts", ("noqa",)) == [
        (1, 13)
    ]


def test_block_comment_default_position_stays_at_the_comment_start() -> None:
    assert _suppressions(_INDENTED_BLOCK, Language.TYPESCRIPT, "app.ts") == [(1, 5)]
    assert _suppressions(_MIXED_FIRST_LINE_BLOCK, Language.TYPESCRIPT, "app.ts") == [(1, 5)]


def test_crlf_block_comment_columns_follow_physical_lines() -> None:
    crlf = "    /* noqa\r\n  汉 type: ignore */\r\nconst value = 1;\r\n"
    assert _suppressions(crlf, Language.TYPESCRIPT, "app.ts", ("noqa",)) == [(2, 7)]
    mixed = "    /* noqa type: ignore */\r\nconst value = 1;\r\n"
    assert _suppressions(mixed, Language.TYPESCRIPT, "app.ts", ("noqa",)) == [(1, 13)]
    assert _suppressions(crlf, Language.TYPESCRIPT, "app.ts") == [(1, 5)]


@pytest.mark.parametrize(
    "document",
    [
        '{"checkers":{"type.suppression":{"external_directives":[""]}}}',
        '{"checkers":{"type.suppression":{"external_directives":["   "]}}}',
        '{"checkers":{"type.suppression":{"external_directive":["noqa"]}}}',
    ],
    ids=["empty", "blank", "misspelled-option"],
)
def test_invalid_allowlist_configuration_fails_closed(document: str) -> None:
    with pytest.raises(ValidationError):
        Policy.model_validate_json(document)


def test_pluvy_directive_validation_is_unaffected_by_the_allowlist() -> None:
    allowed = ("noqa",)
    invalid = "# pluvy: ignore-next-line missing.rule -- Reason.\nvalue: object = 1\n"
    assert _suppressions(invalid, allowed=allowed) == [(1, 1)]
    unused = "from typing import Any\n# pluvy: ignore-next-line type.broad -- Reason.\nx: Any = 1\n"
    assert _suppressions(unused, allowed=allowed) == [(2, 1)]
    used = (
        "from typing import Any\n# pluvy: ignore-next-line type.annotation -- Reason.\nx: Any = 1\n"
    )
    assert _findings(used, allowed=allowed) == ()


def test_allowlisting_the_pluvy_directive_text_does_not_exempt_it() -> None:
    allowed = ("pluvy: ignore-next-line type.broad -- Reason.",)
    code = "# pluvy: ignore-next-line missing.rule -- Reason.\nvalue: object = 1\n"
    assert _suppressions(code, allowed=allowed) == [(1, 1)]


@pytest.mark.parametrize(
    ("code", "language", "path", "allowed", "expected"),
    [
        (
            "class Sample {\n// NOSONAR\nint value = 1;\n}\n",
            Language.JAVA,
            "Sample.java",
            ("NOSONAR",),
            [(2, 1)],
        ),
        (
            "class Sample {\n// noinspection\nint value = 1;\n}\n",
            Language.JAVA,
            "Sample.java",
            ("noinspection",),
            [(2, 1)],
        ),
        (
            'class Sample {\n@SuppressWarnings("unchecked")\nint value = 1;\n}\n',
            Language.JAVA,
            "Sample.java",
            ("SuppressWarnings",),
            [(2, 1)],
        ),
        ("#[allow(dead_code)]\nfn run() {}\n", Language.RUST, "app.rs", ("allow",), [(1, 1)]),
        (
            "import typing\n@typing.no_type_check\ndef run() -> None:\n    pass\n",
            Language.PYTHON,
            "app.py",
            ("no_type_check",),
            [(2, 2)],
        ),
    ],
    ids=["sonar", "noinspection", "suppress-warnings", "rust-allow", "no-type-check"],
)
def test_language_owned_suppression_markers_are_never_allowlisted(
    code: str,
    language: Language,
    path: str,
    allowed: tuple[str, ...],
    expected: list[tuple[int, int]],
) -> None:
    assert _suppressions(code, language, path, allowed) == expected


def _configured_root(tmp_path: Path, document: str) -> Path:
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text(document)
    return tmp_path


def test_configured_allowlist_is_read_from_the_policy_file(tmp_path: Path) -> None:
    document = '{"checkers":{"type.suppression":{"external_directives":["noqa"]}}}'
    root = _configured_root(tmp_path, document)
    source = root / "app.py"
    source.write_text("# noqa: ANN401\nvalue: int = 1\n")
    assert main(["--root", str(root), "--all"]) == 0
    source.write_text("# type: ignore\nvalue: int = 1\n")
    assert main(["--root", str(root), "--all"]) == 1


def test_invalid_allowlist_in_the_policy_file_fails_the_run(tmp_path: Path) -> None:
    document = '{"checkers":{"type.suppression":{"external_directives":["   "]}}}'
    root = _configured_root(tmp_path, document)
    (root / "app.py").write_text("value: int = 1\n")
    assert main(["--root", str(root), "--all"]) == 2
