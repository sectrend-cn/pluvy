"""Verify the deletion gate treats same-change declaration moves as moves."""

from collections import Counter
from pathlib import Path

import pytest
from test_deletion_gate import _TEST_BODY, _Bindings, _commit, _git, _report
from test_deletion_session_reuse import _counted_parsers

from pluvy.analysis.context import TreeContext
from pluvy.cli import main
from pluvy.diagnostics import AnalysisError, ParseWarning, SyntaxFailure
from pluvy.plugins.builtins import builtin_deletion_gate, tree_parser
from pluvy.policy.models import Policy
from pluvy.semantics.testing.contracts import TestBinding as _TestBinding
from pluvy.semantics.testing.gate import TestDeletionGate as _TestDeletionGate
from pluvy.source import Language, Source


def _test_source(*declarations: tuple[str, int]) -> str:
    blocks = [
        f"def {name}() -> None:\n"
        + "\n".join(f"    assert value({index}) == {index}" for index in range(1, count + 1))
        for name, count in declarations
    ]
    helper = "def value(item: int) -> int:\n    return item\n"
    return "\n\n".join(blocks + [helper]) + "\n"


_JS_NESTED_BASELINE = (
    'import {test} from "node:test"; import assert from "node:assert/strict";\n'
    'test("outer", async () => {\n'
    "  assert.equal(Math.abs(-10), 10);\n"
    '  await test("inner", () => {\n'
    "    assert.equal(Math.abs(-1), 1);\n"
    "    assert.equal(Math.abs(-2), 2);\n"
    "    assert.equal(Math.abs(-3), 3);\n"
    "    assert.equal(Math.abs(-4), 4);\n"
    "  });\n"
    "});\n"
)
_JS_IMPORTS = 'import {test} from "node:test"; import assert from "node:assert/strict";\n'
_JS_INNER_FILE = (
    _JS_IMPORTS + 'test("inner", () => {\n'
    "  assert.equal(Math.abs(-1), 1);\n"
    "  assert.equal(Math.abs(-2), 2);\n"
    "  assert.equal(Math.abs(-3), 3);\n"
    "  assert.equal(Math.abs(-4), 4);\n"
    "});\n"
)
_PYTHON_NESTED_BASELINE = (
    "def test_outer() -> None:\n"
    "    assert value(10) == 10\n"
    "    class Inner:\n"
    "        def test_inner(self) -> None:\n"
    "            assert value(1) == 1\n"
    "            assert value(2) == 2\n"
    "            assert value(3) == 3\n"
    "            assert value(4) == 4\n"
    "\n"
    "def value(item: int) -> int:\n"
    "    return item\n"
)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "gate@example.invalid")
    _git(tmp_path, "config", "user.name", "Gate Test")
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text("{}\n")
    (tmp_path / "app.py").write_text("def run() -> int:\n    return 1\n")
    (tmp_path / "test_sample.py").write_text(_TEST_BODY)
    _commit(tmp_path, "fixture")
    return tmp_path


class _PathParser:
    """Fail one path with scripted evidence and delegate every other parse."""

    def __init__(self, path: str, failure: AnalysisError | RuntimeError) -> None:
        self._path = path
        self._failure = failure
        self._parser = tree_parser(Language.PYTHON)

    def parse(self, source: Source, policy: Policy) -> TreeContext:
        if source.path == self._path:
            raise self._failure
        return self._parser.parse(source, policy)


def _python_gate(parser: _PathParser) -> _TestDeletionGate:
    binding = builtin_deletion_gate().bindings.binding_for(Language.PYTHON)
    assert binding is not None
    return _TestDeletionGate(_Bindings({Language.PYTHON: _TestBinding(parser, binding.syntax)}))


