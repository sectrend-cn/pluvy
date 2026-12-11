"""Go object-model candidates follow export visibility while other languages keep underscores."""

import pytest

from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.models import Language, Policy, Source
from pluvy.policy.models import Checkers, DispatchOptions, ObjectModelOptions

_EXTENSIONS = ObjectModelOptions(paths=("extensions/*",))
_OBJECT_MODEL = "architecture.object_model"
_DISPATCH = "architecture.dispatch"


def _findings(
    code: str,
    language: Language,
    path: str,
    options: ObjectModelOptions = _EXTENSIONS,
) -> tuple[Finding, ...]:
    return check(
        Source(path, code.encode(), language),
        Policy(checkers=Checkers(architecture_object_model=options)),
    )


def _object_model(
    code: str,
    language: Language,
    path: str,
    options: ObjectModelOptions = _EXTENSIONS,
) -> list[tuple[int, int]]:
    return [
        (finding.line, finding.column)
        for finding in _findings(code, language, path, options)
        if finding.rule == _OBJECT_MODEL
    ]


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("package demo\nfunc Check(value int) int { return value }\n", [(2, 1)]),
        ("package demo\nfunc check(value int) int { return value }\n", []),
        ("package demo\ntype Rule struct{}\n\nfunc (r Rule) Check() int { return 1 }\n", []),
        ("package main\nfunc main() {}\n", []),
        ("package demo\nfunc Main() {}\n", [(2, 1)]),
        ("package demo\nfunc _Check() {}\n", []),
    ],
    ids=["exported", "unexported", "receiver-method", "main", "capitalized-main", "underscored"],
)
def test_go_candidates_follow_export_visibility(code: str, expected: list[tuple[int, int]]) -> None:
    assert _object_model(code, Language.GO, "extensions/rule.go") == expected


@pytest.mark.parametrize(
    ("code", "language", "path", "expected"),
    [
        (
            "def check(value: int) -> int:\n    return value\n",
            Language.PYTHON,
            "extensions/a.py",
            [(1, 1)],
        ),
        (
            "def _check(value: int) -> int:\n    return value\n",
            Language.PYTHON,
            "extensions/a.py",
            [],
        ),
        (
            "export function check(value) { return value; }\n",
            Language.JAVASCRIPT,
            "extensions/a.js",
            [(1, 8)],
        ),
        (
            "export function _check(value) { return value; }\n",
            Language.JAVASCRIPT,
            "extensions/a.js",
            [],
        ),
        (
            "export const check = (value: number): number => value;\n",
            Language.TYPESCRIPT,
            "extensions/a.ts",
            [(1, 14)],
        ),
        (
            "export function _check(value: number): number { return value; }\n",
            Language.TSX,
            "extensions/a.tsx",
            [],
        ),
        ("fn check() {}\n", Language.RUST, "extensions/a.rs", [(1, 1)]),
        ("fn _check() {}\n", Language.RUST, "extensions/a.rs", []),
    ],
    ids=[
        "python",
        "python-private",
        "javascript",
        "javascript-private",
        "typescript",
        "tsx",
        "rust",
        "rust-private",
    ],
)
def test_other_languages_keep_the_underscore_criterion(
    code: str, language: Language, path: str, expected: list[tuple[int, int]]
) -> None:
    assert _object_model(code, language, path) == expected


def test_object_model_selection_keeps_nested_paths_and_excludes() -> None:
    code = "package demo\nfunc Check() {}\n"
    nested = ObjectModelOptions(paths=("src/*",))
    assert _object_model(code, Language.GO, "src/pkg/rule.go", nested) == [(2, 1)]
    assert _object_model(code, Language.GO, "src/pkg/rule.go") == []
    excluded = ObjectModelOptions(paths=("*",), exclude=("*_test.go",))
    assert _object_model(code, Language.GO, "deep/nested/rule_test.go", excluded) == []
    every_file = ObjectModelOptions(paths=("*",))
    assert _object_model(code, Language.GO, "deep/nested/rule_test.go", every_file) == [(2, 1)]


def _dispatch_rules(code: str, selectors: tuple[str, ...] = ("language", "rule_id")) -> list[str]:
    policy = Policy(checkers=Checkers(architecture_dispatch=DispatchOptions(selectors=selectors)))
    findings = check(Source("app.py", code.encode(), Language.PYTHON), policy)
    return [finding.rule for finding in findings if finding.rule == _DISPATCH]


def test_configured_dispatch_selectors_keep_replacing_the_defaults() -> None:
    dispatch = 'if selector == "custom":\n    run()\n'
    assert _dispatch_rules(dispatch) == []
    assert _dispatch_rules(dispatch, ("selector",)) == [_DISPATCH]
    default = 'if language == "python":\n    run()\n'
    assert _dispatch_rules(default) == [_DISPATCH]
    assert _dispatch_rules(default, ("selector",)) == []


@pytest.mark.parametrize(
    ("dispatch_enabled", "object_enabled", "expected"),
    [
        (True, True, [_OBJECT_MODEL, _DISPATCH]),
        (False, True, [_OBJECT_MODEL]),
        (True, False, [_DISPATCH]),
        (False, False, []),
    ],
    ids=["both", "dispatch-off", "object-off", "both-off"],
)
def test_disabling_one_architecture_checker_keeps_the_other(
    dispatch_enabled: bool, object_enabled: bool, expected: list[str]
) -> None:
    policy = Policy(
        checkers=Checkers(
            architecture_dispatch=DispatchOptions(enabled=dispatch_enabled),
            architecture_object_model=ObjectModelOptions(paths=("*",), enabled=object_enabled),
        )
    )
    code = 'def run() -> None:\n    if language == "python":\n        run()\n'
    findings = check(Source("app.py", code.encode(), Language.PYTHON), policy)
    assert [finding.rule for finding in findings] == expected
