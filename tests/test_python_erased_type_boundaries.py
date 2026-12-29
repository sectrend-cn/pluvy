"""Verify Python erased-type annotation and boundary behavior."""

import pytest

from pluvy.analysis.session import AnalysisSession
from pluvy.diagnostics import Finding
from pluvy.engine import registry
from pluvy.external_semantics.declarations import (
    ConfiguredExternalProfile,
    ErasedType,
    ExternalProfile,
    ExternalSemanticsOptions,
)
from pluvy.external_semantics.selection import DeclarationKey
from pluvy.policy.models import Policy
from pluvy.policy.validation import external_semantics_warnings
from pluvy.source import Language, Source

_ORIGIN = "external_semantics/custom.json"


def _configured(
    identifier: str,
    language: str,
    declarations: tuple[ErasedType, ...],
    origin: str = _ORIGIN,
) -> ConfiguredExternalProfile:
    return ConfiguredExternalProfile(
        profile=ExternalProfile(
            schema_version=1,
            id=identifier,
            languages=(language,),
            declarations=declarations,
        ),
        origin=origin,
    )


def _policy(
    *profiles: ConfiguredExternalProfile,
    disable: tuple[str, ...] = (),
    third_party: tuple[str, ...] = (),
) -> Policy:
    return Policy(
        third_party_modules=third_party,
        external_semantics=ExternalSemanticsOptions(
            disable_builtin_profiles=disable,
            profiles=profiles,
        ),
    )


def _analyze_sources(
    sources: tuple[Source, ...],
    policy: Policy,
) -> tuple[tuple[Finding, ...], frozenset[DeclarationKey]]:
    session = AnalysisSession(policy)
    findings = registry().analyze_sources(sources, policy, session=session)
    return findings, session.external_semantic_usage.matched()


def _analyze(
    filename: str,
    language: Language,
    code: str,
    policy: Policy,
) -> tuple[tuple[Finding, ...], frozenset[DeclarationKey]]:
    return _analyze_sources((Source(filename, code.encode(), language),), policy)


def _boundary(findings: tuple[Finding, ...]) -> tuple[Finding, ...]:
    return tuple(finding for finding in findings if finding.rule == "type.boundary")


def _annotations(findings: tuple[Finding, ...]) -> tuple[Finding, ...]:
    return tuple(finding for finding in findings if finding.rule == "type.annotation")


def _payload_profile() -> ConfiguredExternalProfile:
    return _configured(
        "custom-payload",
        "python",
        (ErasedType(name="vendor.Payload"),),
    )


def _payload_boundary_policy() -> Policy:
    return _policy(_payload_profile(), third_party=("client",))


def _box_terminal_profile() -> ConfiguredExternalProfile:
    return _configured(
        "custom-terminal",
        "python",
        (ErasedType(name="Box", evidence="terminal_name"),),
    )


def _json_value_terminal_policy() -> Policy:
    profile = _configured(
        "custom-json-value",
        "python",
        (ErasedType(name="JsonValue", evidence="terminal_name"),),
    )
    return _policy(profile, disable=("pydantic",))


def test_python_recovered_return_annotation_keeps_boundary_analysis_running() -> None:
    broken = (
        "import client\n"
        "\n"
        "def convert(data: str) -> list int[str]:\n"
        "    return [data]\n"
        "\n"
        "def use() -> None:\n"
        "    print(convert(client.fetch()))\n"
    )
    healthy = "import client\n\n\ndef use() -> None:\n    print(client.fetch())\n"
    findings, matched = _analyze_sources(
        (
            Source("Broken.py", broken.encode(), Language.PYTHON),
            Source("Healthy.py", healthy.encode(), Language.PYTHON),
        ),
        _policy(third_party=("client",)),
    )
    assert [(finding.path, finding.rule) for finding in findings] == [
        ("Healthy.py", "type.boundary")
    ]
    assert matched == frozenset()


def test_python_erased_return_type_requires_typed_conversion() -> None:
    code = (
        "import client\n"
        "from vendor import Payload\n"
        "\n"
        "class Order:\n"
        "    pass\n"
        "\n"
        "def convert(value: str) -> Payload:\n"
        "    return Payload(value)\n"
        "\n"
        "def build(value: str) -> Order:\n"
        "    return Order()\n"
        "\n"
        "def direct() -> None:\n"
        "    print(convert(client.fetch()))\n"
        "    print(build(client.fetch()))\n"
        "\n"
        "def assigned() -> None:\n"
        "    raw = client.fetch()\n"
        "    print(convert(raw))\n"
        "    typed = client.fetch()\n"
        "    print(build(typed))\n"
    )
    findings, matched = _analyze("Use.py", Language.PYTHON, code, _payload_boundary_policy())
    assert len(_boundary(findings)) == 2
    assert matched == frozenset({(_ORIGIN, "custom-payload", 0)})


