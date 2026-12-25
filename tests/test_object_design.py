"""Policy rejects procedural extension points and language identity dispatch."""

from pathlib import Path

import pytest

from pluvy.cli import main
from pluvy.diagnostics import Report
from pluvy.engine import check
from pluvy.policy.models import Checkers, DispatchOptions, ObjectModelOptions, Policy
from pluvy.source import Language, Source

EXTENSIONS_WITHOUT_ENTRY_POINT = ObjectModelOptions(paths=("src/*",), exclude=("src/main.py",))


@pytest.mark.parametrize(
    ("language", "code"),
    [
        (Language.PYTHON, "if source.language == Language.GO:\n    run()\n"),
        (Language.PYTHON, "if language in {Language.GO, Language.PYTHON}:\n    run()\n"),
        (Language.PYTHON, "match source.language:\n    case Language.GO:\n        run()\n"),
        (Language.PYTHON, "if rule_id == 'type.broad':\n    run()\n"),
        (Language.GO, 'package demo\nfunc Run(language string) { if language == "go" { run() } }'),
        (
            Language.GO,
            'package demo\nfunc Run(language string) { switch language { case "go": run() } }',
        ),
        (Language.JAVASCRIPT, 'if (source.language === "python") { run(); }'),
        (Language.TYPESCRIPT, 'switch (source.language) { case "python": run(); }'),
        (Language.TSX, 'if (rule_id === "custom") { run(); }'),
    ],
)
def test_identity_dispatch_is_rejected(language: Language, code: str) -> None:
    findings = check(Source("extension", code.encode(), language), Policy())
    assert any(finding.rule == "architecture.dispatch" for finding in findings)


@pytest.mark.parametrize(
    ("language", "code"),
    [
        (Language.PYTHON, "def check(value: int) -> int:\n    return value\n"),
        (Language.PYTHON, "@decorate\ndef check(value: int) -> int:\n    return value\n"),
        (Language.GO, "package demo\nfunc Check(value int) int { return value }"),
        (Language.JAVASCRIPT, "export function check(value) { return value; }"),
        (Language.TYPESCRIPT, "export const check = (value: number): number => value;"),
    ],
)
def test_configured_extensions_require_class_ownership(language: Language, code: str) -> None:
    source = Source("extensions/check", code.encode(), language)
    assert check(source, Policy()) == ()
    findings = check(
        source,
        Policy(
            checkers=Checkers(architecture_object_model=ObjectModelOptions(paths=("extensions/*",)))
        ),
    )
    assert [finding.rule for finding in findings] == ["architecture.object_model"]


@pytest.mark.parametrize(
    ("language", "code", "expected"),
    [
        (
            Language.TYPESCRIPT,
            "export const items = function* () { yield 1; };",
            ("architecture.object_model", 1, 14),
        ),
        (
            Language.JAVASCRIPT,
            "export const items = function* () { yield 1; };",
            ("architecture.object_model", 1, 14),
        ),
        (
            Language.TYPESCRIPT,
            "export const count = (() => 1);",
            ("architecture.object_model", 1, 14),
        ),
        (
            Language.JAVASCRIPT,
            "export const count = (() => 1);",
            ("architecture.object_model", 1, 14),
        ),
        (
            Language.TYPESCRIPT,
            "export const convert = ((n: number) => n) satisfies (value: number) => number;",
            ("architecture.object_model", 1, 14),
        ),
    ],
)
def test_function_value_declarations_report_the_declarator(
    language: Language, code: str, expected: tuple[str, int, int]
) -> None:
    policy = Policy(
        checkers=Checkers(architecture_object_model=ObjectModelOptions(paths=("extensions/*",)))
    )
    findings = check(Source("extensions/check", code.encode(), language), policy)
    assert [(finding.rule, finding.line, finding.column) for finding in findings] == [expected]


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("export function* items() { yield 1; }", ("architecture.object_model", 1, 8)),
        ("export const count = () => 1;", ("architecture.object_model", 1, 14)),
        ("export const convert = (n: number) => n;", ("architecture.object_model", 1, 14)),
    ],
)
def test_direct_function_value_declarations_report_the_declarator(
    code: str, expected: tuple[str, int, int]
) -> None:
    policy = Policy(
        checkers=Checkers(architecture_object_model=ObjectModelOptions(paths=("extensions/*",)))
    )
    findings = check(Source("extensions/check", code.encode(), Language.TYPESCRIPT), policy)
    assert [(finding.rule, finding.line, finding.column) for finding in findings] == [expected]


