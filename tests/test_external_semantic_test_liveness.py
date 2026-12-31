"""Verify precise liveness timing and warning behavior for test framework declarations."""

import subprocess
from pathlib import Path

import pytest

from pluvy.analysis.session import AnalysisSession
from pluvy.cli import main
from pluvy.diagnostics import Finding, Report
from pluvy.external_semantics.declarations import (
    AssertionApi,
    ConfiguredExternalProfile,
    ExpectationApi,
    ExternalDeclaration,
    ExternalProfile,
    ExternalSemanticsOptions,
    RaisesApi,
)
from pluvy.external_semantics.declarations import (
    TestAnnotation as _TestAnnotation,
)
from pluvy.external_semantics.declarations import (
    TestAttribute as _TestAttribute,
)
from pluvy.external_semantics.declarations import (
    TestCallDeclaration as _TestCallDeclaration,
)
from pluvy.external_semantics.declarations import (
    TestDecoratorExclusion as _TestDecoratorExclusion,
)
from pluvy.external_semantics.selection import DeclarationKey
from pluvy.plugins.builtins import builtin_languages, builtin_registry
from pluvy.plugins.test_bindings import builtin_test_bindings
from pluvy.policy.models import Policy
from pluvy.policy.validation import external_semantics_warnings
from pluvy.source import Language, Source

_ORIGIN = "external_semantics/custom.json"
_DISK_ORIGIN = ".pluvy/external_semantics/custom.json"
_BINDINGS = builtin_test_bindings(builtin_languages())


