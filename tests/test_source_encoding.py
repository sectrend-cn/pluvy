"""Source encodings: PEP 263 Python declarations and fail-closed UTF-8 elsewhere."""

import subprocess
from pathlib import Path

import pytest

from pluvy.cli import main
from pluvy.diagnostics import Report
from pluvy.languages.python.source_encoding import PythonSourceEncoding
from pluvy.source import Utf8Encoding

_POLICY = '{"version": 2, "include": ["*"]}'
_LATIN1 = "# -*- coding: latin-1 -*-\nNAME = 'café'\nfrom os import *\n"
_CP1251 = "#!python\r\n# -*- coding: windows-1251 -*-\r\nWORD = 'да'\r\n"


def _project(root: Path, files: dict[str, bytes]) -> None:
    (root / ".pluvy").mkdir(parents=True)
    (root / ".pluvy" / "pluvy.json").write_text(_POLICY, encoding="utf-8")
    for name, content in files.items():
        (root / name).write_bytes(content)


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(
        ("git", "-C", str(root), "-c", "core.hooksPath=/dev/null", *arguments),
        check=True,
        capture_output=True,
    )


def _repository(root: Path, files: dict[str, bytes]) -> Path:
    _project(root, files)
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "base")
    return root


def _reject(content: bytes, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        decoded = PythonSourceEncoding().to_utf8(content)
        pytest.fail(f"accepted undeclared bytes as {decoded!r}")


def test_utf8_python_sources_are_returned_unchanged() -> None:
    content = "NAME = 'café'\n".encode()
    marked = b"\xef\xbb\xbf" + content

    assert PythonSourceEncoding().to_utf8(content) is content
    assert PythonSourceEncoding().to_utf8(marked) is marked


def test_declared_python_sources_are_re_encoded_as_utf8_with_the_same_lines() -> None:
    latin1 = _LATIN1.encode("latin-1")
    cp1251 = _CP1251.encode("windows-1251")

    assert PythonSourceEncoding().to_utf8(latin1) == _LATIN1.encode("utf-8")
    assert PythonSourceEncoding().to_utf8(cp1251) == _CP1251.encode("utf-8")
    assert PythonSourceEncoding().to_utf8(cp1251).count(b"\n") == cp1251.count(b"\n")


def test_a_declaration_after_a_code_line_is_ignored() -> None:
    _reject("NAME = 1\n# coding: latin-1\nX = 'é'\n".encode("latin-1"), "'utf-8' codec")


def test_undeclared_non_utf8_python_sources_fail() -> None:
    _reject(b"\xff\xfe broken\n", "encoding")


def test_unknown_declared_codecs_fail() -> None:
    _reject(b"# coding: not-a-codec\nX = 1\n", "not-a-codec")


def test_a_declaration_contradicting_a_utf8_mark_fails() -> None:
    _reject(b"\xef\xbb\xbf# coding: latin-1\nX = 1\n", "encoding")


def test_bytes_invalid_in_the_declared_codec_fail() -> None:
    _reject(b"# coding: ascii\nX = '\xe9'\n", "ascii")


def test_languages_without_declarations_stay_strict_utf8() -> None:
    with pytest.raises(UnicodeDecodeError):
        decoded = Utf8Encoding().to_utf8(b"package main\n// \xe9\n")
        pytest.fail(f"accepted latin-1 bytes as {decoded!r}")


def test_full_audit_reports_findings_in_declared_python_sources(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, {"module.py": _LATIN1.encode("latin-1")})

    status = main(["--root", str(tmp_path), "--all", "--format", "json"])

    report = Report.model_validate_json(capsys.readouterr().out)
    assert status == 1
    assert [(f.path, f.line, f.rule) for f in report.findings] == [
        ("module.py", 3, "imports.wildcard")
    ]


def test_changed_audit_reads_declared_unchanged_and_baseline_sources(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repository = _repository(
        tmp_path,
        {
            "legacy.py": _CP1251.encode("windows-1251"),
            "module.py": b"X = 1\n",
        },
    )
    (repository / "module.py").write_bytes(b"X = 2\n")

    status = main(["--root", str(repository), "--base", "HEAD", "--format", "json"])

    assert status == 0
    assert Report.model_validate_json(capsys.readouterr().out).findings == ()


@pytest.mark.parametrize("output", ["text", "json"])
@pytest.mark.parametrize(
    "name",
    ["invalid-\udcff.py", "clean-\udcff\x1b[2K\rFORGED\nnext.py"],
)
def test_unencodable_source_path_fails_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], output: str, name: str
) -> None:
    _project(tmp_path, {name: b"value: object = 1\n"})

    status = main(["--root", str(tmp_path), "--all", "--format", output])

    captured = capsys.readouterr()
    assert status == 2
    assert captured.out == ""
    assert captured.err == f"Architecture gate error: Source path is not valid UTF-8: {name!r}\n"


def test_undeclared_non_utf8_sources_fail_closed_naming_the_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, {"main.go": b"package main\n// caf\xe9\n"})

    status = main(["--root", str(tmp_path), "--all"])

    assert status == 2
    assert "Cannot read source text of main.go" in capsys.readouterr().err