@pytest.mark.parametrize(
    "code",
    [
        "export const _items = function* () { yield 1; };",
        "export const _count = (() => 1);",
        "export const _convert = ((n: number) => n) satisfies (value: number) => number;",
        "const x = someCall();",
        "const f: typeof g = g;",
    ],
)
def test_non_function_and_underscore_declarations_pass(code: str) -> None:
    policy = Policy(
        checkers=Checkers(architecture_object_model=ObjectModelOptions(paths=("extensions/*",)))
    )
    assert check(Source("extensions/check", code.encode(), Language.TYPESCRIPT), policy) == ()


@pytest.mark.parametrize(
    ("language", "code"),
    [
        *(
            (language, code)
            for language in (Language.JAVASCRIPT, Language.TYPESCRIPT)
            for code in (
                "export const { length: arity } = (() => 1);",
                "export const [first] = (() => 1);",
                "export const { length: arity } = function* () { yield 1; };",
                "export const [first] = function* () { yield 1; };",
                "const { length: arity } = () => 1;",
                "const [first] = () => 1;",
            )
        ),
        (
            Language.TYPESCRIPT,
            "export const { length: arity } = (() => 1) satisfies () => number;",
        ),
        (
            Language.TYPESCRIPT,
            "export const [first] = (() => 1) satisfies () => number;",
        ),
    ],
)
def test_destructuring_function_value_declarations_are_not_object_model(
    language: Language, code: str
) -> None:
    policy = Policy(
        checkers=Checkers(architecture_object_model=ObjectModelOptions(paths=("extensions/*",)))
    )
    findings = check(Source("extensions/check", code.encode(), language), policy)
    assert not any(finding.rule == "architecture.object_model" for finding in findings)


@pytest.mark.parametrize(
    ("language", "code"),
    [
        (
            Language.PYTHON,
            "class Rule:\n    def check(self, value: int) -> int:\n        return value\n",
        ),
        (Language.PYTHON, "def _pure(value: int) -> int:\n    return value + 1\n"),
        (
            Language.GO,
            "package demo\ntype Rule struct{}\nfunc (r Rule) Check(value int) int { return value }",
        ),
        (Language.TYPESCRIPT, "class Rule { check(value: number): number { return value; } }"),
        (Language.PYTHON, "if source.language != self.definition.language:\n    reject()\n"),
    ],
)
def test_methods_helpers_and_compatibility_guards_pass(language: Language, code: str) -> None:
    findings = check(
        Source("extension", code.encode(), language),
        Policy(checkers=Checkers(architecture_object_model=ObjectModelOptions(paths=("*",)))),
    )
    assert not any(finding.rule.startswith("architecture.") for finding in findings)


def test_cli_enforces_class_policy(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / ".pluvy").mkdir(exist_ok=True)
    (tmp_path / ".pluvy/pluvy.json").write_text(
        '{"version": 2, "checkers": {"architecture.object_model": {"paths": ["rules.py"]}}}'
    )
    (tmp_path / "rules.py").write_text("def check() -> None:\n    pass\n")
    assert main(["--root", str(tmp_path), "--all"]) == 1
    assert "architecture.object_model" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("language", "code", "selectors"),
    [
        (Language.PYTHON, "if provider == 'github':\n    run()\n", ("provider",)),
        (Language.PYTHON, "if source.backend == 'vendor':\n    run()\n", ("backend",)),
        (Language.PYTHON, "match source.kind:\n    case 'rule':\n        run()\n", ("kind",)),
        (
            Language.GO,
            'package demo\nfunc Run(stage string) { if stage == "fast" { run() } }',
            ("stage",),
        ),
        (Language.JAVASCRIPT, 'if (source.kind === "rule") { run(); }', ("kind",)),
        (Language.TYPESCRIPT, 'switch (source.kind) { case "rule": run(); }', ("kind",)),
        (Language.TSX, 'if (source.kind === "rule") { run(); }', ("kind",)),
    ],
)
def test_configured_selectors_detect_identity_dispatch(
    language: Language, code: str, selectors: tuple[str, ...]
) -> None:
    policy = Policy(checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=selectors)))
    findings = check(Source("extension", code.encode(), language), policy)
    assert [finding.rule for finding in findings] == ["architecture.dispatch"]


