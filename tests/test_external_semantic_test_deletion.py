"""Verify deletion gate baseline external semantics, session reuse and CLI modes."""

import subprocess
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from pluvy.analysis.context import TreeContext
from pluvy.analysis.session import AnalysisSession
from pluvy.cli import main
from pluvy.diagnostics import AnalysisError, ParseWarning, Report, SyntaxFailure
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    ExternalProfile,
    ExternalSemanticsOptions,
)
from pluvy.external_semantics.declarations import (
    TestAnnotation as _TestAnnotation,
)
from pluvy.external_semantics.selection import DeclarationKey
from pluvy.languages.java.external_test_syntax import JavaExternalTestSyntax
from pluvy.languages.java.plugin import JavaLanguage
from pluvy.languages.java.test_syntax import JavaTestSyntax
from pluvy.languages.python.external_test_syntax import PythonExternalTestSyntax
from pluvy.languages.python.plugin import PythonLanguage
from pluvy.languages.python.test_syntax import PythonTestSyntax
from pluvy.languages.rust.external_test_syntax import RustExternalTestSyntax
from pluvy.languages.rust.plugin import RustLanguage
from pluvy.languages.rust.test_syntax import RustTestSyntax
from pluvy.parsing.treesitter import TreeParser
from pluvy.plugins.builtins import builtin_registry
from pluvy.policy.models import Policy
from pluvy.semantics.testing.contracts import TestBinding as _TestBinding
from pluvy.semantics.testing.gate import TestDeletionGate as _TestDeletionGate
from pluvy.source import Language, Source

_ORIGIN = "external_semantics/custom.json"


class _RejectingParser:
    """Reject a tree with explicit parser evidence for SyntaxFailure paths."""

    def parse(self, source: Source, policy: Policy) -> TreeContext:
        raise SyntaxFailure(
            (
                ParseWarning(
                    path=source.path,
                    line=1,
                    column=1,
                    message=f"rejected under policy version {policy.version}",
                ),
            )
        )


@dataclass(frozen=True)
class _Bindings:
    """Resolve a test binding in unit probes without application composition."""

    bindings: dict[Language, _TestBinding]

    def binding_for(self, language: Language) -> _TestBinding | None:
        return self.bindings.get(language)

    def validate_external_semantics(self, policy: Policy) -> None: ...


class _GuardedBindings:
    """Record semantic validation calls and optionally reject with AnalysisError."""

    def __init__(self, failure: AnalysisError | None = None) -> None:
        self.failure = failure
        self.validated: list[Policy] = []

    def binding_for(self, language: Language) -> _TestBinding | None:
        return _bindings().binding_for(language)

    def validate_external_semantics(self, policy: Policy) -> None:
        self.validated.append(policy)
        if self.failure is not None:
            raise self.failure


