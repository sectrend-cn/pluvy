"""Verify changed-scope selection across definitions, statements and change modes."""

import subprocess
from pathlib import Path

import pytest

from pluvy.cli import main
from pluvy.models import Report


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        ("git", "-C", str(root), *arguments), check=True, capture_output=True, text=True
    ).stdout


def test_staged_usage_reads_unchanged_consumers_from_index(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "models.py").write_text("class Item:\n    value: int = 1\n")
    (repository / "consumer.py").write_text(
        "from models import Item\ndef read(item: Item) -> int:\n    return item.value\n"
    )
    _git(repository, "add", "models.py", "consumer.py")
    _git(repository, "commit", "-qm", "usage fixture")
    (repository / "models.py").write_text("class Item:\n    value: int = 2\n")
    _git(repository, "add", "models.py")
    (repository / "consumer.py").write_text("def broken(:")
    assert main(["--root", str(repository), "--staged", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.files == 1
    assert report.usage_files == 3
    assert report.findings == ()


def test_staged_structure_uses_index_paths_despite_working_tree_move(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / ".pluvy/pluvy.json").write_text(
        '{"checkers":{"architecture.structure":{"placements":['
        '{"name":"language rules","paths":["*_rules.py"],'
        '"allowed_paths":["languages/*"]}]}}}'
    )
    assert _git(repository, "add", ".pluvy/pluvy.json") == ""
    assert _git(repository, "commit", "-qm", "configure structure") == ""
    source = repository / "python_rules.py"
    source.write_text("value: int = 1\n")
    assert _git(repository, "add", "python_rules.py") == ""
    (repository / "languages").mkdir()
    moved = repository / "languages/python_rules.py"
    source.rename(moved)
    before = _git(repository, "status", "--porcelain=v1")
    assert main(["--root", str(repository), "--staged"]) == 1
    assert "architecture.structure" in capsys.readouterr().out
    assert main(["--root", str(repository), "--base", "HEAD"]) == 0
    assert _git(repository, "status", "--porcelain=v1") == before
    assert moved.read_text() == "value: int = 1\n"


@pytest.mark.parametrize("mode", ["--base", "--staged"])
@pytest.mark.parametrize(
    "case",
    [
        (
            "def old(value):\n    return value\n\ndef changed(value):\n    return 1\n",
            "def old(value):\n    return value\n\ndef changed(value):\n    return 2\n",
            {4},
        ),
        (
            "@decorate(1)\ndef changed(value):\n    return value\n\ndef old(value):\n"
            "    return value\n",
            "@decorate(2)\ndef changed(value):\n    return value\n\ndef old(value):\n"
            "    return value\n",
            {2},
        ),
        (
            "class Model:\n    def changed(self, value):\n        return 1\n"
            "    def old(self, value):\n        return value\n",
            "class Model:\n    def changed(self, value):\n        return 2\n"
            "    def old(self, value):\n        return value\n",
            {2},
        ),
        (
            "@decorate(1)\nclass Model:\n    def first(self, value):\n"
            "        return value\n    def second(self, value):\n        return value\n",
            "@decorate(2)\nclass Model:\n    def first(self, value):\n"
            "        return value\n    def second(self, value):\n        return value\n",
            {3, 5},
        ),
        (
            "def changed(value):\n    unused = 1\n    return value\n\n"
            "def old(value):\n    return value\n",
            "def changed(value):\n    return value\n\ndef old(value):\n    return value\n",
            {1},
        ),
        (
            "def outer(value):\n    def inner(other):\n        return 1\n"
            "    return inner(value)\n\ndef old(value):\n    return value\n",
            "def outer(value):\n    def inner(other):\n        return 2\n"
            "    return inner(value)\n\ndef old(value):\n    return value\n",
            {1, 2},
        ),
    ],
)
def test_changed_modes_report_affected_definitions(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    mode: str,
    case: tuple[str, str, set[int]],
) -> None:
    before, after, expected_lines = case
    source = repository / "app.py"
    source.write_text(before)
    _git(repository, "add", "app.py")
    _git(repository, "commit", "-qm", "scope fixture")
    source.write_text(after)
    options = ["HEAD"] if mode == "--base" else []
    if mode == "--staged":
        _git(repository, "add", "app.py")
    assert main(["--root", str(repository), mode, *options, "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.scope == "affected_definitions_and_statements"
    assert {f.line for f in report.findings if f.rule == "type.signature"} == expected_lines


@pytest.mark.parametrize("mode", ["--base", "--staged"])
def test_changed_modes_audit_sources_marked_binary_by_attributes(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    mode: str,
) -> None:
    (repository / ".gitattributes").write_text("*.py -diff\n")
    assert _git(repository, "add", ".gitattributes") == ""
    assert _git(repository, "commit", "-qm", "binary source attributes") == ""
    source = repository / "app.py"
    source.write_text("def run(value):\n    return value\n")
    options = ["HEAD"] if mode == "--base" else []
    if mode == "--staged":
        assert _git(repository, "add", "app.py") == ""
    assert main(["--root", str(repository), mode, *options, "--format", "json"]) == 1
    changed = Report.model_validate_json(capsys.readouterr().out)
    assert main(["--root", str(repository), "--all", "--format", "json"]) == 1
    full = Report.model_validate_json(capsys.readouterr().out)
    expected = {
        (finding.line, finding.rule) for finding in full.findings if finding.path == "app.py"
    }
    assert expected
    assert {
        (finding.line, finding.rule) for finding in changed.findings if finding.path == "app.py"
    } == expected


@pytest.mark.parametrize("mode", ["--base", "--staged"])
def test_permission_only_changes_keep_an_empty_scope(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    mode: str,
) -> None:
    source = repository / "app.py"
    source.write_text("def run(value):\n    return value\n")
    assert _git(repository, "add", "app.py") == ""
    assert _git(repository, "commit", "-qm", "violating baseline") == ""
    assert main(["--root", str(repository), "--all"]) == 1
    assert "type.signature" in capsys.readouterr().out
    if mode == "--staged":
        assert _git(repository, "update-index", "--chmod=+x", "app.py") == ""
        options = ["--staged"]
    else:
        source.chmod(0o755)
        options = ["--base", "HEAD"]
    assert main(["--root", str(repository), *options, "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.findings == ()


def test_changed_module_statement_expands_multiline_expression(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = repository / "app.py"
    source.write_text(
        "import json\nbody = json.dumps({\n    'count': 1,\n})\ndef old(value):\n    return value\n"
    )
    _git(repository, "add", "app.py")
    _git(repository, "commit", "-qm", "statement fixture")
    source.write_text(source.read_text().replace("'count': 1", "'count': 2"))
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert [(f.rule, f.line) for f in report.findings] == [("type.broad", 2)]


def test_unchanged_debt_is_visible_only_in_full_audit(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = repository / "app.py"
    source.write_text("def old(value):\n    return value\n\nvalue: int = 1\n")
    _git(repository, "add", "app.py")
    _git(repository, "commit", "-qm", "debt fixture")
    source.write_text(source.read_text().replace("value: int = 1", "value: int = 2"))
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 0
    changed = Report.model_validate_json(capsys.readouterr().out)
    assert changed.findings == ()
    assert main(["--root", str(repository), "--all", "--format", "json"]) == 1
    full = Report.model_validate_json(capsys.readouterr().out)
    assert full.scope == "full_files"
    assert any(f.rule == "type.signature" for f in full.findings)


@pytest.mark.parametrize(
    "case",
    [
        (
            "sample.go",
            "package sample\nfunc Old(value any) {}\nfunc Changed(value any) { println(1) }\n",
            "package sample\nfunc Old(value any) {}\nfunc Changed(value any) { println(2) }\n",
            "type.broad",
        ),
        (
            "sample.ts",
            "function old(value: any) { return value; }\n"
            "function changed(value: any) { return 1; }\n",
            "function old(value: any) { return value; }\n"
            "function changed(value: any) { return 2; }\n",
            "type.broad",
        ),
        (
            "Sample.java",
            "class Sample {\n Object old(Object value) { return value; }\n"
            " Object changed(Object value) { return null; }\n}\n",
            "class Sample {\n Object old(Object value) { return value; }\n"
            " Object changed(Object value) { return value; }\n}\n",
            "type.broad",
        ),
    ],
)
def test_changed_scopes_use_registered_language_grammar(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str, str, str],
) -> None:
    filename, before, after, rule = case
    source = repository / filename
    source.write_text(before)
    _git(repository, "add", filename)
    _git(repository, "commit", "-qm", "language fixture")
    source.write_text(after)
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    findings = [f for f in report.findings if f.rule == rule]
    assert findings
    changed_line = next(
        index for index, line in enumerate(after.splitlines(), 1) if "hanged(" in line
    )
    assert {f.line for f in findings} == {changed_line}


_RUST_IMPL = """struct Holder {
    value: i32,
}

impl Holder {
    fn alpha(&self) -> i32 {
        let encoded = serde_json::to_string(&self.value);
        self.value
    }

    fn beta(&self) -> i32 {
        let encoded = serde_json::to_string(&self.value);
        self.value
    }
}
"""


def test_changed_scope_selects_only_the_edited_rust_impl_method(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An edit inside one impl method keeps that method and drops its sibling's diagnostics."""
    source = repository / "sample.rs"
    source.write_text(_RUST_IMPL)
    assert _git(repository, "add", "sample.rs") == ""
    assert _git(repository, "commit", "-qm", "rust fixture") == ""
    source.write_text(_RUST_IMPL.replace("        self.value\n", "        self.value + 1\n", 1))
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert {(finding.line, finding.rule) for finding in report.findings} == {
        (6, "unused.function"),
        (7, "type.broad"),
    }


_RUST_ATTRIBUTED = """struct Holder {
    value: i32,
}

#[inline]
fn alpha(h: &Holder) -> i32 {
    let encoded = serde_json::to_string(&h.value);
    h.value + 1
}

pub fn run(h: &Holder) -> i32 { alpha(h) }
"""


def test_changed_scope_keeps_an_attributed_function_diagnostic(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An edit inside an attributed function keeps that function's own diagnostics."""
    source = repository / "sample.rs"
    source.write_text(_RUST_ATTRIBUTED)
    assert _git(repository, "add", "sample.rs") == ""
    assert _git(repository, "commit", "-qm", "rust attribute fixture") == ""
    source.write_text(_RUST_ATTRIBUTED.replace("    h.value + 1\n", "    h.value + 2\n", 1))
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert {(finding.line, finding.rule) for finding in report.findings} == {(7, "type.broad")}


_RUST_COMMENTED_IMPL = """struct Holder {{
    value: i32,
}}

impl Holder where Self: Sized {{{comment}
    fn alpha(&self) -> i32 {{
        let encoded = serde_json::to_string(&self.value);
        self.value
    }}

    fn beta(&self) -> i32 {{
        let encoded = serde_json::to_string(&self.value);
        self.value
    }}
}}
"""

_RUST_COMMENTED_TRAIT = """trait Holder {{{comment}
    fn alpha(&self) -> i32 {{
        let encoded = serde_json::to_string(&1);
        1
    }}

    fn beta(&self) -> i32 {{
        let encoded = serde_json::to_string(&2);
        2
    }}
}}
"""

_RUST_COMMENTED_MODULE = """mod block {{{comment}
    pub fn alpha() -> i32 {{
        let encoded = serde_json::to_string(&1);
        1
    }}

    pub fn beta() -> i32 {{
        let encoded = serde_json::to_string(&2);
        2
    }}
}}
"""


@pytest.mark.parametrize("mode", ["--base", "--staged"])
@pytest.mark.parametrize("comment", [" // numeric helpers", " /* numeric helpers */"])
@pytest.mark.parametrize(
    "block",
    [
        (
            _RUST_COMMENTED_IMPL,
            5,
            {
                (6, "unused.function"),
                (7, "type.broad"),
                (11, "unused.function"),
                (12, "type.broad"),
            },
        ),
        (_RUST_COMMENTED_TRAIT, 1, {(3, "type.broad"), (8, "type.broad")}),
        (_RUST_COMMENTED_MODULE, 1, {(3, "type.broad"), (8, "type.broad")}),
    ],
    ids=["impl", "trait", "mod"],
)
def test_changed_scope_selects_a_block_whose_header_carries_a_comment(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    mode: str,
    comment: str,
    block: tuple[str, int, set[tuple[int, str]]],
) -> None:
    """An edit on a commented block header still speaks for the whole block."""
    template, header_line, expected = block
    source = repository / "sample.rs"
    source.write_text(template.format(comment=""))
    assert _git(repository, "add", "sample.rs") == ""
    assert _git(repository, "commit", "-qm", "rust commented header fixture") == ""
    source.write_text(template.format(comment=comment))
    assert source.read_text().splitlines()[header_line - 1].startswith(("impl", "trait", "mod"))
    options = ["HEAD"] if mode == "--base" else []
    if mode == "--staged":
        assert _git(repository, "add", "sample.rs") == ""
    assert main(["--root", str(repository), mode, *options, "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert {(finding.line, finding.rule) for finding in report.findings} == expected


@pytest.mark.parametrize("mode", ["--base", "--staged"])
def test_changed_scope_locates_a_multi_line_use_inside_an_inline_module(
    repository: Path, capsys: pytest.CaptureFixture[str], mode: str
) -> None:
    """An edit on a use continuation line still reports the anchor that use spells."""
    policy = repository / ".pluvy/pluvy.json"
    policy.write_text(
        '{"checkers":{"architecture.import":{"boundaries":[{"name":"domain",'
        '"sources":["*.rs"],"forbidden_imports":["vendor::*"]}]}}}\n'
    )
    before = "mod inner {\n    use vendor::{\n        Alpha,\n    };\n}\n"
    after = "mod inner {\n    use vendor::{\n        Alpha,\n        Beta,\n    };\n}\n"
    source = repository / "sample.rs"
    source.write_text(before)
    assert _git(repository, "add", ".pluvy/pluvy.json", "sample.rs") == ""
    assert _git(repository, "commit", "-qm", "rust import fixture") == ""
    source.write_text(after)
    options = ["HEAD"] if mode == "--base" else []
    if mode == "--staged":
        assert _git(repository, "add", "sample.rs") == ""
    assert main(["--root", str(repository), mode, *options, "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert sorted((finding.line, finding.rule) for finding in report.findings) == [
        (2, "architecture.import"),
        (2, "architecture.import"),
    ]


def test_changed_file_obligations_are_not_filtered_by_finding_line(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    policy = repository / ".pluvy/pluvy.json"
    policy.write_text(
        '{"checkers":{"architecture.owner":{"owners":[{"name":"other","paths":["other/*"]}]},'
        '"architecture.structure":{"placements":[{"name":"app","paths":["app.py"],'
        '"allowed_paths":["src/*"]}]}}}'
    )
    _git(repository, "add", ".pluvy/pluvy.json")
    _git(repository, "commit", "-qm", "file policy fixture")
    (repository / "app.py").write_text("def run() -> int:\n    return 2\n")
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert {f.rule for f in report.findings} == {"architecture.owner", "architecture.structure"}
    assert all(f.scope == "file" for f in report.findings)