def test_configured_selectors_replace_the_default_identities() -> None:
    code = 'if language == "python":\n    run()\nif rule_id == "type.broad":\n    run()\n'
    source = Source("extension", code.encode(), Language.PYTHON)
    policy = Policy(checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("kind",))))
    assert len(check(source, Policy())) == 2
    assert check(source, policy) == ()


@pytest.mark.parametrize(
    ("language", "code"),
    [
        (Language.GO, 'package demo\nfunc Run(language string) { if language == "go" { run() } }'),
        (Language.TYPESCRIPT, 'if (language === "python") { run(); }'),
    ],
)
def test_configured_selectors_replace_the_defaults_in_each_grammar(
    language: Language, code: str
) -> None:
    source = Source("extension", code.encode(), language)
    policy = Policy(checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("stage",))))
    assert [finding.rule for finding in check(source, Policy())] == ["architecture.dispatch"]
    assert check(source, policy) == ()


@pytest.mark.parametrize(
    ("code", "selectors", "expected"),
    [
        ("if source.language == 'python':\n    run()\n", ("language",), 1),
        ("if source.language == 'python':\n    run()\n", ("Language",), 0),
        ("if source.lang == 'python':\n    run()\n", ("language",), 0),
        ("if source.runtime.kind == 'rule':\n    run()\n", ("kind",), 1),
    ],
)
def test_configured_selectors_match_exactly_and_case_sensitively(
    code: str, selectors: tuple[str, ...], expected: int
) -> None:
    policy = Policy(checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=selectors)))
    findings = check(Source("extension", code.encode(), Language.PYTHON), policy)
    assert len(findings) == expected


def test_configured_selectors_keep_runtime_comparisons_allowed() -> None:
    code = "if provider == other:\n    run()\n"
    policy = Policy(
        checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("provider",)))
    )
    assert check(Source("extension", code.encode(), Language.PYTHON), policy) == ()


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ('if provider != candidate in {"github", "gitlab"}:\n    run()\n', 0),
        ('if candidate != provider in {"github", "gitlab"}:\n    run()\n', 1),
        ('if provider == "github" == other:\n    run()\n', 1),
    ],
)
def test_chained_comparisons_check_only_adjacent_operands(code: str, expected: int) -> None:
    policy = Policy(
        checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("provider",)))
    )
    findings = check(Source("extension", code.encode(), Language.PYTHON), policy)
    assert len(findings) == expected


def test_chained_comparisons_ignore_inline_comments_between_operands() -> None:
    code = (
        "def uses(provider: str) -> bool:\n"
        "    return (\n"
        "        provider  # selected provider\n"
        '        == "github"\n'
        "    )\n"
    )
    policy = Policy(
        checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("provider",)))
    )
    findings = check(Source("extension", code.encode(), Language.PYTHON), policy)
    assert [finding.rule for finding in findings] == ["architecture.dispatch"]


@pytest.mark.parametrize(
    ("language", "code"),
    [
        (Language.PYTHON, 'name = provider + "-client"\n'),
        (
            Language.GO,
            'package demo\nfunc Name(provider string) string { return provider + "-client" }',
        ),
        (
            Language.JAVA,
            'class E { String name(String provider) { return provider + "-client"; } }',
        ),
        (Language.JAVASCRIPT, 'const name = provider + "-client";'),
        (Language.TYPESCRIPT, 'const name: string = provider + "-client";'),
        (Language.TSX, 'const name = provider + "-client";'),
    ],
)
def test_string_concatenation_is_not_identity_dispatch(language: Language, code: str) -> None:
    policy = Policy(
        checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("provider",)))
    )
    assert check(Source("extension", code.encode(), language), policy) == ()


