"""Path matching behavior and bounded cache contract for policy consumers."""

import fnmatch

import pytest

from pluvy.policy import paths

_MATCH_CASES: tuple[tuple[str, tuple[str, ...], bool], ...] = (
    ("Src/x.py", ("src/*",), False),
    ("src/a/b/c.py", ("src/*",), True),
    ("src/app.py", ("src/*.py",), True),
    ("src/app.js", ("src/*.py",), False),
    ("src/a.py", ("src/?.py",), True),
    ("src/ab.py", ("src/?.py",), False),
    ("src/app.py", ("src/[abc]*",), True),
    ("src/dpp.py", ("src/[abc]*",), False),
    ("tests/x.py", ("src/*", "tests/*"), True),
    ("docs/x.md", ("src/*", "tests/*"), False),
    ("src/app.py", (), False),
)


def test_matches_caches_repeated_queries_with_a_bounded_store() -> None:
    paths.matches.cache_clear()
    value = "src/app.py"
    patterns = ("src/*",)
    assert paths.matches(value, patterns) is True
    assert paths.matches(value, patterns) is True
    info = paths.matches.cache_info()
    assert info.misses == 1
    assert info.hits == 1
    assert info.maxsize is not None
    assert info.maxsize > 0


@pytest.mark.parametrize(("value", "patterns", "expected"), _MATCH_CASES)
def test_matches_preserves_case_sensitive_shell_semantics(
    value: str, patterns: tuple[str, ...], expected: bool
) -> None:
    assert paths.matches(value, patterns) is expected


@pytest.mark.parametrize(("value", "patterns", "expected"), _MATCH_CASES)
def test_matches_agrees_with_fnmatchcase_reference(
    value: str, patterns: tuple[str, ...], expected: bool
) -> None:
    reference = any(fnmatch.fnmatchcase(value, pattern) for pattern in patterns)
    assert reference is expected
    assert paths.matches(value, patterns) is reference
