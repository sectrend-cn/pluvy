"""Python broad markers report once at annotations and stay broad outside them."""

import pytest

from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.models import Language, Policy, Source

_MARKERS = frozenset({"type.annotation", "type.broad", "type.assertion"})


def _findings(code: str, policy: Policy | None = None) -> tuple[Finding, ...]:
    selected = Policy() if policy is None else policy
    return check(Source("app.py", code.encode(), Language.PYTHON), selected)


def _markers(code: str, policy: Policy | None = None) -> list[tuple[str, int, int]]:
    return sorted(
        (finding.rule, finding.line, finding.column)
        for finding in _findings(code, policy)
        if finding.rule in _MARKERS
    )


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("from typing import Any\nvalue: Any = None\n", [("type.annotation", 2, 8)]),
        (
            "from typing import Any\n\ndef run(value: Any) -> None:\n    print(value)\n",
            [("type.annotation", 3, 16)],
        ),
        (
            "from typing import Any\n\ndef run() -> Any:\n    return None\n",
            [("type.annotation", 3, 14)],
        ),
        (
            "from typing import Annotated, Any\nvalue: Annotated[Any, 'meta'] = None\n",
            [("type.annotation", 2, 8)],
        ),
        (
            "from typing import Any, Optional\nvalue: Optional[Any] = None\n",
            [("type.annotation", 2, 8)],
        ),
        ('from typing import Any\nvalue: "Any" = None\n', [("type.annotation", 2, 8)]),
        (
            "import typing_extensions\nvalue: typing_extensions.Any = None\n",
            [("type.annotation", 2, 8)],
        ),
        ("from pydantic import JsonValue\nvalue: JsonValue = None\n", [("type.annotation", 2, 8)]),
        (
            "from typing import Any\nvalue: dict[str, Any] = {}\n",
            [("type.annotation", 2, 8)],
        ),
        (
            "from dataclasses import field\n"
            "from typing import Annotated, Any\n"
            "value: Annotated[Any, field()] = None\n",
            [("type.annotation", 3, 8)],
        ),
    ],
    ids=[
        "variable",
        "parameter",
        "return",
        "annotated",
        "optional",
        "forward",
        "typing-extensions",
        "pydantic",
        "generic-element",
        "annotated-metadata",
    ],
)
def test_annotation_positions_report_type_annotation_only(
    code: str, expected: list[tuple[str, int, int]]
) -> None:
    assert _markers(code) == expected


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("from typing import Any\nPayload = Any\n", [("type.broad", 2, 11)]),
        (
            "from typing import Any, cast\nraw = cast(Any, value)\n",
            [("type.assertion", 2, 7), ("type.broad", 2, 12)],
        ),
        (
            "from typing import Any\n\ndef run():\n    return Any\n",
            [("type.broad", 4, 12)],
        ),
        (
            "from typing import Any\n\ndef run(value=Any):\n    print(value)\n",
            [("type.broad", 3, 15)],
        ),
        ("from typing import Any\nvalues = [Any]\n", [("type.broad", 2, 11)]),
    ],
    ids=["alias-assignment", "cast-argument", "returned", "default-value", "list-literal"],
)
def test_markers_outside_annotations_keep_reporting_broad(
    code: str, expected: list[tuple[str, int, int]]
) -> None:
    assert _markers(code) == expected


_SERIALIZED_METADATA = (
    "from typing import Annotated, Any\n"
    "from pydantic import PlainSerializer\n"
    "value: Annotated[int, PlainSerializer(str, return_type=Any)] = 1\n"
)


def test_annotated_runtime_metadata_keeps_its_broad_marker() -> None:
    assert _markers(_SERIALIZED_METADATA) == [("type.broad", 3, 56)]


def test_annotated_type_position_and_metadata_report_separately_in_one_file() -> None:
    code = (
        "from typing import Annotated, Any\n"
        "from pydantic import PlainSerializer\n"
        "first: Annotated[Any, 1] = None\n"
        "second: Annotated[int, PlainSerializer(str, return_type=Any)] = 1\n"
    )
    assert _markers(code) == [("type.annotation", 3, 8), ("type.broad", 4, 57)]


def test_literal_arguments_stay_outside_the_annotation_reports() -> None:
    assert _markers("from typing import Any, Literal\nvalue: Literal[Any] = None\n") == [
        ("type.broad", 2, 16)
    ]
    assert _markers('from typing import Literal\nvalue: Literal["Any"] = None\n') == []


def test_generic_base_marker_reports_once_at_the_annotation() -> None:
    code = "from typing import Any\nvalue: Any[int] = None\n"
    assert _markers(code) == [("type.annotation", 2, 8)]


def test_no_type_check_call_still_reports_type_assertion() -> None:
    code = (
        "import typing\n"
        "from typing import Any\n"
        "\n"
        "@typing.no_type_check()\n"
        "def run(value: Any) -> Any:\n"
        "    return value\n"
    )
    assert _markers(code) == [
        ("type.annotation", 5, 16),
        ("type.annotation", 5, 24),
        ("type.assertion", 4, 2),
    ]


def test_checked_cast_still_reports_type_assertion() -> None:
    code = "from typing import cast\nraw = cast(int, value)\n"
    assert _markers(code) == [("type.assertion", 2, 7)]


def test_signature_and_wildcard_reports_are_not_annotations() -> None:
    assert _markers("def run(value):\n    return value\n") == []
    findings = _findings("def run(value):\n    return value\n")
    assert [(finding.rule, finding.line) for finding in findings] == [("type.signature", 1)]
    assert _markers("from example import *\n") == []
    assert [(finding.rule, finding.line) for finding in _findings("from example import *\n")] == [
        ("imports.wildcard", 1)
    ]


def test_annotation_once_keeps_json_serialization_broad() -> None:
    code = (
        "import json\nfrom typing import Any\nvalue: Any = None\n"
        "encoded = json.dumps({'count': 1})\n"
    )
    assert _markers(code) == [("type.annotation", 3, 8), ("type.broad", 4, 11)]


def test_library_input_annotation_stays_exempt_with_configured_boundary() -> None:
    code = (
        "import vendor\n"
        "from typing import Any\n"
        "\n"
        "class Payload:\n"
        "    pass\n"
        "\n"
        "def handler(payload: dict[str, Any]) -> None:\n"
        "    consume(Payload(payload))\n"
        "\n"
        "vendor.run(handler)\n"
    )
    assert _markers(code) == [("type.annotation", 7, 22)]
    assert _markers(code, Policy(third_party_modules=("vendor",))) == []