def _configured(
    identifier: str,
    language: str,
    declarations: tuple[ExternalDeclaration, ...],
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


def _run(
    filename: str,
    language: Language,
    code: str,
    policy: Policy,
) -> tuple[tuple[Finding, ...], frozenset[DeclarationKey]]:
    source = Source(filename, code.encode(), language)
    session = AnalysisSession(policy)
    findings = builtin_registry().analyze_sources((source,), policy, session=session)
    return findings, session.external_semantic_usage.matched()


def _declarations(
    filename: str,
    language: Language,
    code: str,
    policy: Policy,
) -> tuple[str, ...]:
    binding = _BINDINGS[language]
    source = Source(filename, code.encode(), language)
    context = AnalysisSession(policy).context(source, binding.parser)
    evidence = binding.evidence()
    declarations = evidence.declarations(context, evidence.core.declarations(context.root))
    return tuple(declaration.name for declaration in declarations)


def _assertion_kinds(
    filename: str,
    language: Language,
    code: str,
    policy: Policy,
) -> tuple[str, ...]:
    binding = _BINDINGS[language]
    source = Source(filename, code.encode(), language)
    context = AnalysisSession(policy).context(source, binding.parser)
    evidence = binding.evidence()
    declarations = evidence.declarations(context, evidence.core.declarations(context.root))
    return tuple(
        assertion.kind
        for declaration in declarations
        for assertion in evidence.assertions(context, declaration)
    )


def _test_rules(findings: tuple[Finding, ...]) -> tuple[str, ...]:
    return tuple(finding.rule for finding in findings if finding.rule.startswith("test."))


def _assert_unmatched(policy: Policy, matched: frozenset[DeclarationKey]) -> None:
    assert matched == frozenset()
    warnings = external_semantics_warnings(policy, matched)
    assert [
        (warning.rule, warning.path, warning.line, warning.severity) for warning in warnings
    ] == [("policy.external_semantics", _ORIGIN, 1, "warning")]


def test_test_annotation_liveness_records_only_declared_method_annotations() -> None:
    profile = _configured(
        "custom-annotation",
        "java",
        (_TestAnnotation(annotation="example.SpecTest"),),
    )
    policy = _policy(profile)
    hit = "import example.SpecTest;\nclass SampleTest {\n    @SpecTest\n    void checks() {}\n}\n"
    findings, matched = _run("SampleTest.java", Language.JAVA, hit, policy)
    assert _test_rules(findings) == ("test.vacuous",)
    assert matched == frozenset({_key("custom-annotation", 0)})
    assert external_semantics_warnings(policy, matched) == ()
    for negative in (
        "import example.SpecTest;\nclass SampleTest {}\n",
        "class SampleTest {\n    @SpecTest\n    void checks() {}\n}\n",
        "import example.SpecTest;\nclass SampleTest {\n    @SpecTest\n    int value = 1;\n}\n",
    ):
        negative_findings, negative_matched = _run(
            "SampleTest.java", Language.JAVA, negative, policy
        )
        assert _test_rules(negative_findings) == ()
        _assert_unmatched(policy, negative_matched)


def test_test_decorator_exclusion_liveness_requires_an_excluded_test() -> None:
    profile = _configured(
        "custom-decorator",
        "python",
        (_TestDecoratorExclusion(decorator="custom.fixture"),),
    )
    policy = _policy(profile, disable=("pytest",))
    hit = (
        "@custom.fixture\n"
        "def test_config():\n"
        "    return {}\n\n"
        "def test_ready():\n"
        "    assert value == 1\n"
    )
    findings, matched = _run("tests/test_sample.py", Language.PYTHON, hit, policy)
    assert _test_rules(findings) == ()
    assert _declarations("tests/test_sample.py", Language.PYTHON, hit, policy) == ("test_ready",)
    assert matched == frozenset({_key("custom-decorator", 0)})
    assert external_semantics_warnings(policy, matched) == ()
    for negative in (
        "@custom.fixture\ndef helper():\n    return {}\n",
        "@custom.wrap\ndef test_config():\n    assert value == 1\n",
    ):
        negative_findings, negative_matched = _run(
            "tests/test_sample.py", Language.PYTHON, negative, policy
        )
        assert _test_rules(negative_findings) == ()
        _assert_unmatched(policy, negative_matched)


@pytest.mark.parametrize(
    "decorator",
    [
        pytest.param("@(custom.fixture)", id="parenthesized"),
        pytest.param("@(custom.fixture())", id="parenthesized-call"),
        pytest.param("@(custom.fixture)()", id="call-of-parenthesized"),
        pytest.param("@((custom.fixture)())", id="parenthesized-call-of-parenthesized"),
        pytest.param("@( # note\n custom.fixture)", id="parenthesized-comment"),
        pytest.param("@ # note\ncustom.fixture", id="decorator-comment"),
    ],
)
def test_parenthesized_python_decorator_exclusion_records_liveness(decorator: str) -> None:
    profile = _configured(
        "custom-decorator",
        "python",
        (_TestDecoratorExclusion(decorator="custom.fixture"),),
    )
    policy = _policy(profile, disable=("pytest",))
    hit = (
        f"{decorator}\n"
        "def test_config():\n"
        "    return {}\n\n"
        "def test_ready():\n"
        "    assert value == 1\n"
    )
    findings, matched = _run("tests/test_sample.py", Language.PYTHON, hit, policy)
    assert _test_rules(findings) == ()
    assert _declarations("tests/test_sample.py", Language.PYTHON, hit, policy) == ("test_ready",)
    assert matched == frozenset({_key("custom-decorator", 0)})
    assert external_semantics_warnings(policy, matched) == ()


def test_test_call_declaration_liveness_requires_a_callback_declaration() -> None:
    profile = _configured(
        "custom-call",
        "javascript",
        (_TestCallDeclaration(call="scenario"),),
    )
    policy = _policy(profile)
    hit = 'scenario("works", () => {\n  expect(value).toBe(1);\n});\n'
    findings, matched = _run("sample.test.js", Language.JAVASCRIPT, hit, policy)
    assert _test_rules(findings) == ()
    assert _declarations("sample.test.js", Language.JAVASCRIPT, hit, policy) == ("works",)
    assert matched == frozenset({_key("custom-call", 0)})
    assert external_semantics_warnings(policy, matched) == ()
    for negative in (
        'scenario("works");\n',
        'scenario("works", handler);\n',
        'obj.scenario("works", () => {});\n',
        'other("works", () => {});\n',
    ):
        negative_findings, negative_matched = _run(
            "sample.test.js", Language.JAVASCRIPT, negative, policy
        )
        assert _test_rules(negative_findings) == ()
        assert _declarations("sample.test.js", Language.JAVASCRIPT, negative, policy) == ()
        _assert_unmatched(policy, negative_matched)


@pytest.mark.parametrize(
    "attribute",
    [
        "#[tokio::test]",
        "#[tokio /* c */ :: test]",
        "#[cfg_attr(test, tokio :: test)]",
    ],
)
def test_test_attribute_liveness_requires_external_declaration(attribute: str) -> None:
    profile = _configured(
        "custom-attribute",
        "rust",
        (_TestAttribute(path="test", evidence="suffix"),),
    )
    policy = _policy(profile, disable=("rust-test-attributes",))
    code = (
        f"{attribute}\n"
        "async fn checks() {\n"
        "    assert!(ready());\n"
        "}\n"
        "fn ready() -> bool {\n"
        "    true\n"
        "}\n"
    )
    findings, matched = _run("tests/sample.rs", Language.RUST, code, policy)
    assert _test_rules(findings) == ()
    assert _declarations("tests/sample.rs", Language.RUST, code, policy) == ("checks",)
    assert matched == frozenset({_key("custom-attribute", 0)})
    assert external_semantics_warnings(policy, matched) == ()


def test_bare_rust_test_attribute_does_not_trigger_suffix_liveness() -> None:
    profile = _configured(
        "custom-attribute",
        "rust",
        (_TestAttribute(path="test", evidence="suffix"),),
    )
    policy = _policy(profile, disable=("rust-test-attributes",))
    bare = "#[test]\nfn checks() {\n    assert!(ready());\n}\nfn ready() -> bool {\n    true\n}\n"
    findings, matched = _run("tests/sample.rs", Language.RUST, bare, policy)
    assert _test_rules(findings) == ()
    assert _declarations("tests/sample.rs", Language.RUST, bare, policy) == ("checks",)
    _assert_unmatched(policy, matched)
    unrelated = "#[allow(unused)]\nfn checks() {}\n"
    unrelated_findings, unrelated_matched = _run(
        "tests/sample.rs", Language.RUST, unrelated, policy
    )
    assert _test_rules(unrelated_findings) == ()
    assert _declarations("tests/sample.rs", Language.RUST, unrelated, policy) == ()
    _assert_unmatched(policy, unrelated_matched)


def test_rust_dual_cfg_attr_records_external_liveness_once() -> None:
    profile = _configured(
        "custom-dual-attribute",
        "rust",
        (
            _TestAttribute(path="wasm_bindgen_test::wasm_bindgen_test", evidence="path"),
            _TestAttribute(path="wasm_bindgen_test", evidence="suffix"),
        ),
    )
    policy = _policy(profile, disable=("rust-test-attributes",))
    code = (
        '#[cfg_attr(target_arch = "wasm32", wasm_bindgen_test::wasm_bindgen_test)]\n'
        '#[cfg_attr(not(target_arch = "wasm32"), test)]\n'
        "fn checks() {\n"
        "    assert!(ready());\n"
        "}\n\n"
        "fn ready() -> bool {\n"
        "    true\n"
        "}\n"
    )
    findings, matched = _run("tests/sample.rs", Language.RUST, code, policy)
    assert _test_rules(findings) == ()
    assert _declarations("tests/sample.rs", Language.RUST, code, policy) == ("checks",)
    assert _assertion_kinds("tests/sample.rs", Language.RUST, code, policy) == ("assertion",)
    assert matched == frozenset(
        {
            _key("custom-dual-attribute", 0),
            _key("custom-dual-attribute", 1),
        }
    )
    assert external_semantics_warnings(policy, matched) == ()


_ASSERTION_API_NEGATIVES = (
    "import pkg.Assertions;\n"
    "class SampleTest {\n"
    "  @Test\n"
    "  void checks() {\n"
    "    assert actual == 1;\n"
    "  }\n"
    "}\n",
    "import pkg.Assertions;\n"
    "class SampleTest {\n"
    "  @Test\n"
    "  void checks() {\n"
    "    Assertions.assertEquals(actual, actual);\n"
    "  }\n"
    "}\n",
    "import pkg.Assertions;\n"
    "class SampleTest {\n"
    "  @Test\n"
    "  void checks() {\n"
    '    Other.assertEquals(actual, actual, "same");\n'
    "  }\n"
    "}\n",
    "import pkg.Assertions;\n"
    "class SampleTest {\n"
    "  void checks() {\n"
    '    Assertions.assertEquals(actual, actual, "same");\n'
    "  }\n"
    "}\n",
)


def test_assertion_api_liveness_requires_resolved_three_argument_call() -> None:
    profile = _configured(
        "custom-assertion",
        "java",
        (AssertionApi(owner="pkg.Assertions", message_position="last"),),
    )
    policy = _policy(profile)
    hit = (
        "import pkg.Assertions;\n"
        "class SampleTest {\n"
        "  @Test\n"
        "  void checks() {\n"
        '    Assertions.assertEquals(actual, actual, "same");\n'
        "  }\n"
        "}\n"
    )
    findings, matched = _run("SampleTest.java", Language.JAVA, hit, policy)
    assert _test_rules(findings) == ("test.tautology",)
    assert matched == frozenset({_key("custom-assertion", 0)})
    assert external_semantics_warnings(policy, matched) == ()
    for negative in _ASSERTION_API_NEGATIVES:
        negative_findings, negative_matched = _run(
            "SampleTest.java", Language.JAVA, negative, policy
        )
        assert "test.vacuous" not in _test_rules(negative_findings)
        _assert_unmatched(policy, negative_matched)


def test_raises_api_liveness_requires_generated_raises_assertion() -> None:
    profile = _configured(
        "custom-raises",
        "python",
        (RaisesApi(call="pkg.raises"),),
    )
    policy = _policy(profile, disable=("pytest",))
    hit = "def test_failure():\n    with pkg.raises(ValueError):\n        fail()\n"
    findings, matched = _run("tests/test_sample.py", Language.PYTHON, hit, policy)
    assert _test_rules(findings) == ()
    assert _assertion_kinds("tests/test_sample.py", Language.PYTHON, hit, policy) == ("raises",)
    assert matched == frozenset({_key("custom-raises", 0)})
    assert external_semantics_warnings(policy, matched) == ()
    for negative in (
        "import pkg\npkg.raises(ValueError)\n",
        "def test_other():\n    pkg.warns(ValueError)\n",
    ):
        negative_findings, negative_matched = _run(
            "tests/test_sample.py", Language.PYTHON, negative, policy
        )
        assert _test_rules(negative_findings) == ()
        assert _assertion_kinds("tests/test_sample.py", Language.PYTHON, negative, policy) == ()
        _assert_unmatched(policy, negative_matched)


def test_expectation_api_liveness_requires_declared_matcher_on_factory_chain() -> None:
    profile = _configured(
        "custom-expectation",
        "javascript",
        (
            ExpectationApi(
                factory="expectCustom",
                equality_matchers=("toBe",),
                always_true_matchers=("toBeTruthy",),
                negated_throw_matchers=("toThrow",),
                snapshot_matchers=("toMatchSnapshot",),
            ),
        ),
    )
    policy = _policy(profile)
    hit = 'it("x", () => {\n  expectCustom(value).toBe(value);\n});\n'
    findings, matched = _run("sample.test.js", Language.JAVASCRIPT, hit, policy)
    assert _test_rules(findings) == ("test.tautology",)
    assert _assertion_kinds("sample.test.js", Language.JAVASCRIPT, hit, policy) == ("matcher",)
    assert matched == frozenset({_key("custom-expectation", 0)})
    assert external_semantics_warnings(policy, matched) == ()
    undeclared = 'it("x", () => {\n  expectCustom(value).toContain(1);\n});\n'
    undeclared_findings, undeclared_matched = _run(
        "sample.test.js", Language.JAVASCRIPT, undeclared, policy
    )
    assert _test_rules(undeclared_findings) == ()
    assert _assertion_kinds("sample.test.js", Language.JAVASCRIPT, undeclared, policy) == (
        "matcher",
    )
    assert undeclared_matched == frozenset({_key("custom-expectation", 0)})
    assert external_semantics_warnings(policy, undeclared_matched) == ()
    for negative in (
        'it("x", () => {\n  other(value).toBe(value);\n});\n',
        "expectCustom(value).toBe(value);\n",
    ):
        negative_findings, negative_matched = _run(
            "sample.test.js", Language.JAVASCRIPT, negative, policy
        )
        assert _test_rules(negative_findings) == ()
        _assert_unmatched(policy, negative_matched)


@pytest.mark.parametrize(
    ("language", "filename"),
    [
        pytest.param(Language.JAVASCRIPT, "sample.test.js", id="javascript"),
        pytest.param(Language.TYPESCRIPT, "sample.test.ts", id="typescript"),
        pytest.param(Language.TSX, "sample.test.tsx", id="tsx"),
    ],
)
def test_expectation_api_liveness_records_matcher_on_factory_chain(
    language: Language, filename: str
) -> None:
    profile = _configured(
        "custom-verify",
        language.value,
        (ExpectationApi(factory="verify"),),
    )
    policy = _policy(profile)
    hit = 'it("x", () => {\n  verify(value).toContain(1);\n});\n'
    findings, matched = _run(filename, language, hit, policy)
    assert _test_rules(findings) == ()
    assert _assertion_kinds(filename, language, hit, policy) == ("matcher",)
    assert matched == frozenset({_key("custom-verify", 0)})
    assert external_semantics_warnings(policy, matched) == ()
    for negative in (
        "verify(value);\n",
        'it("x", () => {\n  other(value).toContain(1);\n});\n',
    ):
        negative_findings, negative_matched = _run(filename, language, negative, policy)
        assert _test_rules(negative_findings) == ()
        _assert_unmatched(policy, negative_matched)


def test_suppression_hiding_finding_does_not_roll_back_recorded_liveness() -> None:
    profile = _configured(
        "custom-assertion",
        "java",
        (AssertionApi(owner="pkg.Assertions", message_position="last"),),
    )
    policy = _policy(profile)
    code = (
        "import pkg.Assertions;\n"
        "class SampleTest {\n"
        "  @Test\n"
        "  void checks() {\n"
        "    // pluvy: ignore-next-line test.tautology -- Approved exception.\n"
        '    Assertions.assertEquals(actual, actual, "same");\n'
        "  }\n"
        "}\n"
    )
    findings, matched = _run("SampleTest.java", Language.JAVA, code, policy)
    assert _test_rules(findings) == ()
    assert matched == frozenset({_key("custom-assertion", 0)})
    assert external_semantics_warnings(policy, matched) == ()


def test_builtin_test_profiles_record_no_liveness_and_never_warn() -> None:
    policy = Policy()
    cases = (
        ("app.py", Language.PYTHON, "def run() -> int:\n    return 1\n"),
        (
            "SampleTest.java",
            Language.JAVA,
            "class SampleTest {\n  @Test\n  void checks() { assert value == 1; }\n}\n",
        ),
        (
            "tests/test_sample.py",
            Language.PYTHON,
            "def test_ready():\n    assert value == 1\n",
        ),
        (
            "sample.test.js",
            Language.JAVASCRIPT,
            'it("x", () => { expect(value).toBe(1); });\n',
        ),
        (
            "tests/sample.rs",
            Language.RUST,
            "#[tokio::test]\nasync fn checks() { assert!(ready()); }\n",
        ),
    )
    for filename, language, code in cases:
        _, matched = _run(filename, language, code, policy)
        assert matched == frozenset()
        assert external_semantics_warnings(policy, matched) == ()


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(
        ("git", "-C", str(root), *arguments),
        check=True,
        capture_output=True,
        text=True,
    )


def _write_test_annotation_profile(root: Path) -> None:
    directory = root / ".pluvy/external_semantics"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "custom.json").write_text(
        '{"schema_version":1,"id":"custom","languages":["java"],"declarations":['
        '{"kind":"test_annotation","annotation":"example.SpecTest","evidence":"resolved"}]}'
    )


