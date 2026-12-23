"""Verify the deletion gate reuses the CLI analysis session parse cache."""

import subprocess
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from pluvy.analysis.context import TreeContext
from pluvy.analysis.session import AnalysisSession
from pluvy.cli import main
from pluvy.diagnostics import Report
from pluvy.parsing.treesitter import TreeParser
from pluvy.plugins.builtins import builtin_deletion_gate, builtin_registry
from pluvy.policy.models import Policy
from pluvy.source import Language, Source

_BASELINE_SAMPLE = (
    b"def test_alpha() -> None:\n"
    b"    assert value(1) == 1\n"
    b"\n"
    b"def test_beta() -> None:\n"
    b"    assert value(2) == 2\n"
)
_CURRENT_SAMPLE = b"def test_alpha() -> None:\n    assert value(1) == 1\n"
_BASELINE_OTHER = (
    b"def test_gamma() -> None:\n    assert 1 < 2\n\ndef test_delta() -> None:\n    assert 2 < 3\n"
)
_CURRENT_OTHER = b"def test_gamma() -> None:\n    assert 1 < 2\n"
_BASELINE_APP = b"def value(item: int) -> int:\n    return item\n"
_CURRENT_APP = b"def value(item: int) -> int:\n    return item + 1\n"


def _run_git(root: Path, *arguments: str) -> None:
    result = subprocess.run(("git", "-C", str(root), *arguments), capture_output=True, check=False)
    assert result.returncode == 0, result.stderr


def _deletion_repository(root: Path, mode: str) -> None:
    _run_git(root, "init", "-q")
    _run_git(root, "config", "user.name", "Gate Test")
    _run_git(root, "config", "user.email", "gate@example.invalid")
    (root / ".pluvy").mkdir()
    (root / ".pluvy/pluvy.json").write_text("{}\n")
    (root / "app.py").write_bytes(_BASELINE_APP)
    (root / "test_sample.py").write_bytes(_BASELINE_SAMPLE)
    (root / "test_other.py").write_bytes(_BASELINE_OTHER)
    _run_git(root, "add", "-A")
    _run_git(root, "commit", "-qm", "baseline")
    (root / "app.py").write_bytes(_CURRENT_APP)
    (root / "test_sample.py").write_bytes(_CURRENT_SAMPLE)
    (root / "test_other.py").write_bytes(_CURRENT_OTHER)
    if mode == "staged":
        _run_git(root, "add", "-A")


def _counted_parsers(monkeypatch: pytest.MonkeyPatch, calls: Counter[tuple[str, bytes]]) -> None:
    original = TreeParser.parse

    def counting_parse(self: TreeParser, source: Source, policy: Policy) -> TreeContext:
        calls[source.path, source.content] += 1
        return original(self, source, policy)

    monkeypatch.setattr(TreeParser, "parse", counting_parse)


@pytest.mark.parametrize("mode", ["staged", "base"])
def test_cli_parses_each_changed_source_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mode: str,
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _deletion_repository(root, mode)
    calls: Counter[tuple[str, bytes]] = Counter()
    _counted_parsers(monkeypatch, calls)
    arguments = ["--root", str(root), "--format", "json"]
    if mode == "staged":
        arguments.append("--staged")
    else:
        arguments.extend(["--base", "HEAD"])
    assert main(arguments) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert any(finding.rule == "test.deletion" for finding in report.findings)
    assert calls[("test_sample.py", _CURRENT_SAMPLE)] == 1
    assert calls[("test_sample.py", _BASELINE_SAMPLE)] == 1
    assert calls[("test_other.py", _CURRENT_OTHER)] == 1
    assert calls[("test_other.py", _BASELINE_OTHER)] == 1
    assert calls[("app.py", _CURRENT_APP)] == 1


def test_analyze_sources_without_session_keeps_findings() -> None:
    policy = Policy()
    source = Source("app.py", b"value: object = 1\n", Language.PYTHON)
    findings = builtin_registry().analyze_sources((source,), policy)
    assert [(finding.path, finding.rule) for finding in findings] == [("app.py", "type.annotation")]


def test_analyze_sources_reuses_provided_session() -> None:
    policy = Policy()
    source = Source("app.py", b"value: object = 1\n", Language.PYTHON)
    session = AnalysisSession(policy)
    findings = builtin_registry().analyze_sources((source,), policy, (), session)
    assert [(finding.path, finding.rule) for finding in findings] == [("app.py", "type.annotation")]
    assert any(key[0] == source for key in session._contexts)


def test_gate_without_session_parses_current_and_baseline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = Policy()
    gate = builtin_deletion_gate()
    baseline = Source("test_sample.py", _BASELINE_SAMPLE, Language.PYTHON)
    current = Source("test_sample.py", _CURRENT_SAMPLE, Language.PYTHON)
    calls: Counter[tuple[str, bytes]] = Counter()
    _counted_parsers(monkeypatch, calls)
    findings = gate.evaluate((), (baseline,), (current,), ("test_sample.py",), policy)
    assert [finding.rule for finding in findings] == ["test.deletion"]
    assert calls[("test_sample.py", _CURRENT_SAMPLE)] == 1
    assert calls[("test_sample.py", _BASELINE_SAMPLE)] == 1


def test_gate_reuses_session_context_without_reparsing_current(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = Policy()
    gate = builtin_deletion_gate()
    binding = gate.bindings.binding_for(Language.PYTHON)
    assert binding is not None
    baseline = Source("test_sample.py", _BASELINE_SAMPLE, Language.PYTHON)
    current = Source("test_sample.py", _CURRENT_SAMPLE, Language.PYTHON)
    session = AnalysisSession(policy)
    context = session.context(current, binding.parser)
    assert context.source == current
    calls: Counter[tuple[str, bytes]] = Counter()
    _counted_parsers(monkeypatch, calls)
    findings = replace(gate, session=session).evaluate(
        (), (baseline,), (current,), ("test_sample.py",), policy
    )
    assert [finding.rule for finding in findings] == ["test.deletion"]
    assert calls[("test_sample.py", _CURRENT_SAMPLE)] == 0
    assert calls[("test_sample.py", _BASELINE_SAMPLE)] == 1
