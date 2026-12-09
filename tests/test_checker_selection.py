"""Preset, explicit switches and scoped overrides resolve to one disable set."""

from dataclasses import dataclass
from pathlib import Path

import pytest
from pydantic import ValidationError

from pluvy.analysis.contracts import Analyzer
from pluvy.analysis.session import AnalysisSession
from pluvy.cli import main
from pluvy.diagnostics import AnalysisError, Finding, Report
from pluvy.engine import check, registry
from pluvy.plugins.builtins import builtin_analyzers
from pluvy.plugins.profiles import AnalysisProfile
from pluvy.plugins.registry import AnalyzerRegistry
from pluvy.policy.models import Checkers, FunctionSizeOptions, Policy
from pluvy.policy.selection import CheckerSelection
from pluvy.source import Language, LanguageDefinition, Source

_PYTHON = Source("src/module.py", b"value: int = 1\n", Language.PYTHON)
_TYPESCRIPT = Source("src/module.ts", b"const value: number = 1;\n", Language.TYPESCRIPT)
_MINIMAL_CHECKERS = {
    "architecture.import",
    "architecture.object_model",
    "architecture.owner",
    "architecture.structure",
    "imports.wildcard",
}


def _selection(document: str) -> CheckerSelection:
    return CheckerSelection(Policy.model_validate_json(document))


def test_full_preset_disables_nothing() -> None:
    selection = _selection('{"preset":"all"}')
    assert selection.disabled_for(_PYTHON) == frozenset()
    assert selection.disabled_checkers() == frozenset()


def test_minimal_preset_keeps_only_the_documented_checkers() -> None:
    selection = _selection('{"preset":"minimal"}')
    assert selection.disabled_checkers() == frozenset(
        {state for state in _checker_names() if state not in _MINIMAL_CHECKERS}
    )
    assert "architecture.owner" not in selection.disabled_everywhere()
    assert "imports.wildcard" not in selection.disabled_everywhere()
    assert "type.signature" in selection.disabled_everywhere()


def test_minimal_preset_does_not_enable_a_checker_that_only_declares_options() -> None:
    selection = _selection(
        '{"preset":"minimal","checkers":{"function_size":{"lines":1},'
        '"type.contract":{"max_members":2}}}'
    )
    assert "size.lines" in selection.disabled_everywhere()
    assert "type.nullable" in selection.disabled_everywhere()


def test_explicit_switch_overrides_the_preset() -> None:
    enabled = _selection('{"preset":"minimal","checkers":{"type.signature":{"enabled":true}}}')
    disabled = _selection('{"preset":"all","checkers":{"type.signature":{"enabled":false}}}')
    assert "type.signature" not in enabled.disabled_for(_PYTHON)
    assert "type.signature" in disabled.disabled_for(_PYTHON)


def test_later_overrides_replace_earlier_blocks() -> None:
    selection = _selection(
        '{"overrides":[{"disable":["type.signature"]},{"enable":["type.signature"]}]}'
    )
    assert "type.signature" not in selection.disabled_for(_PYTHON)
    reversed_selection = _selection(
        '{"overrides":[{"enable":["type.signature"]},{"disable":["type.signature"]}]}'
    )
    assert "type.signature" in reversed_selection.disabled_for(_PYTHON)


def test_override_only_flips_switches_without_enabling_option_owners() -> None:
    policy = Policy.model_validate_json(
        '{"preset":"minimal","overrides":[{"enable":["type.signature"]}]}'
    )
    selection = CheckerSelection(policy)
    assert "type.signature" not in selection.disabled_for(_PYTHON)
    assert "size.lines" in selection.disabled_for(_PYTHON)
    assert policy.checkers.function_size.lines == 50


def test_language_override_only_applies_where_the_language_is_known() -> None:
    selection = _selection('{"overrides":[{"disable":["type.signature"],"languages":["python"]}]}')
    assert "type.signature" in selection.disabled_for(_PYTHON)
    assert "type.signature" not in selection.disabled_for(_TYPESCRIPT)
    assert "type.signature" in selection.disabled_for_language(Language.PYTHON)
    assert "type.signature" not in selection.disabled_for_path("src/module.py")
    assert "type.signature" not in selection.disabled_everywhere()


