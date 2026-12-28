"""Corpus coverage and quality contract for every evaluable diagnostic."""

from functools import cache
from pathlib import Path

import pytest

from pluvy.benchmark.corpus import (
    BenchmarkCase,
    CaseKind,
    CaseManifest,
    CaseSources,
    CorpusError,
    ExpectedFinding,
    case_sources,
    corpus_cases,
    evaluable_rules,
    registered_rules,
)
from pluvy.policy.validation import POLICY_WARNING_RULES

_CORPUS = Path(__file__).resolve().parents[1] / "benchmarks" / "corpus"
_MANIFEST_NAME = "case.json"


@cache
def _cases() -> tuple[BenchmarkCase, ...]:
    return corpus_cases(_CORPUS)


@cache
def _sources(case: BenchmarkCase) -> CaseSources:
    return case_sources(case.case_id, case.root, case.baseline)


def _pair_kinds() -> dict[str, set[CaseKind]]:
    kinds: dict[str, set[CaseKind]] = {}
    for case in _cases():
        kinds.setdefault(case.pair, set()).add(case.kind)
    return kinds


def _case_id(case: BenchmarkCase) -> str:
    return case.case_id


def _kind_cases(kind: CaseKind) -> tuple[BenchmarkCase, ...]:
    return tuple(case for case in _cases() if case.kind is kind)


def _analyzer_bad_cases() -> tuple[BenchmarkCase, ...]:
    return tuple(
        case for case in _kind_cases(CaseKind.BAD) if case.expected[0].rule in registered_rules()
    )


def _case_directory(case: BenchmarkCase) -> Path:
    return _CORPUS / case.pair / case.kind.value


def _require_expected(case: BenchmarkCase, expected: ExpectedFinding) -> None:
    """Require one label to pass the production validation seam unchanged."""
    assert _sources(case).validate(expected) == expected


def test_every_evaluable_diagnostic_has_one_complete_bad_and_good_case() -> None:
    covered = sorted(
        pair for pair, kinds in _pair_kinds().items() if kinds == {CaseKind.BAD, CaseKind.GOOD}
    )
    assert covered == sorted(evaluable_rules())


def test_run_level_diagnostics_are_evaluated_as_change_cases() -> None:
    for case in _cases():
        if case.pair in registered_rules() or case.pair in POLICY_WARNING_RULES:
            assert case.baseline is None, case.case_id
            assert case.root == _case_directory(case)
        else:
            assert case.baseline == _case_directory(case) / "before", case.case_id
            assert case.root == _case_directory(case) / "after"


def test_case_ids_follow_the_pair_and_kind_directories() -> None:
    for case in _cases():
        assert case.case_id == f"{case.pair}/{case.kind.value}"
        assert case.root.is_relative_to(_case_directory(case))
        assert case.root.is_dir()


def test_cases_are_unique_and_deterministically_ordered() -> None:
    identifiers = [case.case_id for case in _cases()]
    assert identifiers == sorted(identifiers)
    assert len(identifiers) == len(set(identifiers))


def test_each_pair_holds_exactly_one_bad_and_one_good_case() -> None:
    for pair, kinds in _pair_kinds().items():
        assert kinds == {CaseKind.BAD, CaseKind.GOOD}, pair


@pytest.mark.parametrize("case", _kind_cases(CaseKind.BAD), ids=_case_id)
def test_bad_cases_declare_their_own_pair_diagnostic(case: BenchmarkCase) -> None:
    assert case.pair in {expected.rule for expected in case.expected}


@pytest.mark.parametrize("case", _kind_cases(CaseKind.GOOD), ids=_case_id)
def test_good_cases_declare_no_expected_findings(case: BenchmarkCase) -> None:
    assert case.expected == ()


@pytest.mark.parametrize("case", _cases(), ids=_case_id)
def test_expected_findings_point_inside_the_selected_source(case: BenchmarkCase) -> None:
    for expected in case.expected:
        _require_expected(case, expected)


@pytest.mark.parametrize("case", _analyzer_bad_cases(), ids=_case_id)
def test_unselected_expected_paths_are_rejected(case: BenchmarkCase) -> None:
    declared = case.expected[0]
    unselected = ExpectedFinding(
        path=_MANIFEST_NAME, line=1, rule=declared.rule, severity=declared.severity
    )
    assert (case.root / unselected.path).is_file()
    with pytest.raises(CorpusError, match="outside the selected sources"):
        validated = _sources(case).validate(unselected)
        pytest.fail(f"an unselected path was accepted as {validated!r}")