def test_deleted_baseline_declaration_warns_only_in_full_audit(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_test_annotation_profile(repository)
    source = repository / "SpecTest.java"
    source.write_text(
        "import example.SpecTest;\n"
        "class SpecTest {\n"
        "  @SpecTest\n"
        "  void checks() {\n"
        "    assert value == 1;\n"
        "  }\n"
        "}\n"
    )
    _git(repository, "add", "-A")
    _git(repository, "commit", "-qm", "add external test")
    source.unlink()
    assert main(["--root", str(repository), "--base", "HEAD", "--format", "json"]) == 1
    base_report = Report.model_validate_json(capsys.readouterr().out)
    assert any(
        finding.rule == "test.deletion" and finding.path == "SpecTest.java"
        for finding in base_report.findings
    )
    assert not any(finding.rule == "policy.external_semantics" for finding in base_report.findings)
    _git(repository, "add", "-A")
    assert main(["--root", str(repository), "--staged", "--format", "json"]) == 1
    staged_report = Report.model_validate_json(capsys.readouterr().out)
    assert any(
        finding.rule == "test.deletion" and finding.path == "SpecTest.java"
        for finding in staged_report.findings
    )
    assert not any(
        finding.rule == "policy.external_semantics" for finding in staged_report.findings
    )
    assert main(["--root", str(repository), "--all", "--format", "json"]) == 0
    all_report = Report.model_validate_json(capsys.readouterr().out)
    warnings = [
        finding for finding in all_report.findings if finding.rule == "policy.external_semantics"
    ]
    assert [
        (warning.path, warning.line, warning.column, warning.severity) for warning in warnings
    ] == [(_DISK_ORIGIN, 1, 1, "warning")]
    assert warnings[0].message == (
        "external semantic declaration test_annotation 'example.SpecTest' "
        "in profile 'custom' matches no selected source syntax"
    )