def test_path_override_only_applies_where_the_path_is_known() -> None:
    selection = _selection('{"overrides":[{"disable":["type.signature"],"paths":["src/*"]}]}')
    assert "type.signature" in selection.disabled_for(_PYTHON)
    assert "type.signature" in selection.disabled_for_path("src/module.py")
    assert "type.signature" not in selection.disabled_for_path("tests/test_module.py")
    assert "type.signature" not in selection.disabled_for_language(Language.PYTHON)
    assert "type.signature" not in selection.disabled_everywhere()


def test_empty_filters_apply_to_every_scope() -> None:
    selection = _selection('{"overrides":[{"disable":["type.signature"]}]}')
    assert "type.signature" in selection.disabled_for(_PYTHON)
    assert "type.signature" in selection.disabled_for(_TYPESCRIPT)
    assert "type.signature" in selection.disabled_for_path("tests/test_module.py")
    assert "type.signature" in selection.disabled_for_language(Language.PYTHON)
    assert "type.signature" in selection.disabled_everywhere()


def test_disabled_checkers_report_logical_names_for_grouped_switches() -> None:
    selection = _selection('{"overrides":[{"disable":["function_size","type.contract"]}]}')
    assert selection.disabled_checkers() == {"function_size", "type.contract"}
    assert "size.lines" in selection.disabled_everywhere()
    assert "size.lines" not in selection.disabled_checkers()
    scoped = _selection('{"overrides":[{"disable":["function_size"],"paths":["src/*"]}]}')
    assert scoped.disabled_checkers() == frozenset()
    assert "size.lines" in scoped.disabled_for_path("src/module.py")


@pytest.mark.parametrize(
    "document",
    [
        '{"overrides":[{}]}',
        '{"overrides":[{"enable":[""]}]}',
        '{"overrides":[{"disable":["type.signature"],"languages":["py thon"]}]}',
        '{"overrides":[{"disable":["type.signature"],"languages":[""]}]}',
        '{"overrides":[{"disable":["type.signature"],"languages":["-"]}]}',
        '{"overrides":[{"disable":["type.signature"],"languages":["9lives"]}]}',
        '{"overrides":[{"enable":["type.signature"],"disable":["type.signature"]}]}',
        '{"overrides":[{"disable":["typo.checker"]}]}',
        '{"overrides":[{"enable":["size.lines"]}]}',
        '{"preset":"strict"}',
    ],
)
def test_invalid_selection_policy_fails_closed(document: str) -> None:
    with pytest.raises(ValidationError):
        Policy.model_validate_json(document)


def test_unknown_language_filter_fails_closed_at_registration() -> None:
    analyzers = registry()
    analyzers.validate_policy_languages(
        Policy.model_validate_json(
            '{"overrides":[{"disable":["type.signature"],"languages":["go"]}]}'
        )
    )
    with pytest.raises(AnalysisError, match="Unknown language filters: cobol"):
        analyzers.validate_policy_languages(
            Policy.model_validate_json(
                '{"overrides":[{"disable":["type.signature"],"languages":["cobol"]}]}'
            )
        )


def test_unknown_language_filter_is_a_cli_input_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text(
        '{"overrides":[{"disable":["type.signature"],"languages":["cobol"]}]}'
    )
    (tmp_path / "app.py").write_text("def run(value):\n    return value\n")
    assert main(["--root", str(tmp_path), "--all"]) == 2
    assert "Unknown language filters: cobol" in capsys.readouterr().err


def test_minimal_preset_and_scoped_override_reach_the_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text('{"preset":"minimal"}')
    (tmp_path / "app.py").write_text("def run(value):\n    return value\n")
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert "type.signature" in report.disabled_checkers


