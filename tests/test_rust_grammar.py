"""Lock Rust grammar acceptance for raw borrows while preserving syntax recovery."""

from pathlib import Path

import pytest
from tree_sitter import Node

from pluvy.cli import main
from pluvy.diagnostics import Finding, Report
from pluvy.engine import check
from pluvy.languages.rust.plugin import RustLanguage
from pluvy.policy.models import Policy
from pluvy.source import Language, Source

ISSUE70_SAMPLE = (
    "pub fn length(raw: String) -> usize {\n"
    "    let value = &raw;\n"
    "    value.len()\n"
    "}\n"
    "fn stale() -> usize { 1 }\n"
)


def _check(content: str) -> tuple[Finding, ...]:
    """Analyze a Rust snapshot through the public engine composition."""
    return check(Source("lib.rs", content.encode(), Language.RUST), Policy())


def _root(content: str) -> Node:
    """Parse a Rust snapshot with the plugin-owned grammar."""
    source = Source("lib.rs", content.encode(), Language.RUST)
    return RustLanguage().parser.tree(source).root_node


def _syntax_error_nodes(root: Node) -> list[Node]:
    """Collect error and missing nodes to prove the parser accepted the fixture."""
    pending: list[Node] = [root]
    errors: list[Node] = []
    while pending:
        node = pending.pop()
        if node.is_error or node.is_missing:
            errors.append(node)
        pending.extend(node.children)
    return errors


def test_issue70_raw_borrow_parses_and_reports_stale(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Lock that borrowing a variable named raw parses cleanly and keeps usage findings."""
    root = _root(ISSUE70_SAMPLE)
    assert root.has_error is False
    assert _syntax_error_nodes(root) == []
    findings = _check(ISSUE70_SAMPLE)
    assert "syntax warning" not in caplog.text
    assert [(finding.rule, finding.line, finding.column) for finding in findings] == [
        ("unused.function", 5, 4)
    ]
    assert not any(finding.rule == "unused.parameter" for finding in findings)


def test_issue70_raw_borrow_cli_reports_stale(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Keep the issue sample's only defect visible through the CLI report."""
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text("{}\n")
    (tmp_path / "lib.rs").write_text(ISSUE70_SAMPLE)
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.files == 1
    assert [(finding.rule, finding.line, finding.column) for finding in report.findings] == [
        ("unused.function", 5, 4)
    ]


@pytest.mark.parametrize(
    ("operator", "parameter", "return_type"),
    [
        ("const", "target: u32", "*const u32"),
        ("mut", "mut target: u32", "*mut u32"),
    ],
)
def test_raw_borrow_operators_parse_without_recovery(
    operator: str,
    parameter: str,
    return_type: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Lock disambiguation between a variable named raw and raw borrow operators."""
    content = (
        "pub fn borrow_named_raw(raw: String) -> &String {\n"
        "    &raw\n"
        "}\n"
        f"pub fn raw_pointer({parameter}) -> {return_type} {{\n"
        f"    &raw {operator} target\n"
        "}\n"
    )
    root = _root(content)
    assert root.has_error is False
    assert _syntax_error_nodes(root) == []
    assert _check(content) == ()
    assert "syntax warning" not in caplog.text


def test_recovered_syntax_error_still_skips_unused_rules(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Keep syntax recovery warnings and usage-rule skipping for genuinely broken files."""
    content = "pub fn read(raw: String) -> usize {\n    raw.len()\n}\nfn broken( {\n"
    root = _root(content)
    assert root.has_error is True
    assert _syntax_error_nodes(root) != []
    findings = _check(content)
    assert "syntax warning" in caplog.text
    assert "Parser rejected ERROR" in caplog.text
    assert not any(finding.rule.startswith("unused.") for finding in findings)
