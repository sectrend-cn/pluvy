"""Inline comments do not disturb Python generic callback result inference."""

import pytest

from pluvy.analysis.session import AnalysisSession
from pluvy.diagnostics import Finding
from pluvy.engine import registry
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    EncoderApi,
    ExternalDeclaration,
    ExternalProfile,
    ExternalSemanticsOptions,
    TypeParameterFactory,
)
from pluvy.external_semantics.selection import DeclarationKey
from pluvy.policy.models import Policy
from pluvy.policy.validation import external_semantics_warnings
from pluvy.source import Language, Source

_ORIGIN = "external_semantics/custom.json"
_FACTORY_KEY: DeclarationKey = (_ORIGIN, "custom-typevar", 0)
_FACTORY_PREFIX = "from typing import Callable\nimport my_types\nR = my_types.TypeVar('R')\n"


def _configured(
    identifier: str,
    declarations: tuple[ExternalDeclaration, ...],
) -> ConfiguredExternalProfile:
    return ConfiguredExternalProfile(
        profile=ExternalProfile(
            schema_version=1,
            id=identifier,
            languages=("python",),
            declarations=declarations,
        ),
        origin=_ORIGIN,
    )


def _policy(*profiles: ConfiguredExternalProfile) -> Policy:
    return Policy(external_semantics=ExternalSemanticsOptions(profiles=profiles))


def _analyze(
    code: str,
    policy: Policy,
) -> tuple[tuple[Finding, ...], frozenset[DeclarationKey]]:
    source = Source("Use.py", code.encode(), Language.PYTHON)
    session = AnalysisSession(policy)
    findings = registry().analyze_sources((source,), policy, session=session)
    return findings, session.external_semantic_usage.matched()


_CALLBACK_CODES = (
    pytest.param(
        _FACTORY_PREFIX + "def transact(work: Callable[[], R]) -> R:\n"
        "    return work()\n"
        "transact(\n"
        "    # comment\n"
        "    lambda: None\n"
        ")\n",
        id="comment-before-argument",
    ),
    pytest.param(
        _FACTORY_PREFIX + "def transact(work: Callable[[], R]) -> R:\n"
        "    return work()\n"
        "transact(lambda: None  # comment\n"
        ")\n",
        id="comment-after-argument",
    ),
    pytest.param(
        _FACTORY_PREFIX + "def transact(work: Callable[[], # comment\n R]) -> R:\n"
        "    return work()\n"
        "transact(lambda: None)\n",
        id="comment-inside-callable-return",
    ),
    pytest.param(
        _FACTORY_PREFIX + "def transact(work: Callable[\n"
        "    # comment\n"
        "    [], R\n"
        "]) -> R:\n"
        "    return work()\n"
        "transact(lambda: None)\n",
        id="comment-before-callable-parameters",
    ),
    pytest.param(
        _FACTORY_PREFIX + "def transact(work: Callable[[], R] # note\n) -> R:\n"
        "    return work()\n"
        "transact(lambda: None)\n",
        id="comment-beside-parameter-list",
    ),
)


@pytest.mark.parametrize("code", _CALLBACK_CODES)
def test_inline_comments_keep_custom_type_parameter_factory_match(code: str) -> None:
    policy = _policy(
        _configured("custom-typevar", (TypeParameterFactory(call="my_types.TypeVar"),))
    )
    findings, matched = _analyze(code, policy)
    assert not any(finding.rule == "unused.return" for finding in findings)
    assert matched == frozenset({_FACTORY_KEY})
    assert external_semantics_warnings(policy, matched) == ()


def test_keyword_argument_after_comment_keeps_unresolved_fallback() -> None:
    policy = _policy(
        _configured("custom-typevar", (TypeParameterFactory(call="my_types.TypeVar"),))
    )
    code = _FACTORY_PREFIX + (
        "def transact(work: Callable[[], R]) -> R:\n"
        "    return work()\n"
        "transact(# comment\n"
        "    work=lambda: None)\n"
    )
    findings, matched = _analyze(code, policy)
    assert [finding.line for finding in findings if finding.rule == "unused.return"] == [6]
    assert matched == frozenset()
    warnings = external_semantics_warnings(policy, matched)
    assert [(warning.rule, warning.path, warning.line) for warning in warnings] == [
        ("policy.external_semantics", _ORIGIN, 1)
    ]
    assert "type_parameter_factory 'my_types.TypeVar'" in warnings[0].message


def test_comment_before_callable_parameters_retains_unresolved_fallback() -> None:
    policy = _policy(
        _configured("custom-typevar", (TypeParameterFactory(call="my_types.TypeVar"),))
    )
    code = _FACTORY_PREFIX + (
        "def transact(work: Callable[\n"
        "    # comment\n"
        "    [R], R\n"
        "]) -> R:\n"
        "    return work()\n"
        "transact(lambda: None)\n"
    )
    findings, matched = _analyze(code, policy)
    assert [finding.line for finding in findings if finding.rule == "unused.return"] == [9]
    assert matched == frozenset()
    warnings = external_semantics_warnings(policy, matched)
    assert [(warning.rule, warning.path, warning.line) for warning in warnings] == [
        ("policy.external_semantics", _ORIGIN, 1)
    ]
    assert "type_parameter_factory 'my_types.TypeVar'" in warnings[0].message


@pytest.mark.parametrize(
    ("call", "argument_count", "recognized"),
    [
        pytest.param(
            "codec.encode(x for x in items)",
            1,
            True,
            id="unparenthesized-one-argument",
        ),
        pytest.param(
            "codec.encode((x for x in items))",
            1,
            True,
            id="parenthesized-one-argument",
        ),
        pytest.param(
            "codec.encode(x for x in items)",
            2,
            False,
            id="unparenthesized-two-arguments",
        ),
        pytest.param(
            "codec.encode((x for x in items))",
            2,
            False,
            id="parenthesized-two-arguments",
        ),
    ],
)
def test_generator_expression_counts_as_one_encoder_argument(
    call: str,
    argument_count: int,
    recognized: bool,
) -> None:
    policy = _policy(
        _configured(
            "custom-python-codec",
            (EncoderApi(call="codec.encode", argument_count=argument_count),),
        )
    )
    findings, matched = _analyze(f"import codec\nvalue = {call}\n", policy)
    broad = tuple(finding for finding in findings if finding.rule == "type.broad")
    if recognized:
        assert len(broad) == 1
        assert "codec.encode" in broad[0].message
        assert matched == frozenset({(_ORIGIN, "custom-python-codec", 0)})
    else:
        assert broad == ()
        assert matched == frozenset()