def test_scoped_override_keeps_other_languages_enforced(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text(
        '{"overrides":[{"disable":["type.broad"],"languages":["typescript"]}]}'
    )
    (tmp_path / "payload.ts").write_text("type Payload = any;\n")
    (tmp_path / "payload.py").write_text("from typing import Any\n\nPayload = Any\n")
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert {(finding.path, finding.rule) for finding in report.findings} == {
        ("payload.py", "type.broad")
    }
    assert report.disabled_checkers == ()


def _checker_names() -> set[str]:
    return {state.definition.name for state in Policy().checkers.checker_states()}


def _rules() -> dict[str, tuple[str, ...]]:
    return {
        state.definition.name: state.definition.rule_ids
        for state in Policy().checkers.checker_states()
    }


def test_path_override_star_spans_directories() -> None:
    selection = _selection('{"overrides":[{"disable":["type.signature"],"paths":["src/*"]}]}')
    nested = Source("src/pkg/deep.py", b"value: int = 1\n", Language.PYTHON)
    assert "type.signature" in selection.disabled_for(nested)
    assert "type.signature" in selection.disabled_for_path("src/pkg/deep.py")


@pytest.mark.parametrize(
    "checker",
    [
        "function_size",
        "type.contract",
        "flow.handling",
        "test.integrity",
        "architecture.dispatch",
    ],
)
def test_explicit_switch_enables_one_checker_under_the_minimal_preset(checker: str) -> None:
    declared = _rules()[checker]
    minimal = _selection('{"preset":"minimal"}')
    explicit = _selection(f'{{"preset":"minimal","checkers":{{"{checker}":{{"enabled":true}}}}}}')
    assert set(declared) <= minimal.disabled_everywhere()
    assert set(declared).isdisjoint(explicit.disabled_everywhere())
    assert "type.suppression" in explicit.disabled_everywhere()


def test_programmatic_policy_matches_json_construction_for_explicit_switches() -> None:
    programmatic = Policy(
        checkers=Checkers(function_size=FunctionSizeOptions(enabled=True)),
    )
    document = Policy.model_validate_json('{"checkers":{"function_size":{"enabled":true}}}')
    assert programmatic == document
    assert [state.definition.name for state in programmatic.checkers.explicit_states()] == [
        "function_size"
    ]
    assert [state.definition.name for state in document.checkers.explicit_states()] == [
        "function_size"
    ]
    assert "size.lines" not in CheckerSelection(programmatic).disabled_for(_PYTHON)
    assert CheckerSelection(programmatic).disabled_for(_PYTHON) == CheckerSelection(
        document
    ).disabled_for(_PYTHON)


_OBJECT_DESIGN_POLICY = (
    '{"checkers":{"architecture.object_model":{"paths":["src/*"]},'
    '"architecture.dispatch":{"selectors":["kind"]}}'
)
_OBJECT_DESIGN_SOURCE = Source(
    "src/extension.py",
    b'def run(kind):\n    return kind\n\nif kind == "a":\n    run(kind)\n',
    Language.PYTHON,
)


def _architecture_rules(policy: Policy) -> list[str]:
    rules = {finding.rule for finding in check(_OBJECT_DESIGN_SOURCE, policy)}
    return sorted(rule for rule in rules if rule.startswith("architecture."))


def test_scoped_override_keeps_the_sibling_checker_in_a_shared_bundle() -> None:
    dispatch_off = Policy.model_validate_json(
        _OBJECT_DESIGN_POLICY
        + ',"overrides":[{"disable":["architecture.dispatch"],"languages":["python"]}]}'
    )
    object_model_off = Policy.model_validate_json(
        _OBJECT_DESIGN_POLICY
        + ',"overrides":[{"disable":["architecture.object_model"],"languages":["python"]}]}'
    )
    both_off = Policy.model_validate_json(
        _OBJECT_DESIGN_POLICY
        + ',"overrides":[{"disable":["architecture.dispatch","architecture.object_model"],'
        + '"languages":["python"]}]}'
    )
    assert _architecture_rules(dispatch_off) == ["architecture.object_model"]
    assert _architecture_rules(object_model_off) == ["architecture.dispatch"]
    assert _architecture_rules(both_off) == []


_SEMANTIC_PYTHON_RULES = (
    "type.annotation",
    "type.signature",
    "type.assertion",
    "type.broad",
    "imports.wildcard",
    "type.suppression",
    "structure.guarded_projection",
    "type.boundary",
    "unused.parameter",
    "unused.function",
    "unused.field",
    "unused.return",
)


def test_language_scoped_disable_removes_the_semantic_evidence_requirement() -> None:
    python = {analyzer.definition.language: analyzer for analyzer in builtin_analyzers()}[
        Language.PYTHON
    ]
    disabled_everywhere = Policy.model_validate(
        {"overrides": ({"disable": _SEMANTIC_PYTHON_RULES, "languages": ("python",)},)}
    )
    partially_disabled = Policy.model_validate(
        {"overrides": ({"disable": ("unused.parameter",), "languages": ("python",)},)}
    )
    assert python.needs_semantics(disabled_everywhere) is False
    assert python.needs_semantics(partially_disabled) is True
    assert python.needs_semantics(Policy()) is True


def test_unknown_language_filter_fails_before_sources_are_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text(
        '{"overrides":[{"disable":["type.signature"],"languages":["cobol"]}]}'
    )
    (tmp_path / "readable.py").write_bytes(b"def run() -> int:\n    return 1\n\xff\n")
    assert main(["--root", str(tmp_path), "--all"]) == 2
    error = capsys.readouterr().err
    assert "Unknown language filters: cobol" in error
    assert "codec can't decode" not in error


def test_scoped_override_preserves_unaffected_findings() -> None:
    policy = Policy.model_validate_json(
        '{"checkers":{"architecture.structure":{"placements":[{"name":"owned modules",'
        '"paths":["*"],"allowed_paths":["domain/*"]}]}},'
        '"overrides":[{"disable":["architecture.structure"],"languages":["python"]}]}'
    )
    python = Source("src/feature.py", b"value: int = 1\n", Language.PYTHON)
    typescript = Source("src/feature.ts", b"const value: number = 1;\n", Language.TYPESCRIPT)
    assert check(python, policy) == ()
    assert [finding.rule for finding in check(typescript, policy)] == ["architecture.structure"]


@dataclass(frozen=True)
class _RegisteredLanguageAnalyzer(Analyzer):
    """Register one grammar identity without any rule behavior to execute."""

    name: str = "test.registered_language"
    definition: LanguageDefinition = LanguageDefinition(Language("caf\u00e9"), (".cafe",))
    profile: AnalysisProfile = AnalysisProfile(("type.signature",))
    semantic_binding: None = None
    api_version: int = 2
    rule_ids: tuple[str, ...] = ("type.signature",)

    def needs_semantics(self, policy: Policy) -> bool:
        return False

    def validate(self) -> None:
        """This probe analyzer requires no syntax capabilities."""

    def analyze(
        self, source: Source, policy: Policy, session: AnalysisSession | None = None
    ) -> tuple[Finding, ...]:
        """Return no findings; only registration boundaries are under test."""
        return ()


@pytest.mark.parametrize(
    "value", ["python", "caf\u00e9", "_private", "TypeScript", "py thon", "-", "9lives", ""]
)
def test_override_language_format_matches_the_canonical_identity(value: str) -> None:
    document = '{"overrides":[{"disable":["type.signature"],"languages":["' + value + '"]}]}'
    try:
        Language(value)
    except ValueError:
        with pytest.raises(ValidationError):
            Policy.model_validate_json(document)
    else:
        assert Policy.model_validate_json(document).overrides[0].languages == (value,)


def test_registered_non_ascii_language_filter_passes_membership() -> None:
    policy = Policy.model_validate_json(
        '{"overrides":[{"disable":["type.signature"],"languages":["caf\u00e9"]}]}'
    )
    with pytest.raises(AnalysisError, match="Unknown language filters: caf\u00e9"):
        registry().validate_policy_languages(policy)
    analyzers = AnalyzerRegistry()
    analyzers.register(_RegisteredLanguageAnalyzer())
    analyzers.validate_policy_languages(policy)


def test_public_analysis_entrypoints_reject_unknown_language_filters() -> None:
    policy = Policy.model_validate_json(
        '{"overrides":[{"disable":["type.signature"],"languages":["cobol"]}]}'
    )
    source = Source("app.py", b"value: int = 1\n", Language.PYTHON)
    with pytest.raises(AnalysisError, match="Unknown language filters: cobol"):
        assert registry().analyze(source, policy) == ()
    with pytest.raises(AnalysisError, match="Unknown language filters: cobol"):
        assert registry().analyze_sources((source,), policy) == ()
    with pytest.raises(AnalysisError, match="Unknown language filters: cobol"):
        assert registry().analyze_sources((), policy) == ()


def test_optimistic_projection_trusts_only_scoped_enables() -> None:
    scoped_enable = _selection(
        '{"preset":"minimal","overrides":[{"enable":["test.deletion"],"paths":["*.py"]}]}'
    )
    assert "test.deletion" in scoped_enable.disabled_everywhere()
    assert "test.deletion" not in scoped_enable.optimistic_disabled()
    scoped_disable = _selection(
        '{"preset":"minimal","overrides":[{"disable":["architecture.owner"],"paths":["*"]}]}'
    )
    assert "architecture.owner" not in scoped_disable.optimistic_disabled()
    assert "type.signature" in scoped_disable.optimistic_disabled()
    everywhere = _selection('{"checkers":{"test.deletion":{"enabled":false}}}')
    assert "test.deletion" in everywhere.optimistic_disabled()


def test_optimistic_language_projection_honours_language_filters() -> None:
    selection = _selection('{"overrides":[{"disable":["type.signature"],"languages":["python"]}]}')
    assert "type.signature" in selection.optimistic_disabled_for_language(Language.PYTHON)
    assert "type.signature" not in selection.optimistic_disabled_for_language(Language.GO)
    scoped_path = _selection(
        '{"preset":"minimal","overrides":[{"enable":["type.signature"],"paths":["app.py"]}]}'
    )
    assert "type.signature" not in scoped_path.optimistic_disabled_for_language(Language.PYTHON)
    assert "type.signature" not in scoped_path.optimistic_disabled()


def test_needs_semantics_follows_the_audited_source_scope() -> None:
    analyzer = {item.definition.language: item for item in builtin_analyzers()}[Language.PYTHON]
    policy = Policy.model_validate_json(
        '{"preset":"minimal","overrides":[{"disable":["imports.wildcard"]},'
        '{"enable":["unused.function"],"paths":["app.py"]}]}'
    )
    matching = Source("app.py", b"def _unused() -> int:\n    return 1\n", Language.PYTHON)
    other = Source("lib.py", b"def _unused() -> int:\n    return 1\n", Language.PYTHON)
    assert analyzer.needs_semantics(policy) is True
    assert analyzer.needs_semantics(policy, matching) is True
    assert analyzer.needs_semantics(policy, other) is False


def test_disabled_checkers_follow_the_audited_sources(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text(
        '{"preset":"minimal","overrides":[{"enable":["type.broad"],"paths":["payload.ts"]}]}'
    )
    (tmp_path / "payload.ts").write_text("type Payload = any;\n")
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert {(finding.path, finding.rule) for finding in report.findings} == {
        ("payload.ts", "type.broad")
    }
    assert "type.broad" not in report.disabled_checkers
    assert "type.signature" in report.disabled_checkers


def test_path_scoped_semantic_enable_prepares_evidence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text(
        '{"preset":"minimal","overrides":[{"disable":["imports.wildcard"]},'
        '{"enable":["unused.function"],"paths":["app.py"]}]}'
    )
    (tmp_path / "app.py").write_text("def _unused_helper() -> int:\n    return 1\n")
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert {(finding.path, finding.rule) for finding in report.findings} == {
        ("app.py", "unused.function")
    }


def test_disabled_checkers_exclude_rules_reported_in_this_run() -> None:
    selection = _selection('{"preset":"minimal"}')
    assert {"function_size", "type.contract", "test.deletion"} <= selection.disabled_checkers()
    reported = frozenset({"size.lines", "type.union", "test.deletion"})
    disclosed = selection.disabled_checkers((), reported)
    assert "function_size" not in disclosed
    assert "type.contract" not in disclosed
    assert "test.deletion" not in disclosed
    assert "type.signature" in disclosed


def _dump_once(
    policy: Policy,
    directory: Path,
    *,
    by_alias: bool = True,
    indent: int | None = None,
    exclude_none: bool = False,
) -> str:
    """Write one policy dump through the reviewed file seam and read the text back."""
    path = Path(directory / "policy.json")
    path.write_text(
        policy.model_dump_json(by_alias=by_alias, indent=indent, exclude_none=exclude_none)
    )
    return path.read_text()


def _assert_round_trip(
    policy: Policy,
    directory: Path,
    *,
    by_alias: bool = True,
    indent: int | None = None,
    exclude_none: bool = False,
) -> str:
    """Require a written policy to restore the same effective switches and text."""
    dumped = _dump_once(
        policy, directory, by_alias=by_alias, indent=indent, exclude_none=exclude_none
    )
    restored = Policy.model_validate_json(dumped)
    assert (
        _dump_once(restored, directory, by_alias=by_alias, indent=indent, exclude_none=exclude_none)
        == dumped
    )
    assert (
        CheckerSelection(restored).disabled_everywhere()
        == CheckerSelection(policy).disabled_everywhere()
    )
    return dumped


def test_written_policy_omits_implicit_switches_for_every_preset(tmp_path: Path) -> None:
    full = _assert_round_trip(Policy(), tmp_path)
    minimal = _assert_round_trip(Policy(preset="minimal"), tmp_path)
    parsed = _assert_round_trip(Policy.model_validate_json('{"preset":"minimal"}'), tmp_path)
    assert '"enabled"' not in full
    assert '"enabled"' not in minimal
    assert '"enabled"' not in parsed
    assert (
        "type.signature"
        in CheckerSelection(Policy.model_validate_json(minimal)).disabled_everywhere()
    )


def test_written_policy_preserves_explicit_switches(tmp_path: Path) -> None:
    enabled = Policy.model_validate_json(
        '{"preset":"minimal","checkers":{"type.broad":{"enabled":true}}}'
    )
    enabled_text = _assert_round_trip(enabled, tmp_path)
    assert '"enabled":true' in enabled_text.replace(" ", "")
    restored = Policy.model_validate_json(enabled_text)
    assert "enabled" in restored.checkers.type_broad.model_fields_set
    assert "type.broad" not in CheckerSelection(restored).disabled_everywhere()
    disabled = Policy.model_validate_json('{"checkers":{"type.broad":{"enabled":false}}}')
    disabled_text = _assert_round_trip(disabled, tmp_path)
    assert '"enabled":false' in disabled_text.replace(" ", "")
    assert (
        "type.broad"
        in CheckerSelection(Policy.model_validate_json(disabled_text)).disabled_everywhere()
    )


def test_written_policy_keeps_option_only_settings_implicit(tmp_path: Path) -> None:
    policy = Policy.model_validate_json(
        '{"preset":"minimal","checkers":{"function_size":{"lines":40}}}'
    )
    text = _assert_round_trip(policy, tmp_path)
    assert '"enabled"' not in text
    assert '"lines":40' in text.replace(" ", "")
    assert "size.lines" in CheckerSelection(Policy.model_validate_json(text)).disabled_everywhere()


def test_json_dump_variants_share_the_same_switch_contract(tmp_path: Path) -> None:
    policy = Policy(preset="minimal")
    for by_alias, indent, exclude_none in (
        (True, None, False),
        (False, None, False),
        (True, 2, True),
    ):
        text = _assert_round_trip(
            policy, tmp_path, by_alias=by_alias, indent=indent, exclude_none=exclude_none
        )
        assert '"enabled"' not in text
    dumped = policy.model_dump()
    assert Policy.model_validate(dumped).model_dump() == dumped