@pytest.mark.parametrize(
    ("language", "code"),
    [
        (Language.PYTHON, "if provider == 'github':\n    run()\n"),
        (
            Language.GO,
            'package demo\nfunc Run(provider string) { if provider == "github" { run() } }',
        ),
        (
            Language.JAVA,
            'class E { boolean run(String provider) { return provider == "github"; } }',
        ),
        (Language.JAVASCRIPT, 'if (provider === "github") { run(); }'),
        (Language.TYPESCRIPT, 'if (provider === "github") { run(); }'),
        (Language.TSX, 'if (provider === "github") { run(); }'),
    ],
)
def test_string_concatenation_exemption_keeps_comparisons_reported(
    language: Language, code: str
) -> None:
    policy = Policy(
        checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("provider",)))
    )
    findings = check(Source("extension", code.encode(), language), policy)
    assert [finding.rule for finding in findings] == ["architecture.dispatch"]


@pytest.mark.parametrize(
    ("language", "code"),
    [
        (Language.PYTHON, "if self.PROVIDER == selected:\n    run()\n"),
        (Language.PYTHON, "if selected == self.PROVIDER:\n    run()\n"),
        (
            Language.GO,
            "package demo\nfunc Run(p Config, selected string) { if p.PROVIDER == selected "
            "{ run() } }",
        ),
        (
            Language.GO,
            "package demo\nfunc Run(p Config, selected string) { if selected == p.PROVIDER "
            "{ run() } }",
        ),
        (Language.JAVASCRIPT, "if (process.env.PROVIDER === selected) { run(); }"),
        (Language.JAVASCRIPT, "if (selected === process.env.PROVIDER) { run(); }"),
        (Language.TYPESCRIPT, "if (process.env.PROVIDER === selected) { run(); }"),
        (Language.TYPESCRIPT, "if (selected === process.env.PROVIDER) { run(); }"),
        (Language.TSX, "if (process.env.PROVIDER === selected) { run(); }"),
        (Language.TSX, "if (selected === process.env.PROVIDER) { run(); }"),
    ],
)
def test_uppercase_selector_comparisons_with_runtime_values_pass(
    language: Language, code: str
) -> None:
    policy = Policy(
        checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("PROVIDER",)))
    )
    assert check(Source("extension", code.encode(), language), policy) == ()


@pytest.mark.parametrize("language", [Language.JAVASCRIPT, Language.TYPESCRIPT, Language.TSX])
def test_uppercase_selector_detects_a_constant_on_the_other_operand(language: Language) -> None:
    code = "if (source.PROVIDER === Kind.GITHUB) { run(); }"
    policy = Policy(
        checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("PROVIDER",)))
    )
    findings = check(Source("extension", code.encode(), language), policy)
    assert [finding.rule for finding in findings] == ["architecture.dispatch"]


@pytest.mark.parametrize(
    ("language", "code", "selectors"),
    [
        (Language.PYTHON, 'if provider == "local":\n    run()\n', ("provider",)),
        (
            Language.PYTHON,
            'def supports(provider: str) -> bool:\n    return provider == "local"\n',
            ("provider",),
        ),
        (
            Language.PYTHON,
            'match source.language:\n    case "cpp":\n        run()\n',
            ("language",),
        ),
        (
            Language.GO,
            'package demo\nfunc Run(provider string) { if provider == "local" { run() } }',
            ("provider",),
        ),
        (
            Language.GO,
            'package demo\nfunc Run(language string) { switch language { case "go": run() } }',
            ("language",),
        ),
        (Language.JAVASCRIPT, 'if (provider === "local") { run(); }', ("provider",)),
        (Language.TYPESCRIPT, 'if (provider === "local") { run(); }', ("provider",)),
        (
            Language.TYPESCRIPT,
            'switch (source.language) { case "python": run(); }',
            ("language",),
        ),
        (Language.TSX, 'if (provider === "local") { run(); }', ("provider",)),
    ],
)
def test_non_assertion_comparisons_and_switches_stay_dispatch(
    language: Language, code: str, selectors: tuple[str, ...]
) -> None:
    policy = Policy(checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=selectors)))
    findings = check(Source("extension", code.encode(), language), policy)
    assert [finding.rule for finding in findings if finding.rule == "architecture.dispatch"] == [
        "architecture.dispatch"
    ]


