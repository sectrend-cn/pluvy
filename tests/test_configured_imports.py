"""Configured third-party specifiers keep matching one exact import module."""

from pathlib import Path

import pytest

from pluvy.cli import main
from pluvy.diagnostics import Report
from pluvy.engine import check
from pluvy.policy.models import Policy
from pluvy.source import Language, Source


@pytest.mark.parametrize(
    ("language", "path", "content", "module", "position"),
    [
        (
            Language.PYTHON,
            "app.py",
            "from vendor.sub import fetch\n\ndef run() -> str:\n    return fetch()\n",
            "vendor.sub",
            (4, 12),
        ),
        (
            Language.JAVASCRIPT,
            "app.js",
            'import { fetch } from "vendor/sub";\nexport function run() { return fetch(); }\n',
            "vendor/sub",
            (2, 32),
        ),
        (
            Language.TYPESCRIPT,
            "app.ts",
            'import { fetch } from "vendor/sub";\n'
            "export function run(): string { return fetch(); }\n",
            "vendor/sub",
            (2, 40),
        ),
        (
            Language.GO,
            "app.go",
            'package demo\n\nimport "vendor/sub"\n\nfunc run() string { return sub.Fetch() }\n',
            "vendor/sub",
            (5, 28),
        ),
        (
            Language.JAVA,
            "app.java",
            "import vendor.sub.Client;\n\npublic class Demo {\n"
            "    public String run() { return Client.fetch(); }\n}\n",
            "vendor.sub.Client",
            (4, 34),
        ),
    ],
)
def test_configured_package_root_keeps_exact_import_matching(
    language: Language,
    path: str,
    content: str,
    module: str,
    position: tuple[int, int],
) -> None:
    """A configured package root never classifies a deeper submodule import."""
    source = Source(path, content.encode(), language)
    exact = check(source, Policy(third_party_modules=(module,)))
    assert [(f.line, f.column) for f in exact if f.rule == "type.boundary"] == [position]
    rooted = check(source, Policy(third_party_modules=("vendor",)))
    assert [f for f in rooted if f.rule == "type.boundary"] == []


@pytest.mark.parametrize(
    "content",
    [
        'const api = require("vendor");\n',
        'const api = require(/* client */ "vendor");\n',
    ],
)
def test_require_literal_matches_configured_third_party_module(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str
) -> None:
    (tmp_path / "app.ts").write_text(content)
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy" / "pluvy.json").write_text(
        '{"include":["app.ts"],"third_party_modules":["vendor"]}\n'
    )

    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.findings == ()


def test_rust_crate_root_satisfies_sub_item_import_liveness(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "lib.rs").write_text("use vendor::sub::fetch;\n")
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy" / "pluvy.json").write_text(
        '{"include":["lib.rs"],"third_party_modules":["vendor"]}\n'
    )

    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.findings == ()


@pytest.mark.parametrize(
    ("rust_source", "declared"),
    [
        ("use vendor::sub::fetch;\n", "other"),
        ("use crate::sub::fetch;\n", "crate"),
    ],
)
def test_unmatched_rust_declaration_warns_during_full_audit(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    rust_source: str,
    declared: str,
) -> None:
    (tmp_path / "lib.rs").write_text(rust_source)
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy" / "pluvy.json").write_text(
        f'{{"include":["lib.rs"],"third_party_modules":["{declared}"]}}\n'
    )

    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert len(report.findings) == 1
    warning = report.findings[0]
    assert (warning.rule, warning.severity, warning.path) == (
        "type.boundary",
        "warning",
        ".pluvy/pluvy.json",
    )
    assert warning.message == f"third-party module '{declared}' matches no selected source imports"
