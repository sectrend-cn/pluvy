"""Python annotation and recovery contracts on the common tree-sitter context."""

import pytest

from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.policy.models import Policy
from pluvy.source import Language, Source


def _findings(code: str) -> tuple[Finding, ...]:
    return check(Source("app.py", code.encode("utf-8"), Language.PYTHON), Policy())


def _rule_findings(code: str, *rules: str) -> tuple[Finding, ...]:
    return tuple(finding for finding in _findings(code) if finding.rule in rules)


@pytest.mark.parametrize(
    ("annotation", "column"),
    [
        ('"\\x41ny"', 8),
        ('"\\u0041ny"', 8),
        ('"dict[str, " "object]"', 8),
        ('list["object"]', 13),
        ('"list[\\"object\\"]"', 8),
        ('"dict[str, object]"', 8),
        ('r"dict[str, object]"', 8),
        ('"""dict[str, object]"""', 8),
        ('"Annotated[object, 1]"', 8),
        ('"Callable[..., int]"', 8),
    ],
)
def test_forward_annotation_forms_preserve_contract_checks(annotation: str, column: int) -> None:
    findings = _findings(f"value: {annotation}\n")
    annotations = tuple(finding for finding in findings if finding.rule == "type.annotation")
    assert len(annotations) == 1
    assert annotations[0].line == 1
    assert annotations[0].column == column


@pytest.mark.parametrize(
    "annotation",
    [
        'Literal["Any"]',
        'Annotated[int, "object"]',
        '"Literal[\\"Any\\"]"',
        '"Annotated[int, \\"object\\"]"',
        'dict[str, "用户"]',
        '"Callable[[int, str], bool]"',
        '"Callable[[int], bool]"',
    ],
)
def test_annotation_values_and_concrete_forward_types_are_not_erasure(annotation: str) -> None:
    assert not any(
        finding.rule == "type.annotation" for finding in _findings(f"value: {annotation}")
    )


@pytest.mark.parametrize(
    "annotation",
    [
        '"list["',
        '"x = 1"',
        '"int = 1"',
        '"int; str"',
        '""',
        '"int;"',
        '"int; "',
        '"int; # comment"',
        '"int ;"',
        '"a if b else c;"',
    ],
)
def test_invalid_forward_annotations_are_reported(annotation: str) -> None:
    annotations = tuple(
        finding
        for finding in _findings(f"value: {annotation}")
        if finding.rule == "type.annotation"
    )
    assert len(annotations) == 1
    assert annotations[0].message == "Invalid forward type annotation"
    assert (annotations[0].line, annotations[0].column) == (1, 8)


@pytest.mark.parametrize(
    "annotation",
    [
        'Literal["a;b"]',
        "\"Literal['a;b']\"",
        "f'a;{b}'",
        "\"f'a;{b}'\"",
        '"int # note"',
    ],
)
def test_forward_annotations_with_embedded_semicolons_remain_valid(annotation: str) -> None:
    assert not _findings(f"value: {annotation}\n")


def test_async_signature_preserves_parameter_order_and_receiver_exemption() -> None:
    code = "async def run(self, first, /, second=1, *args, third, **kwargs):\n    pass\n"
    signatures = tuple(finding for finding in _findings(code) if finding.rule == "type.signature")
    assert len(signatures) == 1
    assert signatures[0].message == (
        "Declare concrete interface types: first, second, third, args, kwargs, return"
    )
    assert (signatures[0].line, signatures[0].column) == (1, 1)


def test_annotation_and_escape_locations_use_utf8_columns() -> None:
    code = "from typing import Any as Payload\n名字: Payload = None\n"
    findings = tuple(
        finding for finding in _findings(code) if finding.rule in {"type.annotation", "type.broad"}
    )
    assert {(finding.rule, finding.line, finding.column) for finding in findings} == {
        ("type.annotation", 2, 9),
        ("type.broad", 2, 9),
    }


def test_recovered_python_keeps_independent_annotation_checks(
    caplog: pytest.LogCaptureFixture,
) -> None:
    findings = _findings("value: object = None\ndef broken(:\n")
    assert any(finding.rule == "type.annotation" and finding.line == 1 for finding in findings)
    assert "syntax warning" in caplog.text


def test_type_comments_do_not_disable_python_tree_checks() -> None:
    findings = _findings("value: object = None # type: object\n")
    assert any(finding.rule == "type.annotation" for finding in findings)


def test_parenthesized_annotation_reports_inner_expression_location() -> None:
    annotations = tuple(
        finding for finding in _findings("value: (object)") if finding.rule == "type.annotation"
    )
    assert len(annotations) == 1
    assert annotations[0].column == 9