@pytest.mark.parametrize(
    "return_type",
    ["Payload", "list[Payload]", '"Payload"', '"list[Payload]"'],
)
def test_python_nested_and_forward_erased_returns_require_conversion(return_type: str) -> None:
    code = (
        "import client\n"
        "from vendor import Payload\n"
        "\n"
        f"def convert(value: str) -> {return_type}:\n"
        "    raise NotImplementedError\n"
        "\n"
        "def direct() -> None:\n"
        "    print(convert(client.fetch()))\n"
        "\n"
        "def assigned() -> None:\n"
        "    raw = client.fetch()\n"
        "    print(convert(raw))\n"
    )
    findings, _ = _analyze("Use.py", Language.PYTHON, code, _payload_boundary_policy())
    assert len(_boundary(findings)) == 2


@pytest.mark.parametrize(
    ("import_line", "json_type"),
    [
        ("import pydantic", "pydantic.JsonValue"),
        ("from pydantic import JsonValue", "JsonValue"),
    ],
)
@pytest.mark.parametrize(
    ("disable", "expected"),
    [((), 2), (("pydantic",), 0)],
    ids=("enabled", "disabled"),
)
def test_python_pydantic_jsonvalue_return_requires_typed_conversion(
    import_line: str,
    json_type: str,
    disable: tuple[str, ...],
    expected: int,
) -> None:
    code = (
        "import client\n"
        f"{import_line}\n"
        "\n"
        f"def decode(raw: str) -> {json_type}:\n"
        "    return raw\n"
        "\n"
        "def direct() -> None:\n"
        "    print(decode(client.fetch()))\n"
        "\n"
        "def assigned() -> None:\n"
        "    raw = client.fetch()\n"
        "    print(decode(raw))\n"
    )
    findings, _ = _analyze(
        "Use.py",
        Language.PYTHON,
        code,
        _policy(disable=disable, third_party=("client",)),
    )
    assert len(_boundary(findings)) == expected


def test_python_typing_any_return_still_requires_typed_conversion() -> None:
    code = (
        "import client\n"
        "from typing import Any\n"
        "\n"
        "def convert(value: str) -> Any:\n"
        "    return value\n"
        "\n"
        "def direct() -> None:\n"
        "    print(convert(client.fetch()))\n"
        "\n"
        "def assigned() -> None:\n"
        "    raw = client.fetch()\n"
        "    print(convert(raw))\n"
    )
    findings, _ = _analyze("Use.py", Language.PYTHON, code, _policy(third_party=("client",)))
    assert len(_boundary(findings)) == 2


def test_python_terminal_erased_type_matches_written_alias_name() -> None:
    policy = _policy(_box_terminal_profile())
    code = "from pkg import Wire as Box\n\ndef read(data: Box) -> Box:\n    return data\n"
    findings, matched = _analyze("Use.py", Language.PYTHON, code, policy)
    assert len(_annotations(findings)) == 2
    assert matched == frozenset({(_ORIGIN, "custom-terminal", 0)})
    assert external_semantics_warnings(policy, matched) == ()


def test_python_terminal_erased_type_ignores_renamed_original_name() -> None:
    policy = _policy(_box_terminal_profile())
    code = "from pkg import Box as Wire\n\ndef read(data: Wire) -> Wire:\n    return data\n"
    findings, matched = _analyze("Use.py", Language.PYTHON, code, policy)
    assert _annotations(findings) == ()
    assert matched == frozenset()


def test_python_terminal_erased_type_matches_generic_and_forward_annotations() -> None:
    policy = _policy(_box_terminal_profile())
    code = 'from pkg import Wire as Box\n\ndef read(data: list[Box]) -> "Box":\n    return data\n'
    findings, matched = _analyze("Use.py", Language.PYTHON, code, policy)
    assert len(_annotations(findings)) == 2
    assert matched == frozenset({(_ORIGIN, "custom-terminal", 0)})
    assert external_semantics_warnings(policy, matched) == ()