@pytest.mark.parametrize(
    ("language", "code"),
    [
        (Language.PYTHON, 'assert info.language == "cpp"\nassert contract.rule_id == "r"\n'),
        (
            Language.PYTHON,
            'assert len(values) == 1 and values[0].rule_id == "r", "values"\n',
        ),
        (Language.PYTHON, 'assert not (language == "go")\n'),
        (
            Language.PYTHON,
            'def test_values() -> None:\n    self.assertTrue(language == "python")\n',
        ),
        (
            Language.GO,
            'package demo\nfunc Run(info Info) { assert.True(t, info.language == "cpp") }\n',
        ),
        (
            Language.GO,
            'package demo\nfunc Run(info Info) { require.False(t, info.language == "cpp") }\n',
        ),
        (
            Language.GO,
            'package demo\nfunc Run(info Info) { assert(info.language == "cpp") }\n',
        ),
        (Language.JAVASCRIPT, 'assert(info.language === "cpp");\n'),
        (Language.JAVASCRIPT, 'assert.ok(info.language === "cpp");\n'),
        (Language.JAVASCRIPT, 'assert.equal(info.language === "cpp", true);\n'),
        (Language.TYPESCRIPT, 'assert(info.language === "cpp");\n'),
        (Language.TYPESCRIPT, 'assert.ok(info.language === "cpp");\n'),
        (Language.TSX, 'assert(info.language === "cpp");\n'),
        (Language.TSX, 'assert.ok(info.language === "cpp");\n'),
    ],
)
def test_assertion_predicates_are_not_identity_dispatch(language: Language, code: str) -> None:
    assert check(Source("extension", code.encode(), language), Policy()) == ()


@pytest.mark.parametrize("language", [Language.JAVASCRIPT, Language.TYPESCRIPT, Language.TSX])
@pytest.mark.parametrize(
    "code",
    [
        'expect(language === "go").toBe(true);\n',
        'expect(language !== "go").not.toBe(false);\n',
        'expect(enabled).toBe(language === "go");\n',
    ],
)
def test_expect_matcher_predicates_are_not_identity_dispatch(language: Language, code: str) -> None:
    assert check(Source("extension", code.encode(), language), Policy()) == ()


@pytest.mark.parametrize(
    ("language", "code", "expected"),
    [
        (
            Language.PYTHON,
            'def check(language: str) -> bool:\n    self.assertTrue(language == "go")\n',
            0,
        ),
        (
            Language.PYTHON,
            'def check(language: str) -> bool:\n    return self.assertTrue(language == "go")\n',
            1,
        ),
        (
            Language.GO,
            'package demo\nfunc Run(t T, language string) { assert.True(t, language == "go") }\n',
            0,
        ),
        (
            Language.GO,
            "package demo\nfunc Run(t T, language string) "
            '{ if assert.True(t, language == "go") { run() } }\n',
            1,
        ),
        (
            Language.GO,
            "package demo\nfunc Run(t T, language string) "
            '{ if !assert.False(t, language == "go") { run() } }\n',
            1,
        ),
        (
            Language.GO,
            'package demo\nfunc Run(language string) { expect(language == "go") }\n',
            1,
        ),
        *(
            (language, code, 1)
            for language in (Language.JAVASCRIPT, Language.TYPESCRIPT, Language.TSX)
            for code in (
                'expect(language === "go");\n',
                'if (expect(language === "go").toBe(true)) { run(); }\n',
            )
        ),
    ],
)
def test_assertion_calls_only_exempt_standalone_statements(
    language: Language, code: str, expected: int
) -> None:
    findings = check(Source("extension", code.encode(), language), Policy())
    rules = [finding.rule for finding in findings if finding.rule == "architecture.dispatch"]
    assert len(rules) == expected


@pytest.mark.parametrize(
    ("language", "code"),
    [
        (Language.PYTHON, 'check(language == "go")\n'),
        (Language.GO, 'package demo\nfunc Run(language string) { check(language == "go") }\n'),
        (Language.JAVASCRIPT, 'foo.assert(language === "go");\n'),
        (Language.JAVASCRIPT, 'check(language === "go");\n'),
        (
            Language.JAVASCRIPT,
            'expect(() => { if (language === "go") run(); }).not.toThrow();\n',
        ),
        (Language.TYPESCRIPT, 'foo.assert(language === "go");\n'),
        (Language.TSX, 'foo.assert(language === "go");\n'),
    ],
)
def test_non_assertion_helpers_and_callbacks_stay_dispatch(language: Language, code: str) -> None:
    findings = check(Source("extension", code.encode(), language), Policy())
    assert [finding.rule for finding in findings if finding.rule == "architecture.dispatch"] == [
        "architecture.dispatch"
    ]