def test_parenthesized_generic_arguments_anchor_inner_markers() -> None:
    code = "from typing import Any\nv: tuple[(Any), (Any)]\n"
    annotations = _rule_findings(code, "type.annotation")
    broad = _rule_findings(code, "type.broad")
    assert [(finding.line, finding.column) for finding in annotations] == [(2, 11), (2, 18)]
    assert [(finding.line, finding.column) for finding in broad] == [(2, 11), (2, 18)]


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (
            "from typing import List\nv: tuple[(list), (dict)]\n",
            [
                (2, 11, "Supply concrete element types for list"),
                (2, 19, "Supply concrete element types for dict"),
            ],
        ),
        (
            "from typing import Callable\nv: tuple[(Callable)[..., int], (Callable)[..., str]]\n",
            [
                (2, 11, "Preserve Callable parameter types instead of ellipsis"),
                (2, 33, "Preserve Callable parameter types instead of ellipsis"),
            ],
        ),
        (
            "from typing import Any\nv: tuple[(Any)[int], (Any)[str]]\n",
            [
                (2, 11, "Preserve a concrete contract instead of Any"),
                (2, 23, "Preserve a concrete contract instead of Any"),
            ],
        ),
    ],
)
def test_parenthesized_generic_bases_anchor_unwrapped_names(
    code: str, expected: list[tuple[int, int, str]]
) -> None:
    annotations = _rule_findings(code, "type.annotation")
    assert [(finding.line, finding.column, finding.message) for finding in annotations] == expected


def test_multiline_parenthesized_annotation_anchors_marker_line() -> None:
    code = "class C:\n    v: tuple[(\n        object\n    ), object]\n"
    annotations = _rule_findings(code, "type.annotation")
    assert [(finding.line, finding.column, finding.message) for finding in annotations] == [
        (3, 9, "Preserve a concrete contract instead of object"),
        (4, 8, "Preserve a concrete contract instead of object"),
    ]


@pytest.mark.parametrize(
    "code",
    [
        (
            "import ast\n"
            "from ast import Dict as D, Set as S\n"
            'def f(values: ast.List | ast.Tuple, d: D, s: S, fw: "ast.List") -> None:\n'
            "    print(values.elts)\n"
        ),
        "from ast import List\nvalue: List\n",
    ],
)
def test_ast_node_class_annotations_are_not_bare_generics(code: str) -> None:
    assert not any(finding.rule == "type.annotation" for finding in _findings(code))


@pytest.mark.parametrize(
    "code",
    [
        "from typing import List\nvalue: List\n",
        "value: List\n",
        "import typing\nvalue: typing.List\n",
        "import other as ast\nvalue: ast.List\n",
    ],
)
def test_bare_generic_names_outside_ast_remain_reported(code: str) -> None:
    annotations = tuple(finding for finding in _findings(code) if finding.rule == "type.annotation")
    assert [finding.message for finding in annotations] == [
        "Supply concrete element types for List"
    ]


@pytest.mark.parametrize(
    ("code", "position"),
    [
        (
            (
                "from typing import Annotated\n"
                "value: Annotated[\n"
                "    # the payload\n"
                '    object, "metadata"\n'
                "] = None\n"
            ),
            (4, 5),
        ),
        (
            'from typing import Annotated\nvalue: Annotated[object, "metadata"] = None\n',
            (2, 18),
        ),
    ],
)
def test_annotated_payload_checks_ignore_comments(code: str, position: tuple[int, int]) -> None:
    annotations = tuple(finding for finding in _findings(code) if finding.rule == "type.annotation")
    assert len(annotations) == 1
    assert annotations[0].message == "Preserve a concrete contract instead of object"
    assert (annotations[0].line, annotations[0].column) == position


@pytest.mark.parametrize(
    "code",
    [
        "value: dict[\n    # ignored\n    str, object\n]\n",
        "value: dict[str, \\\n    object]\n",
    ],
)
def test_generic_argument_checks_ignore_non_expression_nodes(code: str) -> None:
    annotations = tuple(finding for finding in _findings(code) if finding.rule == "type.annotation")
    assert [finding.message for finding in annotations] == [
        "Preserve a concrete contract instead of object"
    ]


@pytest.mark.parametrize(
    "annotation",
    [
        "Callable[[tuple[int, ...]], int]",
        "Callable[[int], tuple[str, ...]]",
        '"Callable[[tuple[int, ...]], int]"',
    ],
)
def test_callable_variadic_tuple_types_are_not_ellipsis_parameters(annotation: str) -> None:
    assert not any(
        finding.rule == "type.annotation" for finding in _findings(f"value: {annotation}\n")
    )


@pytest.mark.parametrize(
    "annotation",
    [
        "Callable[..., int]",
        '"Callable[..., int]"',
        "Callable[..., tuple[int, ...]]",
        "Callable[\n    # parameters\n    ..., int\n]",
        "Callable[[Callable[..., int]], int]",
    ],
)
def test_callable_ellipsis_parameter_is_reported_once(annotation: str) -> None:
    annotations = tuple(
        finding
        for finding in _findings(f"value: {annotation}\n")
        if finding.rule == "type.annotation"
    )
    assert len(annotations) == 1
    assert annotations[0].message == "Preserve Callable parameter types instead of ellipsis"