def _configured(
    identifier: str,
    language: str,
    declarations: tuple[_TestAnnotation, ...],
) -> ConfiguredExternalProfile:
    return ConfiguredExternalProfile(
        profile=ExternalProfile(
            schema_version=1,
            id=identifier,
            languages=(language,),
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


def _key(identifier: str, index: int) -> DeclarationKey:
    return (_ORIGIN, identifier, index)


def _bindings() -> _Bindings:
    return _Bindings(
        {
            Language.JAVA: _TestBinding(
                JavaLanguage().parser,
                JavaTestSyntax(),
                JavaExternalTestSyntax(),
            ),
            Language.PYTHON: _TestBinding(
                PythonLanguage().parser,
                PythonTestSyntax(),
                PythonExternalTestSyntax(),
            ),
            Language.RUST: _TestBinding(
                RustLanguage().parser,
                RustTestSyntax(),
                RustExternalTestSyntax(),
            ),
        }
    )


@pytest.mark.parametrize(
    ("language", "filename", "content", "expected"),
    [
        pytest.param(
            Language.JAVA,
            "SampleTest.java",
            (
                b"class SampleTest {\n"
                b"  @Test\n"
                b"  void alpha() { Assertions.assertEquals(1, 1); }\n"
                b"  @Test\n"
                b"  void beta() { assert value == 1; }\n"
                b"}\n"
            ),
            "2 test declaration(s) and 2 assertion(s)",
            id="java-external-annotations",
        ),
        pytest.param(
            Language.RUST,
            "tests/sample.rs",
            (b"#[tokio::test]\nasync fn checks() { assert_eq!(1, 1); }\n"),
            "1 test declaration(s) and 1 assertion(s)",
            id="rust-external-attributes",
        ),
    ],
)
def test_independent_gate_attaches_external_semantics_to_baselines(
    language: Language,
    filename: str,
    content: bytes,
    expected: str,
) -> None:
    gate = _TestDeletionGate(_bindings())
    deleted = Source(filename, content, language)
    findings = gate.evaluate((deleted,), (), (), (), Policy())
    assert [
        (finding.path, finding.rule, finding.severity, finding.scope) for finding in findings
    ] == [(filename, "test.deletion", "error", "file")]
    assert expected in findings[0].message


@pytest.mark.parametrize(
    ("policy", "expected"),
    [
        pytest.param(
            Policy(),
            "1 test declaration(s) and 1 assertion(s)",
            id="default-profile",
        ),
        pytest.param(
            _policy(disable=("rust-test-attributes",)),
            "0 test declaration(s) and 0 assertion(s)",
            id="disabled-profile",
        ),
    ],
)
def test_rust_disabled_profile_does_not_count_cfg_attr_qualified_test_attribute(
    policy: Policy, expected: str
) -> None:
    gate = _TestDeletionGate(_bindings())
    deleted = Source(
        "tests/sample.rs",
        b"#[cfg_attr(test, crate::test)]\nasync fn checks() { assert_eq!(1, 1); }\n",
        Language.RUST,
    )
    findings = gate.evaluate((deleted,), (), (), (), policy)
    assert [
        (finding.path, finding.rule, finding.severity, finding.scope) for finding in findings
    ] == [("tests/sample.rs", "test.deletion", "error", "file")]
    assert expected in findings[0].message


def test_parenthesized_python_fixture_baseline_excludes_unchanged_declaration() -> None:
    gate = _TestDeletionGate(_bindings())
    body = (
        b"import pytest\n"
        b"\n"
        b"%s\n"
        b"def test_config():\n"
        b"    return {}\n"
        b"\n"
        b"def test_ready():\n"
        b"    assert value == 1\n"
    )
    baseline = Source("tests/test_sample.py", body % b"@(pytest.fixture)", Language.PYTHON)
    current = Source("tests/test_sample.py", body % b"@pytest.fixture", Language.PYTHON)
    findings = gate.evaluate((), (baseline,), (current,), ("tests/test_sample.py",), Policy())
    assert findings == ()


def _counted_parsers(
    monkeypatch: pytest.MonkeyPatch,
    calls: Counter[tuple[str, bytes]],
) -> None:
    original = TreeParser.parse

    def counting_parse(self: TreeParser, source: Source, policy: Policy) -> TreeContext:
        calls[source.path, source.content] += 1
        return original(self, source, policy)

    monkeypatch.setattr(TreeParser, "parse", counting_parse)


def test_injected_session_reuses_current_cache_and_records_baseline_liveness(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _configured("custom", "java", (_TestAnnotation(annotation="example.SpecTest"),))
    policy = _policy(profile)
    bindings = _bindings()
    binding = bindings.binding_for(Language.JAVA)
    assert binding is not None
    baseline_code = (
        "import example.SpecTest;\n"
        "class SampleTest {\n"
        "  @SpecTest\n"
        "  void checks() {\n"
        "    assert value(1) == 1;\n"
        "  }\n"
        "}\n"
    )
    current_code = (
        "import example.SpecTest;\n"
        "class SampleTest {\n"
        "  @SpecTest\n"
        "  void checks() {\n"
        "    assert value(2) == 2;\n"
        "  }\n"
        "}\n"
    )
    baseline = Source("SampleTest.java", baseline_code.encode(), Language.JAVA)
    current = Source("SampleTest.java", current_code.encode(), Language.JAVA)
    session = AnalysisSession(policy)
    baseline_context = session.context(baseline, binding.parser)
    current_context = session.context(current, binding.parser)
    assert baseline_context.source == baseline
    assert current_context.source == current
    calls: Counter[tuple[str, bytes]] = Counter()
    _counted_parsers(monkeypatch, calls)
    gate = _TestDeletionGate(bindings)
    findings = replace(gate, session=session).evaluate(
        (),
        (baseline,),
        (current,),
        ("SampleTest.java",),
        policy,
    )
    assert findings == ()
    assert calls[(baseline.path, baseline.content)] == 1
    assert calls[(current.path, current.content)] == 0
    assert session.external_semantic_usage.matched() == frozenset({_key("custom", 0)})


def test_injected_session_policy_mismatch_raises_analysis_error() -> None:
    policy = Policy()
    other_policy = Policy.model_validate_json(
        '{"checkers":{"test.deletion":{"removed_assertions":2}}}'
    )
    gate = _TestDeletionGate(_bindings(), session=AnalysisSession(policy))
    try:
        findings = gate.evaluate((), (), (), (), other_policy)
    except AnalysisError as error:
        assert "Analysis session policy does not match the deletion gate policy" in str(error)
    else:
        raise AssertionError(f"expected AnalysisError, got {findings!r}")


def test_rejecting_baseline_parser_does_not_emit_syntax_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gate = _TestDeletionGate(
        _Bindings(
            {
                Language.PYTHON: _TestBinding(
                    _RejectingParser(),
                    PythonTestSyntax(),
                )
            }
        )
    )
    deleted = Source(
        "test_sample.py",
        b"def test_alpha():\n    assert True\n",
        Language.PYTHON,
    )
    baseline = Source(
        "test_sample.py",
        b"def test_alpha():\n    assert True\n",
        Language.PYTHON,
    )
    current = Source(
        "test_sample.py",
        b"def test_alpha():\n    pass\n",
        Language.PYTHON,
    )
    policy = Policy()
    with caplog.at_level("WARNING"):
        deleted_findings = gate.evaluate((deleted,), (), (), (), policy)
        paired_findings = gate.evaluate(
            (),
            (baseline,),
            (current,),
            ("test_sample.py",),
            policy,
        )
    assert [finding.rule for finding in deleted_findings] == ["test.deletion"]
    assert "unavailable" in deleted_findings[0].message
    assert paired_findings == ()
    assert not any("rejected under policy" in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize("paired", [False, True], ids=["deleted", "paired"])
def test_external_semantic_failure_precedes_snapshot_parsing(
    monkeypatch: pytest.MonkeyPatch, paired: bool
) -> None:
    calls: Counter[tuple[str, bytes]] = Counter()
    _counted_parsers(monkeypatch, calls)
    failure = AnalysisError("external semantics rejected")
    gate = _TestDeletionGate(_GuardedBindings(failure=failure))
    deleted = Source("SampleTest.java", b"class SampleTest {}\n", Language.JAVA)
    baseline = Source("SampleTest.java", b"class SampleTest {}\n", Language.JAVA)
    current = Source("SampleTest.java", b"class SampleTest { int x; }\n", Language.JAVA)
    with pytest.raises(AnalysisError) as raised:
        if paired:
            findings = gate.evaluate((), (baseline,), (current,), ("SampleTest.java",), Policy())
        else:
            findings = gate.evaluate((deleted,), (), (), (), Policy())
        pytest.fail(f"expected AnalysisError, got {findings!r}")
    assert raised.value is failure
    assert calls == Counter()


def test_disabled_deletion_checker_still_validates_external_semantics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: Counter[tuple[str, bytes]] = Counter()
    _counted_parsers(monkeypatch, calls)
    failure = AnalysisError("external semantics rejected")
    bindings = _GuardedBindings(failure=failure)
    policy = Policy.model_validate_json('{"checkers":{"test.deletion":{"enabled":false}}}')
    gate = _TestDeletionGate(bindings)
    deleted = Source("test_sample.py", b"def test_alpha():\n    assert True\n", Language.PYTHON)
    with pytest.raises(AnalysisError) as raised:
        findings = gate.evaluate((deleted,), (), (), (), policy)
        pytest.fail(f"expected AnalysisError, got {findings!r}")
    assert raised.value is failure
    assert bindings.validated == [policy]
    assert calls == Counter()


def test_builtin_gate_rejects_unsupported_project_declaration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: Counter[tuple[str, bytes]] = Counter()
    _counted_parsers(monkeypatch, calls)
    profile = _configured("custom", "python", (_TestAnnotation(annotation="example.SpecTest"),))
    gate = _TestDeletionGate(builtin_registry())
    deleted = Source(
        "test_sample.py",
        b"def test_alpha():\n    assert True\n",
        Language.PYTHON,
    )
    with pytest.raises(AnalysisError) as raised:
        findings = gate.evaluate((deleted,), (), (), (), _policy(profile))
        pytest.fail(f"expected AnalysisError, got {findings!r}")
    assert str(raised.value) == (
        "External semantic capability failure (origin='external_semantics/custom.json', "
        "profile='custom', index=0, language='python', kind='test_annotation', "
        "variant='resolved'): unsupported declaration"
    )
    assert calls == Counter()


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(
        ("git", "-C", str(root), *arguments),
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize("mode", ["base", "staged"])
def test_base_and_staged_deletion_report_external_baseline_counts(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    mode: str,
) -> None:
    source = repository / "SpecTest.java"
    source.write_text(
        "class SpecTest {\n  @Test\n  void checks() {\n    assert value == 1;\n  }\n}\n"
    )
    _git(repository, "add", "-A")
    _git(repository, "commit", "-qm", "add java test")
    source.unlink()
    arguments = ["--root", str(repository), "--format", "json"]
    if mode == "staged":
        _git(repository, "add", "-A")
        arguments.append("--staged")
    else:
        arguments.extend(["--base", "HEAD"])
    assert main(arguments) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    findings = [finding for finding in report.findings if finding.rule == "test.deletion"]
    assert [(finding.path, finding.severity, finding.scope) for finding in findings] == [
        ("SpecTest.java", "error", "file")
    ]
    assert "1 test declaration(s)" in findings[0].message
    assert "1 assertion(s)" in findings[0].message
