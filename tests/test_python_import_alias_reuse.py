"""Verify Python snapshot import-alias reuse keeps isolation and scoping behavior."""

import pytest
from tree_sitter import Node

from pluvy.diagnostics import Finding
from pluvy.engine import check, registry
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    ErasedType,
    ExternalProfile,
    ExternalSemanticsOptions,
)
from pluvy.languages.python import semantic_syntax
from pluvy.languages.python.import_aliases import ImportAliases
from pluvy.policy.models import Policy
from pluvy.source import Language, Source

_CALL_COUNTS = (1, 50, 200)


def _patch_import_aliases(monkeypatch: pytest.MonkeyPatch) -> list[ImportAliases]:
    constructed: list[ImportAliases] = []

    class _CountingImportAliases(ImportAliases):
        def __init__(self, nodes: tuple[Node, ...]) -> None:
            super().__init__(nodes)
            constructed.append(self)

    monkeypatch.setattr(semantic_syntax, "ImportAliases", _CountingImportAliases)
    return constructed


def _vendor_calls_source(call_count: int) -> Source:
    code = (
        "import vendor\n"
        "def read(v: str) -> int: return int(v)\n" + "x = read(vendor.fetch())\n" * call_count
    )
    return Source("src/calls.py", code.encode(), Language.PYTHON)


def _mixed_results_source(path: str, converted_calls: int) -> Source:
    code = (
        "from vendor import fetch\n"
        "def read(v: str) -> int: return int(v)\n"
        + "x = read(fetch())\n"
        * converted_calls
        + "raw = fetch()\n"
        "print(raw)\n"
    )
    return Source(path, code.encode(), Language.PYTHON)


def _boundary(findings: tuple[Finding, ...]) -> tuple[tuple[str, int, int, str], ...]:
    return tuple(
        (finding.path, finding.line, finding.column, finding.message)
        for finding in findings
        if finding.rule == "type.boundary"
    )


def test_adapter_import_aliases_construction_is_constant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    constructed = _patch_import_aliases(monkeypatch)
    policy = Policy(third_party_modules=("vendor",))
    counts: list[int] = []
    for call_count in _CALL_COUNTS:
        constructed.clear()
        findings = check(_vendor_calls_source(call_count), policy)
        assert _boundary(findings) == ()
        counts.append(len(constructed))
    assert counts == [1] * len(_CALL_COUNTS)


def test_session_keeps_import_aliases_per_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    constructed = _patch_import_aliases(monkeypatch)
    policy = Policy(third_party_modules=("vendor",))
    sources = (
        _mixed_results_source("first.py", 1),
        _mixed_results_source("second.py", 2),
    )
    baselines = {source.path: _boundary(check(source, policy)) for source in sources}
    constructed.clear()
    findings = registry().analyze_sources(sources, policy)
    combined = {
        source.path: _boundary(
            tuple(finding for finding in findings if finding.path == source.path)
        )
        for source in sources
    }
    assert combined == baselines
    assert len(constructed) == len(sources)
    assert len({id(aliases) for aliases in constructed}) == len(sources)


def test_separate_checks_construct_import_aliases_per_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    constructed = _patch_import_aliases(monkeypatch)
    policy = Policy(third_party_modules=("vendor",))
    source = _mixed_results_source("mixed.py", 1)
    first = _boundary(check(source, policy))
    second = _boundary(check(source, policy))
    assert (
        first
        == second
        == (
            (
                "mixed.py",
                4,
                1,
                "Convert the third-party result into a typed object at ingress",
            ),
        )
    )
    assert len(constructed) == 2


def _payload_policy() -> Policy:
    profile = ConfiguredExternalProfile(
        profile=ExternalProfile(
            schema_version=1,
            id="custom-payload",
            languages=("python",),
            declarations=(ErasedType(name="vendor.Payload"),),
        ),
        origin="external_semantics/custom.json",
    )
    return Policy(
        third_party_modules=("client",),
        external_semantics=ExternalSemanticsOptions(profiles=(profile,)),
    )


@pytest.mark.parametrize(
    ("name", "code", "expected"),
    [
        (
            "unshadowed",
            "import client\n"
            "from vendor import Payload\n"
            "\n"
            "def convert(raw: str) -> Payload:\n"
            "    raise NotImplementedError\n"
            "\n"
            "def use() -> None:\n"
            "    print(convert(client.fetch()))\n",
            (
                (
                    "unshadowed.py",
                    8,
                    19,
                    "Convert the third-party result into a typed object before returning it",
                ),
            ),
        ),
        (
            "parameter-shadow",
            "import client\n"
            "from vendor import Payload\n"
            "\n"
            "class Order:\n"
            "    pass\n"
            "\n"
            "def outer(Payload: type[Order]):\n"
            "    def convert(raw: str) -> Payload:\n"
            "        return Order()\n"
            "    print(convert(client.fetch()))\n",
            (),
        ),
        (
            "local-import-shadow",
            "import client\n"
            "from vendor import Payload\n"
            "\n"
            "class Order:\n"
            "    pass\n"
            "\n"
            "def outer():\n"
            "    from app.models import Order as Payload\n"
            "    def convert(raw: str) -> Payload:\n"
            "        return Order()\n"
            "    print(convert(client.fetch()))\n",
            (),
        ),
    ],
)
def test_import_alias_shadowing_preserves_boundary_findings(
    name: str, code: str, expected: tuple[tuple[str, int, int, str], ...]
) -> None:
    source = Source(f"{name}.py", code.encode(), Language.PYTHON)
    assert _boundary(check(source, _payload_policy())) == expected