@pytest.mark.parametrize(
    ("annotation", "message"),
    [
        ("Data.Box[object].Item", "Preserve a concrete contract instead of object"),
        ('"Data.Box[dict].Item"', "Supply concrete element types for dict"),
        ("Any.foo", "Preserve a concrete contract instead of Any"),
        ("typing.Any.foo", "Preserve a concrete contract instead of Any"),
        ("list.foo", "Supply concrete element types for list"),
        ("object.foo", "Preserve a concrete contract instead of object"),
    ],
)
def test_attribute_annotations_check_receivers(annotation: str, message: str) -> None:
    annotations = tuple(
        finding
        for finding in _findings(f"value: {annotation}\n")
        if finding.rule == "type.annotation"
    )
    assert [finding.message for finding in annotations] == [message]


@pytest.mark.parametrize(
    "annotation",
    [
        "Callable[(  # parameters\n    ...\n), int]",
        '"""Callable[(  # parameters\n    ...\n), int]"""',
    ],
)
def test_callable_parenthesized_ellipsis_with_comments_is_reported(annotation: str) -> None:
    annotations = tuple(
        finding
        for finding in _findings(f"value: {annotation}\n")
        if finding.rule == "type.annotation"
    )
    assert [finding.message for finding in annotations] == [
        "Preserve Callable parameter types instead of ellipsis"
    ]


def test_forward_comments_and_interpolated_annotations_preserve_checks() -> None:
    code = 'first: "# comment\\nobject"\nsecond: f"{object}"\n'
    assert {finding.line for finding in _findings(code) if finding.rule == "type.annotation"} == {
        1,
        2,
    }


@pytest.mark.parametrize(
    ("single_line", "continued", "single_position", "continued_position"),
    [
        (
            'value: Annotated[object, "meta"] = None\n',
            'value: Annotated\\\n    [object, "meta"] = None\n',
            (1, 18),
            (2, 6),
        ),
        (
            "value: list[object] = []\n",
            "value: list\\\n    [object] = []\n",
            (1, 13),
            (2, 6),
        ),
    ],
)
def test_continued_generic_annotations_match_single_line(
    single_line: str,
    continued: str,
    single_position: tuple[int, int],
    continued_position: tuple[int, int],
) -> None:
    for code, position in ((single_line, single_position), (continued, continued_position)):
        annotations = tuple(
            finding for finding in _findings(code) if finding.rule == "type.annotation"
        )
        assert [(finding.rule, finding.message) for finding in annotations] == [
            ("type.annotation", "Preserve a concrete contract instead of object")
        ]
        assert (annotations[0].line, annotations[0].column) == position


def test_nested_broad_markers_anchor_their_own_nodes() -> None:
    code = (
        "from typing import Any\n"
        "class C:\n"
        "    def __init__(self) -> None:\n"
        "        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []\n"
        "        self.single: dict[str, Any] = {}\n"
    )
    annotations = tuple(finding for finding in _findings(code) if finding.rule == "type.annotation")
    broad = tuple(finding for finding in _findings(code) if finding.rule == "type.broad")
    assert [(finding.line, finding.column) for finding in annotations] == [
        (4, 43),
        (4, 64),
        (5, 32),
    ]
    assert {finding.message for finding in annotations} == {
        "Preserve a concrete contract instead of Any"
    }
    assert annotations[0] != annotations[1]
    assert [(finding.line, finding.column) for finding in broad] == [
        (4, 43),
        (4, 64),
        (5, 32),
    ]


@pytest.mark.parametrize(
    ("annotation", "message"),
    [
        ("Any", "Preserve a concrete contract instead of Any"),
        ("object", "Preserve a concrete contract instead of object"),
    ],
)
def test_single_broad_annotation_keeps_marker_location(annotation: str, message: str) -> None:
    annotations = _rule_findings(f"value: {annotation}\n", "type.annotation")
    assert [(finding.line, finding.column, finding.message) for finding in annotations] == [
        (1, 8, message)
    ]


@pytest.mark.parametrize("annotation", ["Callable[..., int]", '"Callable[..., int]"'])
def test_callable_ellipsis_anchors_callable_base(annotation: str) -> None:
    annotations = _rule_findings(f"value: {annotation}\n", "type.annotation")
    assert [(finding.line, finding.column, finding.message) for finding in annotations] == [
        (1, 8, "Preserve Callable parameter types instead of ellipsis")
    ]


@pytest.mark.parametrize(
    "code",
    [
        'items: ("list["  # element type follows\n        "object]")\n',
        'items: ("list[" \\\n        "object]")\n',
    ],
)
def test_concatenated_forward_annotations_skip_non_expression_parts(code: str) -> None:
    annotations = _rule_findings(code, "type.annotation")
    assert [(finding.line, finding.column, finding.message) for finding in annotations] == [
        (1, 9, "Preserve a concrete contract instead of object")
    ]