@pytest.mark.parametrize(
    ("language", "code"),
    [
        (
            Language.JAVASCRIPT,
            'assert.throws(() => { if (language === "go") throw new Error(); });\n',
        ),
        (
            Language.TYPESCRIPT,
            'assert.doesNotThrow(() => { switch (language) { case "go": run(); } });\n',
        ),
        (Language.PYTHON, 'assert (go() if language == "go" else java())\n'),
    ],
)
def test_assertion_context_does_not_exempt_control_flow(language: Language, code: str) -> None:
    findings = check(Source("extension", code.encode(), language), Policy())
    assert [finding.rule for finding in findings if finding.rule == "architecture.dispatch"] == [
        "architecture.dispatch"
    ]


def test_test_file_control_flow_is_still_dispatch() -> None:
    code = 'def test_language() -> None:\n    if language == "go":\n        run()\n'
    findings = check(Source("tests/test_sample.py", code.encode(), Language.PYTHON), Policy())
    assert [finding.rule for finding in findings if finding.rule == "architecture.dispatch"] == [
        "architecture.dispatch"
    ]


@pytest.mark.parametrize(
    ("language", "code"),
    [
        (Language.PYTHON, 'if provider == ("local"):\n    run()\n'),
        (Language.PYTHON, 'if (provider) == "local":\n    run()\n'),
        (
            Language.PYTHON,
            'def supports(provider: str) -> bool:\n    return provider == ("local")\n',
        ),
        (
            Language.GO,
            'package demo\nfunc Run(provider string) { if provider == ("local") { run() } }',
        ),
        (
            Language.GO,
            'package demo\nfunc Run(provider string) { if (provider) == "local" { run() } }',
        ),
        (
            Language.GO,
            'package demo\nfunc Enabled(provider string) bool { return provider == ("local") }',
        ),
        (Language.JAVASCRIPT, 'if (provider === ("local")) { run(); }'),
        (Language.JAVASCRIPT, 'if ((provider) === "local") { run(); }'),
        (
            Language.JAVASCRIPT,
            'export function enabled(provider) { return provider === ("local"); }',
        ),
        (Language.TYPESCRIPT, 'if (provider === ("local")) { run(); }'),
        (Language.TYPESCRIPT, 'if ((provider) === "local") { run(); }'),
        (
            Language.TYPESCRIPT,
            'export function enabled(provider: string) { return provider === ("local"); }',
        ),
        (Language.TSX, 'if (provider === ("local")) { run(); }'),
        (Language.TSX, 'if ((provider) === "local") { run(); }'),
        (Language.TSX, 'if ((("local")) === provider) { run(); }'),
        (
            Language.TSX,
            'export function enabled(provider: string): boolean { return provider === ("local"); }',
        ),
    ],
)
def test_parenthesized_identity_comparisons_are_dispatch(language: Language, code: str) -> None:
    policy = Policy(
        checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("provider",)))
    )
    findings = check(Source("extension", code.encode(), language), policy)
    assert [finding.rule for finding in findings] == ["architecture.dispatch"]


@pytest.mark.parametrize(
    ("language", "code"),
    [
        (
            Language.PYTHON,
            "def supports(provider: str) -> bool:\n"
            '    return provider == (\n        # default\n        "local"\n    )\n',
        ),
        (
            Language.PYTHON,
            "def supports(provider: str) -> bool:\n"
            '    return (\n        # selected\n        provider\n    ) == "local"\n',
        ),
        (
            Language.GO,
            "package demo\n"
            "func Enabled(provider string) bool { return provider == (\n"
            ' // default\n "local"\n) }\n',
        ),
        (
            Language.GO,
            "package demo\n"
            "func Enabled(provider string) bool { return (\n"
            ' // selected\n provider\n) == "local" }\n',
        ),
        (
            Language.JAVASCRIPT,
            "export function enabled(provider) { return provider === (\n"
            ' // default\n "local"\n); }\n',
        ),
        (
            Language.JAVASCRIPT,
            "export function enabled(provider) { return (\n"
            ' // selected\n provider\n) === "local"; }\n',
        ),
        (
            Language.TYPESCRIPT,
            "export function enabled(provider: string) "
            '{ return provider === (/* default */ "local"); }\n',
        ),
        (
            Language.TYPESCRIPT,
            "export function enabled(provider: string) "
            '{ return (/* selected */ provider) === "local"; }\n',
        ),
        (
            Language.TSX,
            "export function enabled(provider: string): boolean "
            '{ return provider === (/* default */ "local"); }\n',
        ),
        (
            Language.TSX,
            "export function enabled(provider: string): boolean "
            '{ return (/* selected */ provider) === "local"; }\n',
        ),
    ],
)
def test_parenthesized_operands_with_comments_are_dispatch(language: Language, code: str) -> None:
    policy = Policy(
        checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=("provider",)))
    )
    findings = check(Source("extension", code.encode(), language), policy)
    assert [finding.rule for finding in findings] == ["architecture.dispatch"]