@pytest.mark.parametrize("case", _cases(), ids=_case_id)
def test_manifests_restate_the_loaded_case_strictly(case: BenchmarkCase) -> None:
    text = (_case_directory(case) / _MANIFEST_NAME).read_text(encoding="utf-8")
    manifest = CaseManifest.model_validate_json(text)
    assert manifest.version == 1
    assert manifest.kind is case.kind
    assert manifest.pair == case.pair
    assert manifest.expected == case.expected


def _valid_external_profile(profile_id: str = "custom-source") -> str:
    return (
        '{"schema_version":1,"id":"' + profile_id + '","languages":["java"],"declarations":'
        '[{"kind":"sibling_method_reference","annotation":"app.CustomSource",'
        '"argument":"value"}]}'
    )


def _field_consumer_profile(profile_id: str = "custom-source") -> str:
    return (
        '{"schema_version":1,"id":"' + profile_id + '","languages":["go"],"declarations":'
        '[{"kind":"field_consumer","call":"k8s.io/apimachinery/pkg/runtime/'
        'DefaultUnstructuredConverter.ToUnstructured","consumption":"json"}]}'
    )


def _encoder_api_profile(profile_id: str = "custom-source") -> str:
    return (
        '{"schema_version":1,"id":"' + profile_id + '","languages":["java"],"declarations":'
        '[{"kind":"encoder_api","call":"example.Codec.encode","argument_count":1}]}'
    )


def _write_external_semantics_case(
    root: Path, manifest_path: str, profile_path: str | None, profile: str
) -> None:
    case_root = root / "policy.external_semantics"
    (case_root / ".pluvy" / "external_semantics").mkdir(parents=True)
    (case_root / ".pluvy" / "pluvy.json").write_text(
        '{"version": 2, "include": ["src/*"]}', encoding="utf-8"
    )
    (case_root / "src").mkdir()
    (case_root / "src" / "E.java").write_text("class E {}", encoding="utf-8")
    (case_root / _MANIFEST_NAME).write_text(
        '{"version": 1, "kind": "bad", "pair": "policy.external_semantics", "expected": ['
        f'{{"path": "{manifest_path}", "line": 1, "rule": "policy.external_semantics", '
        '"severity": "warning"}]}',
        encoding="utf-8",
    )
    if profile_path is not None:
        target = case_root / profile_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(profile, encoding="utf-8")


@pytest.mark.parametrize(
    "profile",
    [
        pytest.param(_valid_external_profile(), id="sibling-method-reference"),
        pytest.param(_field_consumer_profile(), id="field-consumer"),
        pytest.param(_encoder_api_profile(), id="encoder-api"),
    ],
)
def test_corpus_accepts_external_semantics_profile_warnings(
    tmp_path: Path,
    profile: str,
) -> None:
    path = ".pluvy/external_semantics/custom-source.json"
    _write_external_semantics_case(tmp_path, path, path, profile)

    cases = corpus_cases(tmp_path)

    assert cases[0].expected == (
        ExpectedFinding(path=path, line=1, rule="policy.external_semantics", severity="warning"),
    )


@pytest.mark.parametrize(
    ("manifest_path", "profile_path", "profile", "match"),
    [
        (
            ".pluvy/pluvy.json",
            ".pluvy/external_semantics/custom-source.json",
            _valid_external_profile(),
            "must target",
        ),
        (
            ".pluvy/external_semantics/nested/custom-source.json",
            ".pluvy/external_semantics/nested/custom-source.json",
            _valid_external_profile(),
            "must target",
        ),
        (
            ".pluvy/external_semantics/Bad.json",
            ".pluvy/external_semantics/Bad.json",
            _valid_external_profile("bad"),
            "must target",
        ),
        (
            ".pluvy/external_semantics/custom-source.json",
            ".pluvy/external_semantics/custom-source.json",
            _valid_external_profile("other"),
            "does not match",
        ),
        (
            ".pluvy/external_semantics/custom-source.json",
            ".pluvy/external_semantics/custom-source.json",
            "{}",
            "invalid external semantic profile",
        ),
    ],
)
def test_corpus_rejects_invalid_external_semantics_profile_labels(
    tmp_path: Path, manifest_path: str, profile_path: str, profile: str, match: str
) -> None:
    _write_external_semantics_case(tmp_path, manifest_path, profile_path, profile)

    with pytest.raises(CorpusError, match=match):
        cases = corpus_cases(tmp_path)
        pytest.fail(f"corpus unexpectedly loaded {len(cases)} cases")


def test_corpus_rejects_missing_external_semantics_profile_target(tmp_path: Path) -> None:
    path = ".pluvy/external_semantics/custom-source.json"
    _write_external_semantics_case(tmp_path, path, None, "{}")

    with pytest.raises(CorpusError, match="expected path does not exist"):
        cases = corpus_cases(tmp_path)
        pytest.fail(f"corpus unexpectedly loaded {len(cases)} cases")
