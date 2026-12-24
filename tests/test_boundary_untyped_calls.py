"""Boundary evidence untyped-call set is computed once and stays behavior-preserving."""

import sys
from dataclasses import dataclass, field
from types import BuiltinFunctionType, FrameType, MethodDescriptorType

import pytest

from pluvy.engine import check
from pluvy.languages.python.semantic_syntax import PythonSemanticSyntax
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Policy
from pluvy.semantics.boundaries import BoundaryEvidence
from pluvy.semantics.index import SemanticIndex
from pluvy.source import Language, Source

_STRUCTURAL_SOURCE = (
    "from vendor import Adapter, fetch, register, send\n"
    "class Payload:\n"
    "    value: int\n"
    "def callback(raw: dict[str, object]) -> int:\n"
    "    return 1\n"
    "def run() -> None:\n"
    "    adapter = Adapter[Payload](Payload)\n"
    "    first = fetch()\n"
    "    send(first)\n"
    "    register(callback)\n"
)

_BOUNDARY_CASES: tuple[tuple[str, str, tuple[tuple[int, int, str], ...]], ...] = (
    (
        "returned",
        "from vendor import fetch\ndef run() -> int:\n    return fetch()\n",
        ((3, 12, "Convert the third-party result into a typed object before returning it"),),
    ),
    (
        "ingress",
        "from vendor import fetch\ndef run() -> None:\n    result = fetch()\n    print(result)\n",
        ((3, 5, "Convert the third-party result into a typed object at ingress"),),
    ),
    (
        "converted",
        "from vendor import fetch\ndef run() -> int:\n"
        "    result = int(fetch())\n    print(result)\n    return result\n",
        (),
    ),
    (
        "specialized",
        "from vendor import Adapter\nclass Payload:\n    value: int\n"
        "adapter = Adapter[Payload](Payload)\nadapter.parse('input')\n",
        (),
    ),
    (
        "callback-raw",
        "from vendor import register\ndef callback(raw: dict[str, object]) -> int:\n"
        "    return 1\nregister(callback)\n",
        ((2, 14, "Convert callback input into a typed object at ingress"),),
    ),
    (
        "callback-converted",
        "from vendor import register\nclass Payload:\n    value: int\n"
        "def callback(raw: dict[str, object]) -> int:\n"
        "    payload = Payload(raw)\n    return payload.value\nregister(callback)\n",
        (),
    ),
    (
        "dict-carrier-outbound",
        "import vendor\ndef send(value: int) -> None:\n"
        "    payload: dict[str, object] = {'value': value}\n    vendor.send(payload)\n",
        (),
    ),
    (
        "dict-carrier-callback-return",
        "from vendor import register\ndef callback() -> dict[str, object]:\n"
        "    return {}\nregister(callback)\n",
        (),
    ),
)


def _index(source: Source) -> SemanticIndex:
    policy = Policy(third_party_modules=("vendor",))
    context = tree_parser(Language.PYTHON).parse(source, policy)
    return SemanticIndex(context, PythonSemanticSyntax())


@dataclass
class _DifferenceCalls:
    count: int = 0
    frames: set[str] = field(default_factory=set)


def _count_differences(index: SemanticIndex) -> tuple[BoundaryEvidence, _DifferenceCalls]:
    calls = _DifferenceCalls()

    def profiler(
        frame: FrameType, event: str, arg: BuiltinFunctionType | MethodDescriptorType
    ) -> None:
        calls.frames.add(frame.f_code.co_name)
        if (
            event == "c_call"
            and isinstance(arg, BuiltinFunctionType)
            and arg.__name__ == "difference"
        ):
            calls.count += 1

    sys.setprofile(profiler)
    try:
        evidence = BoundaryEvidence(index)
    finally:
        sys.setprofile(None)
    return evidence, calls


def test_boundary_evidence_computes_untyped_calls_with_one_difference() -> None:
    source = Source("sample.py", _STRUCTURAL_SOURCE.encode(), Language.PYTHON)
    evidence, calls = _count_differences(_index(source))
    assert calls.count == 1
    assert "__init__" in calls.frames
    assert isinstance(evidence.untyped_calls, frozenset)
    assert evidence.untyped_calls == evidence.calls.difference(evidence.typed_calls)
    assert len(evidence.typed_calls) == 1
    assert len(evidence.calls) == 4
    assert len(evidence.untyped_calls) == 3


@pytest.mark.parametrize(("name", "code", "expected"), _BOUNDARY_CASES)
def test_boundary_findings_match_head_reference(
    name: str, code: str, expected: tuple[tuple[int, int, str], ...]
) -> None:
    source = Source(f"{name}.py", code.encode(), Language.PYTHON)
    findings = check(source, Policy(third_party_modules=("vendor",)))
    boundary = tuple(
        (finding.line, finding.column, finding.message)
        for finding in findings
        if finding.rule == "type.boundary"
    )
    assert boundary == expected