def test_object_model_exclude_skips_matching_paths() -> None:
    policy = Policy(checkers=Checkers(architecture_object_model=EXTENSIONS_WITHOUT_ENTRY_POINT))
    code = "def run() -> None:\n    pass\n"
    assert check(Source("src/main.py", code.encode(), Language.PYTHON), policy) == ()
    assert [
        finding.rule
        for finding in check(Source("src/rules.py", code.encode(), Language.PYTHON), policy)
    ] == ["architecture.object_model"]


def test_object_model_exclude_without_paths_reports_nothing() -> None:
    policy = Policy(
        checkers=Checkers(architecture_object_model=ObjectModelOptions(exclude=("src/*",)))
    )
    code = "def run() -> None:\n    pass\n"
    assert check(Source("src/rules.py", code.encode(), Language.PYTHON), policy) == ()


def test_object_model_exclude_matches_nested_paths_from_the_repository_root() -> None:
    policy = Policy(
        checkers=Checkers(
            architecture_object_model=ObjectModelOptions(
                paths=("src/*",), exclude=("src/generated/*",)
            )
        )
    )
    code = "def run() -> None:\n    pass\n"
    assert check(Source("src/generated/rules.py", code.encode(), Language.PYTHON), policy) == ()
    assert [
        finding.rule
        for finding in check(Source("src/domain/rules.py", code.encode(), Language.PYTHON), policy)
    ] == ["architecture.object_model"]
    mixed_case = Source("src/Generated/rules.py", code.encode(), Language.PYTHON)
    assert [finding.rule for finding in check(mixed_case, policy)] == ["architecture.object_model"]


def test_object_model_exclude_does_not_expand_the_selected_paths() -> None:
    policy = Policy(
        checkers=Checkers(
            architecture_object_model=ObjectModelOptions(
                paths=("extensions/*",), exclude=("src/*",)
            )
        )
    )
    code = "def run() -> None:\n    pass\n"
    assert check(Source("src/rules.py", code.encode(), Language.PYTHON), policy) == ()
    assert [
        finding.rule
        for finding in check(Source("extensions/rules.py", code.encode(), Language.PYTHON), policy)
    ] == ["architecture.object_model"]


def test_object_model_exclude_keeps_other_checkers_enabled() -> None:
    policy = Policy(checkers=Checkers(architecture_object_model=EXTENSIONS_WITHOUT_ENTRY_POINT))
    code = 'def run(language: str) -> bool:\n    return language == "python"\n'
    findings = check(Source("src/main.py", code.encode(), Language.PYTHON), policy)
    assert [finding.rule for finding in findings] == ["architecture.dispatch"]


def test_cli_applies_object_model_exclude_over_the_repository_root(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text(
        '{"version": 2, "checkers": {"architecture.object_model": '
        '{"paths": ["src/*"], "exclude": ["src/main.go", "src/*_test.go"]}}}'
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src/rules.go").write_text("package demo\n\nfunc Apply() {}\n")
    (tmp_path / "src/main.go").write_text("package demo\n\nfunc Run() {}\n")
    (tmp_path / "src/rules_test.go").write_text("package demo\n\nfunc shared() {}\n")
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert [
        (finding.path, finding.rule)
        for finding in report.findings
        if finding.rule == "architecture.object_model"
    ] == [("src/rules.go", "architecture.object_model")]