@pytest.mark.parametrize(
    "return_type",
    [
        "Box.Order",
        '"Box.Order"',
        "list[Box.Order]",
        '"list[Box.Order]"',
        'list["Box.Order"]',
    ],
)
def test_python_module_alias_prefix_is_not_a_terminal_erased_type(return_type: str) -> None:
    code = (
        "import client\n"
        "import models as Box\n"
        "\n"
        f"def convert(data: str) -> {return_type}:\n"
        "    return Box.Order(data)\n"
        "\n"
        "def use() -> None:\n"
        "    print(convert(client.fetch()))\n"
    )
    findings, matched = _analyze(
        "Use.py",
        Language.PYTHON,
        code,
        _policy(_box_terminal_profile(), third_party=("client",)),
    )
    assert _annotations(findings) == ()
    assert _boundary(findings) == ()
    assert matched == frozenset()


@pytest.mark.parametrize(
    ("return_type", "expected"),
    [
        ("dict[str, Payload]", 2),
        ("tuple[Payload, ...]", 2),
        ("Optional[Payload]", 2),
        ("Annotated[Payload, 'meta']", 2),
        ("Payload | None", 2),
        ('"dict[str, Payload]"', 2),
        ("Order", 0),
        ('"Order"', 0),
    ],
)
def test_python_erased_return_containers_and_concrete_forwards(
    return_type: str, expected: int
) -> None:
    code = (
        "import client\n"
        "from typing import Annotated, Optional\n"
        "from vendor import Payload\n"
        "class Order:\n"
        "    pass\n"
        f"def convert(value: str) -> {return_type}:\n"
        "    raise NotImplementedError\n"
        "def direct() -> None:\n"
        "    print(convert(client.fetch()))\n"
        "def assigned() -> None:\n"
        "    raw = client.fetch()\n"
        "    print(convert(raw))\n"
    )
    findings, _ = _analyze("Use.py", Language.PYTHON, code, _payload_boundary_policy())
    assert len(_boundary(findings)) == expected


@pytest.mark.parametrize(
    ("import_line", "return_type"),
    [
        ("from vendor import Payload as Wire", "Wire"),
        ("import vendor as v", "v.Payload"),
        ("from vendor import Payload as Wire", '"dict[str, Wire]"'),
    ],
)
def test_python_erased_return_resolves_import_aliases(import_line: str, return_type: str) -> None:
    code = (
        "import client\n"
        f"{import_line}\n"
        f"def convert(value: str) -> {return_type}:\n"
        "    raise NotImplementedError\n"
        "def direct() -> None:\n"
        "    print(convert(client.fetch()))\n"
        "def assigned() -> None:\n"
        "    raw = client.fetch()\n"
        "    print(convert(raw))\n"
    )
    findings, _ = _analyze("Use.py", Language.PYTHON, code, _payload_boundary_policy())
    assert len(_boundary(findings)) == 2


@pytest.mark.parametrize("return_type", ["Box[int]", '"Box[int]"'])
def test_python_shadowed_generic_base_skips_terminal_match(return_type: str) -> None:
    code = (
        "import client\n"
        "def outer(Box):\n"
        f"    def convert(data: str) -> {return_type}:\n"
        "        return Box(data)\n"
        "    print(convert(client.fetch()))\n"
    )
    findings, matched = _analyze(
        "Use.py",
        Language.PYTHON,
        code,
        _policy(_box_terminal_profile(), third_party=("client",)),
    )
    assert not any("<local>" in finding.message for finding in findings)
    assert _annotations(findings) == ()
    assert _boundary(findings) == ()
    assert matched == frozenset()


@pytest.mark.parametrize(
    "return_type",
    [
        "(lambda Box: Box[int])",
        '"(lambda Box: Box[int])"',
        '(lambda Box: "Box[int]")',
        "(lambda Box: (lambda: Box[int]))",
    ],
)
def test_python_lambda_shadowed_generic_base_skips_terminal_match(return_type: str) -> None:
    code = (
        "import client\n"
        f"def convert(data: str) -> {return_type}:\n"
        "    raise NotImplementedError\n"
        "def use() -> None:\n"
        "    print(convert(client.fetch()))\n"
    )
    findings, matched = _analyze(
        "Use.py",
        Language.PYTHON,
        code,
        _policy(_box_terminal_profile(), third_party=("client",)),
    )
    assert not any("<local>" in finding.message for finding in findings)
    assert _annotations(findings) == ()
    assert _boundary(findings) == ()
    assert matched == frozenset()