def test_moved_declarations_split_across_new_files_are_not_reported(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    baseline = _test_source(
        ("test_alpha", 2),
        ("test_beta", 2),
        ("test_gamma", 2),
        ("test_delta", 2),
        ("test_epsilon", 2),
    )
    (repository / "test_sample.py").write_text(baseline)
    _commit(repository, "large baseline")
    (repository / "test_sample.py").write_text(_test_source(("test_alpha", 2)))
    (repository / "test_first.py").write_text(_test_source(("test_beta", 2), ("test_gamma", 2)))
    (repository / "test_second.py").write_text(_test_source(("test_delta", 2), ("test_epsilon", 2)))
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 0
    assert _report(capsys).findings == ()


def test_name_in_unchanged_test_file_does_not_excuse_removal(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "test_sample.py").write_text(_test_source(("test_alpha", 1), ("test_beta", 1)))
    (repository / "test_unchanged.py").write_text(_test_source(("test_beta", 1)))
    _commit(repository, "baseline")
    (repository / "test_sample.py").write_text(_test_source(("test_alpha", 1)))
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 1
    findings = _report(capsys).findings
    assert [(finding.path, finding.rule) for finding in findings] == [
        ("test_sample.py", "test.deletion")
    ]
    assert "'test_beta'" in findings[0].message


def test_name_in_changed_non_test_file_does_not_excuse_removal(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "test_sample.py").write_text(_test_source(("test_alpha", 1), ("test_beta", 1)))
    _commit(repository, "baseline")
    (repository / "test_sample.py").write_text(_test_source(("test_alpha", 1)))
    (repository / "app.py").write_text(
        "def run() -> int:\n    return 1\n\ndef test_beta() -> None:\n    assert 1 < 2\n"
    )
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 1
    findings = [finding for finding in _report(capsys).findings if finding.rule == "test.deletion"]
    assert [(finding.path, finding.rule) for finding in findings] == [
        ("test_sample.py", "test.deletion")
    ]
    assert "'test_beta'" in findings[0].message


@pytest.mark.parametrize(("adds_declaration", "reported"), [(False, True), (True, False)])
def test_destination_existing_name_needs_net_new_arrival(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    adds_declaration: bool,
    reported: bool,
) -> None:
    (repository / "test_source.py").write_text(_test_source(("test_alpha", 1), ("test_beta", 1)))
    (repository / "test_dest.py").write_text(_test_source(("test_beta", 1)))
    _commit(repository, "baseline")
    (repository / "test_source.py").write_text(_test_source(("test_alpha", 1)))
    if adds_declaration:
        destination = _test_source(("test_beta", 1), ("test_beta", 1))
    else:
        destination = _test_source(("test_beta", 1)) + "\n"
    (repository / "test_dest.py").write_text(destination)
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == int(reported)
    report = _report(capsys)
    deletion = [finding for finding in report.findings if finding.rule == "test.deletion"]
    assert [finding.path for finding in deletion] == (["test_source.py"] if reported else [])
    if reported:
        assert "'test_beta'" in deletion[0].message
    else:
        assert report.findings == ()


def test_deleted_file_still_reported_when_name_reappears(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "test_sample.py").unlink()
    (repository / "test_new.py").write_text(_TEST_BODY)
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 1
    report = _report(capsys)
    assert [(finding.path, finding.rule, finding.severity) for finding in report.findings] == [
        ("test_sample.py", "test.deletion", "error")
    ]
    assert "Deleted test file" in report.findings[0].message


def test_duplicate_baseline_name_consumes_only_one_net_arrival() -> None:
    gate = builtin_deletion_gate()
    baseline = Source(
        "test_dup.py",
        (
            b"def test_dup() -> None:\n"
            b"    assert value(1) == 1\n"
            b"    assert value(2) == 2\n"
            b"    assert value(3) == 3\n"
            b"    assert value(4) == 4\n"
            b"    assert value(5) == 5\n\n"
            b"def test_dup() -> None:\n    assert value(1) == 1\n\n"
            b"def value(item: int) -> int:\n    return item\n"
        ),
        Language.PYTHON,
    )
    current = Source(
        "test_dup.py",
        b"def value(item: int) -> int:\n    return item\n",
        Language.PYTHON,
    )
    destination = Source(
        "test_new.py",
        b"def test_dup() -> None:\n    assert value(1) == 1\n",
        Language.PYTHON,
    )
    findings = gate.evaluate(
        (),
        (baseline,),
        (current, destination),
        ("test_dup.py", "test_new.py"),
        Policy(),
    )
    assert [(finding.path, finding.rule) for finding in findings] == [
        ("test_dup.py", "test.deletion")
    ]
    assert "'test_dup'" in findings[0].message
    assert "Assertion count fell by 5" in findings[0].message


def test_single_arrival_is_allocated_to_one_source() -> None:
    gate = builtin_deletion_gate()
    baseline_a = Source(
        "test_a.py",
        b"def test_shared() -> None:\n    assert 1 < 2\n",
        Language.PYTHON,
    )
    baseline_b = Source(
        "test_b.py",
        b"def test_shared() -> None:\n    assert 2 < 3\n",
        Language.PYTHON,
    )
    after_a = Source("test_a.py", b"value = 1\n", Language.PYTHON)
    after_b = Source("test_b.py", b"value = 2\n", Language.PYTHON)
    destination = Source(
        "test_new.py",
        b"def test_shared() -> None:\n    assert 1 < 2\n",
        Language.PYTHON,
    )
    findings = gate.evaluate(
        (),
        (baseline_b, baseline_a),
        (after_a, after_b, destination),
        ("test_a.py", "test_b.py", "test_new.py"),
        Policy(),
    )
    assert [(finding.path, finding.rule) for finding in findings] == [
        ("test_b.py", "test.deletion")
    ]
    assert "'test_shared'" in findings[0].message


def test_partial_move_hides_moved_name_but_reports_surviving_erosion(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "test_sample.py").write_text(_test_source(("test_alpha", 5), ("test_beta", 1)))
    _commit(repository, "baseline")
    (repository / "test_sample.py").write_text(_test_source(("test_alpha", 1)))
    (repository / "test_new.py").write_text(_test_source(("test_beta", 1)))
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 1
    findings = [finding for finding in _report(capsys).findings if finding.rule == "test.deletion"]
    assert [finding.path for finding in findings] == ["test_sample.py"]
    message = findings[0].message
    assert "Assertion count fell by 4" in message
    assert "'test_beta'" not in message
    assert "Removed test declarations" not in message


def test_new_destination_syntax_failure_contributes_no_arrival() -> None:
    parser = _PathParser(
        "test_new.py",
        SyntaxFailure((ParseWarning(path="test_new.py", line=1, column=1, message="rejected"),)),
    )
    gate = _python_gate(parser)
    baseline = Source(
        "test_sample.py",
        _test_source(("test_alpha", 1), ("test_beta", 1)).encode(),
        Language.PYTHON,
    )
    current = Source(
        "test_sample.py",
        _test_source(("test_alpha", 1)).encode(),
        Language.PYTHON,
    )
    destination = Source(
        "test_new.py",
        _test_source(("test_beta", 1)).encode(),
        Language.PYTHON,
    )
    findings = gate.evaluate(
        (),
        (baseline,),
        (current, destination),
        ("test_sample.py", "test_new.py"),
        Policy(),
    )
    assert [(finding.path, finding.rule) for finding in findings] == [
        ("test_sample.py", "test.deletion")
    ]
    assert "'test_beta'" in findings[0].message


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (AnalysisError("analysis stopped"), "analysis stopped"),
        (RuntimeError("parser exploded"), "test_new.py: parser exploded"),
    ],
)
def test_new_destination_errors_propagate(
    failure: AnalysisError | RuntimeError, message: str
) -> None:
    gate = _python_gate(_PathParser("test_new.py", failure))
    baseline = Source(
        "test_sample.py",
        _test_source(("test_alpha", 1), ("test_beta", 1)).encode(),
        Language.PYTHON,
    )
    current = Source(
        "test_sample.py",
        _test_source(("test_alpha", 1)).encode(),
        Language.PYTHON,
    )
    destination = Source(
        "test_new.py",
        _test_source(("test_beta", 1)).encode(),
        Language.PYTHON,
    )
    with pytest.raises(AnalysisError, match=message):
        assert not gate.evaluate(
            (),
            (baseline,),
            (current, destination),
            ("test_sample.py", "test_new.py"),
            Policy(),
        )