@pytest.mark.parametrize("return_type", ["Box[Payload]", '"Box[Payload]"'])
def test_python_shadowed_generic_base_still_matches_type_argument_evidence(
    return_type: str,
) -> None:
    profile = _configured(
        "custom-shadowed-argument",
        "python",
        (
            ErasedType(name="Box", evidence="terminal_name"),
            ErasedType(name="vendor.Payload"),
        ),
    )
    code = (
        "import client\n"
        "from vendor import Payload\n"
        "def outer(Box):\n"
        f"    def convert(data: str) -> {return_type}:\n"
        "        raise NotImplementedError\n"
        "    print(convert(client.fetch()))\n"
    )
    findings, matched = _analyze(
        "Use.py",
        Language.PYTHON,
        code,
        _policy(profile, third_party=("client",)),
    )
    assert [finding.message for finding in _annotations(findings)] == [
        "Preserve a concrete contract instead of Payload"
    ]
    assert matched == frozenset({(_ORIGIN, "custom-shadowed-argument", 1)})
    assert not any("<local>" in finding.message for finding in findings)


@pytest.mark.parametrize(
    ("import_line", "return_type"),
    [
        ("import app.models", "app.models.Order"),
        ("from app import models as m", "m.Order"),
        ("import app.models", '"app.models.Order"'),
    ],
)
def test_python_qualified_receiver_evidence_still_requires_conversion(
    import_line: str, return_type: str
) -> None:
    profile = _configured(
        "custom-qualified-receiver",
        "python",
        (ErasedType(name="app.models"),),
    )
    code = (
        "import client\n"
        f"{import_line}\n"
        f"def convert(data: str) -> {return_type}:\n"
        "    raise NotImplementedError\n"
        "def use() -> None:\n"
        "    print(convert(client.fetch()))\n"
    )
    findings, matched = _analyze(
        "Use.py",
        Language.PYTHON,
        code,
        _policy(profile, third_party=("client",)),
    )
    assert [finding.message for finding in _annotations(findings)] == [
        "Preserve a concrete contract instead of models"
    ]
    assert len(_boundary(findings)) == 1
    assert matched == frozenset({(_ORIGIN, "custom-qualified-receiver", 0)})


@pytest.mark.parametrize(
    "return_type",
    [
        "Box[int].Order",
        "Envelope[int].Box.Order",
        "list[Box[int].Order]",
        "(Box  # module alias\n).Order",
        "(Box[int]).Order",
        "((Box)).Order",
        '"Box[int].Order"',
        "Box[int].Order[str]",
        "Box.Order[int]",
        "A[int].B[j].C",
        "((Box  # comment\n))[int].Order",
    ],
)
def test_python_generic_member_prefix_is_not_a_terminal_erased_type(return_type: str) -> None:
    code = (
        "import client\n"
        "from models import Envelope as Box\n"
        "\n"
        f"def convert(data: str) -> {return_type}:\n"
        "    return Box.Order(data)\n"
        "\n"
        "def use() -> None:\n"
        "    print(convert(client.fetch()))\n"
    )
    findings, matched = _analyze(
        "Use.py",
        Language.PYTHON,
        code,
        _policy(_box_terminal_profile(), third_party=("client",)),
    )
    assert _annotations(findings) == ()
    assert _boundary(findings) == ()
    assert matched == frozenset()


def test_python_generic_member_records_only_erased_type_argument() -> None:
    profile = _configured(
        "custom-member-argument",
        "python",
        (
            ErasedType(name="vendor.Payload"),
            ErasedType(name="Box", evidence="terminal_name"),
        ),
    )
    code = (
        "import client\n"
        "from models import Envelope as Box\n"
        "from vendor import Payload\n"
        "\n"
        "def convert(data: str) -> Box[Payload].Order:\n"
        "    return Box.Order(data)\n"
        "\n"
        "def use() -> None:\n"
        "    print(convert(client.fetch()))\n"
    )
    findings, matched = _analyze(
        "Use.py",
        Language.PYTHON,
        code,
        _policy(profile, third_party=("client",)),
    )
    annotations = _annotations(findings)
    assert [(finding.line, finding.column) for finding in annotations] == [(5, 31)]
    assert annotations[0].message == "Preserve a concrete contract instead of Payload"
    assert matched == frozenset({(_ORIGIN, "custom-member-argument", 0)})


def test_python_generic_member_qualified_receiver_still_requires_conversion() -> None:
    profile = _configured(
        "custom-member-qualified-receiver",
        "python",
        (ErasedType(name="models.Envelope"),),
    )
    code = (
        "import client\n"
        "from models import Envelope as Box\n"
        "\n"
        "def convert(data: str) -> Box[int].Order:\n"
        "    return Box.Order(data)\n"
        "\n"
        "def use() -> None:\n"
        "    print(convert(client.fetch()))\n"
    )
    findings, matched = _analyze(
        "Use.py",
        Language.PYTHON,
        code,
        _policy(profile, third_party=("client",)),
    )
    assert [(finding.line, finding.column) for finding in _annotations(findings)] == [(4, 27)]
    assert _annotations(findings)[0].message == "Preserve a concrete contract instead of Envelope"
    assert len(_boundary(findings)) == 1
    assert matched == frozenset({(_ORIGIN, "custom-member-qualified-receiver", 0)})


def test_python_generic_member_terminal_message_names_written_member() -> None:
    profile = _configured(
        "custom-member-terminal",
        "python",
        (ErasedType(name="Order", evidence="terminal_name"),),
    )
    code = (
        "import client\n"
        "from models import Envelope as Box\n"
        "\n"
        "def convert(data: str) -> Box[int].Order:\n"
        "    return Box.Order(data)\n"
        "\n"
        "def use() -> None:\n"
        "    print(convert(client.fetch()))\n"
    )
    findings, matched = _analyze(
        "Use.py",
        Language.PYTHON,
        code,
        _policy(profile, third_party=("client",)),
    )
    annotations = _annotations(findings)
    assert [finding.message for finding in annotations] == [
        "Preserve a concrete contract instead of Order"
    ]
    assert len(_boundary(findings)) == 1
    assert matched == frozenset({(_ORIGIN, "custom-member-terminal", 0)})


@pytest.mark.parametrize(
    ("return_type", "expected"),
    [
        ("Box[int].Any", "Preserve a concrete contract instead of Any"),
        ("Box[int].object", "Preserve a concrete contract instead of object"),
        ("Box[int].list", "Supply concrete element types for list"),
    ],
)
def test_python_generic_member_terminal_broad_and_bare_messages(
    return_type: str, expected: str
) -> None:
    code = (
        "import client\n"
        "from models import Envelope as Box\n"
        "\n"
        f"def convert(data: str) -> {return_type}:\n"
        "    raise NotImplementedError\n"
        "\n"
        "def use() -> None:\n"
        "    print(convert(client.fetch()))\n"
    )
    findings, matched = _analyze(
        "Use.py",
        Language.PYTHON,
        code,
        _policy(_box_terminal_profile(), third_party=("client",)),
    )
    assert [finding.message for finding in _annotations(findings)] == [expected]
    assert matched == frozenset()


def test_python_member_type_annotation_anchors_final_segment_and_changed_lines() -> None:
    code = (
        "class Envelope[T]:\n"
        "    class Order: pass\n"
        "    class JsonValue: pass\n"
        "\n"
        "class Record:\n"
        "    value: Envelope[\n"
        "        int\n"
        "    ].JsonValue\n"
    )
    policy = _json_value_terminal_policy()
    findings, _ = _analyze("Use.py", Language.PYTHON, code, policy)
    assert [
        (finding.line, finding.column, finding.message) for finding in _annotations(findings)
    ] == [(8, 7, "Preserve a concrete contract instead of JsonValue")]
    for changed_line, expected_count in ((8, 1), (6, 0)):
        changed, _ = _analyze_sources(
            (
                Source(
                    "Use.py",
                    code.encode(),
                    Language.PYTHON,
                    changed_lines=frozenset({changed_line}),
                ),
            ),
            policy,
        )
        assert len(_annotations(changed)) == expected_count


def test_python_nested_member_type_annotation_anchors_final_segment() -> None:
    code = "class Record:\n    value: Outer[\n        int\n    ].Inner.JsonValue\n"
    policy = _json_value_terminal_policy()
    findings, _ = _analyze("Use.py", Language.PYTHON, code, policy)
    assert [
        (finding.line, finding.column, finding.message) for finding in _annotations(findings)
    ] == [(4, 13, "Preserve a concrete contract instead of JsonValue")]
    for changed_line, expected_count in ((3, 0), (4, 1)):
        changed, _ = _analyze_sources(
            (
                Source(
                    "Use.py",
                    code.encode(),
                    Language.PYTHON,
                    changed_lines=frozenset({changed_line}),
                ),
            ),
            policy,
        )
        assert len(_annotations(changed)) == expected_count