def test_cli_caches_new_destination_and_parses_each_snapshot_once(
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    baseline = _TEST_BODY.encode()
    current = b"def test_alpha() -> None:\n    assert value(1) == 1\n"
    destination = b"def test_beta() -> None:\n    assert value(2) == 2\n"
    (repository / "test_sample.py").write_bytes(current)
    (repository / "test_moved.py").write_bytes(destination)
    calls: Counter[tuple[str, bytes]] = Counter()
    _counted_parsers(monkeypatch, calls)
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 0
    assert _report(capsys).findings == ()
    assert calls[("test_sample.py", current)] == 1
    assert calls[("test_sample.py", baseline)] == 1
    assert calls[("test_moved.py", destination)] == 1


def test_gate_without_session_parses_each_snapshot_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = Policy()
    gate = builtin_deletion_gate()
    baseline_bytes = _TEST_BODY.encode()
    current_bytes = b"def test_alpha() -> None:\n    assert value(1) == 1\n"
    destination_bytes = b"def test_beta() -> None:\n    assert value(2) == 2\n"
    baseline = Source("test_sample.py", baseline_bytes, Language.PYTHON)
    current = Source("test_sample.py", current_bytes, Language.PYTHON)
    destination = Source("test_moved.py", destination_bytes, Language.PYTHON)
    calls: Counter[tuple[str, bytes]] = Counter()
    _counted_parsers(monkeypatch, calls)
    findings = gate.evaluate(
        (),
        (baseline,),
        (current, destination),
        ("test_sample.py", "test_moved.py"),
        policy,
    )
    assert findings == ()
    assert calls[("test_sample.py", baseline_bytes)] == 1
    assert calls[("test_sample.py", current_bytes)] == 1
    assert calls[("test_moved.py", destination_bytes)] == 1


def test_nested_declaration_move_excludes_shared_assertion_sites(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "a.test.mjs").write_text(_JS_NESTED_BASELINE)
    _commit(repository, "nested baseline")
    (repository / "a.test.mjs").write_text(
        _JS_IMPORTS + 'test("outer", async () => {\n  assert.equal(Math.abs(-10), 10);\n});\n'
    )
    (repository / "b.test.mjs").write_text(_JS_INNER_FILE)
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 0
    assert _report(capsys).findings == ()


def test_nested_declaration_and_parent_move_together(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "a.test.mjs").write_text(_JS_NESTED_BASELINE)
    _commit(repository, "nested baseline")
    (repository / "a.test.mjs").write_text("export const retained = 1;\n")
    (repository / "b.test.mjs").write_text(_JS_NESTED_BASELINE)
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 0
    assert _report(capsys).findings == ()


def test_nested_move_preserves_surviving_declaration_erosion(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "a.test.mjs").write_text(
        _JS_IMPORTS + 'test("outer", async () => {\n'
        "  assert.equal(Math.abs(-10), 10);\n"
        "  assert.equal(Math.abs(-20), 20);\n"
        "  assert.equal(Math.abs(-30), 30);\n"
        "  assert.equal(Math.abs(-40), 40);\n"
        "  assert.equal(Math.abs(-50), 50);\n"
        '  await test("inner", () => {\n'
        "    assert.equal(Math.abs(-1), 1);\n"
        "    assert.equal(Math.abs(-2), 2);\n"
        "    assert.equal(Math.abs(-3), 3);\n"
        "    assert.equal(Math.abs(-4), 4);\n"
        "  });\n"
        "});\n"
    )
    _commit(repository, "eroding nested baseline")
    (repository / "a.test.mjs").write_text(
        _JS_IMPORTS + 'test("outer", async () => {\n  assert.equal(Math.abs(-10), 10);\n});\n'
    )
    (repository / "b.test.mjs").write_text(_JS_INNER_FILE)
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 1
    findings = _report(capsys).findings
    assert [(finding.path, finding.rule) for finding in findings] == [
        ("a.test.mjs", "test.deletion")
    ]
    message = findings[0].message
    assert "Assertion count fell by 4" in message
    assert "Removed test declarations" not in message
    assert "inner" not in message


def test_python_local_class_test_move_excludes_shared_assertion_sites(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "test_nested.py").write_text(_PYTHON_NESTED_BASELINE)
    _commit(repository, "python nested baseline")
    (repository / "test_nested.py").write_text(
        "def test_outer() -> None:\n"
        "    assert value(10) == 10\n"
        "\n"
        "def value(item: int) -> int:\n"
        "    return item\n"
    )
    (repository / "test_moved_nested.py").write_text(
        "def test_inner() -> None:\n"
        "    assert value(1) == 1\n"
        "    assert value(2) == 2\n"
        "    assert value(3) == 3\n"
        "    assert value(4) == 4\n"
        "\n"
        "def value(item: int) -> int:\n"
        "    return item\n"
    )
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 0
    assert _report(capsys).findings == ()