def test_python_single_line_member_type_annotation_anchors_final_segment() -> None:
    code = (
        "class Envelope[T]:\n"
        "    class JsonValue: pass\n"
        "\n"
        "class Record:\n"
        "    value: Envelope[int].JsonValue\n"
    )
    findings, _ = _analyze("Use.py", Language.PYTHON, code, _json_value_terminal_policy())
    assert [
        (finding.line, finding.column, finding.message) for finding in _annotations(findings)
    ] == [(5, 26, "Preserve a concrete contract instead of JsonValue")]


def test_python_multiline_member_type_erased_return_requires_typed_conversion() -> None:
    code = (
        "import client\n"
        "from models import Envelope\n"
        "\n"
        "def convert(data: str) -> Envelope[\n"
        "    int\n"
        "].JsonValue:\n"
        "    return client.fetch()\n"
        "\n"
        "def use() -> None:\n"
        "    print(convert('input'))\n"
    )
    profile = _configured(
        "custom-json-value",
        "python",
        (ErasedType(name="JsonValue", evidence="terminal_name"),),
    )
    findings, matched = _analyze(
        "Use.py",
        Language.PYTHON,
        code,
        _policy(profile, disable=("pydantic",), third_party=("client",)),
    )
    assert [
        (finding.line, finding.column, finding.message) for finding in _annotations(findings)
    ] == [(6, 3, "Preserve a concrete contract instead of JsonValue")]
    assert len(_boundary(findings)) == 1
    assert matched == frozenset({(_ORIGIN, "custom-json-value", 0)})


def test_python_member_type_annotation_keeps_receiver_before_terminal() -> None:
    code = "class Record:\n    value: Container[object].list\n"
    findings, _ = _analyze("Use.py", Language.PYTHON, code, _policy())
    assert [
        (finding.line, finding.column, finding.message) for finding in _annotations(findings)
    ] == [
        (2, 22, "Preserve a concrete contract instead of object"),
        (2, 30, "Supply concrete element types for list"),
    ]


@pytest.mark.parametrize(
    "annotation",
    ["vendor.Box.JsonValue", '"Envelope[int].JsonValue"'],
    ids=("attribute", "forward"),
)
def test_python_member_type_control_anchor_keeps_expression_or_string(annotation: str) -> None:
    code = f"class Envelope[T]:\n    pass\n\nclass Record:\n    value: {annotation}\n"
    findings, _ = _analyze("Use.py", Language.PYTHON, code, _json_value_terminal_policy())
    assert [
        (finding.line, finding.column, finding.message) for finding in _annotations(findings)
    ] == [(5, 12, "Preserve a concrete contract instead of JsonValue")]


_LONG_UNION = " | ".join([*(f"Event{index}" for index in range(349)), "JsonValue"])


@pytest.mark.parametrize(
    ("prefix", "suffix", "policy", "line", "boundary"),
    [
        (
            "from pydantic import JsonValue\n\ndef handle(event: ",
            ") -> None:\n    pass\n",
            Policy(),
            3,
            False,
        ),
        (
            "import client\nfrom pydantic import JsonValue\n\ndef convert(raw: str) -> ",
            ":\n    return raw\n\nprint(convert(client.fetch()))\n",
            _policy(third_party=("client",)),
            4,
            True,
        ),
    ],
    ids=("parameter", "converter"),
)
def test_python_long_union_annotation_avoids_recursion(
    prefix: str, suffix: str, policy: Policy, line: int, boundary: bool
) -> None:
    code = f"{prefix}{_LONG_UNION}{suffix}"
    findings, _ = _analyze("Use.py", Language.PYTHON, code, policy)
    column = code.splitlines()[line - 1].index("JsonValue") + 1
    assert [(f.line, f.column, f.message) for f in _annotations(findings)] == [
        (line, column, "Preserve a concrete contract instead of JsonValue")
    ]
    expected = (
        [(7, 15, "Convert the third-party result into a typed object before returning it")]
        if boundary
        else []
    )
    assert [(f.line, f.column, f.message) for f in _boundary(findings)] == expected
