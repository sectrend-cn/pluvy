"""Python import alias resolution and lexical shadowing across scopes."""

import pytest

from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.policy.models import Policy
from pluvy.source import Language, Source


def _findings(code: str) -> tuple[Finding, ...]:
    return check(Source("app.py", code.encode("utf-8"), Language.PYTHON), Policy())


def _rule_findings(code: str, *rules: str) -> tuple[Finding, ...]:
    return tuple(finding for finding in _findings(code) if finding.rule in rules)


def test_python_type_aliases_resolve_module_imports_despite_local_shadowing() -> None:
    code = (
        "from typing import Any as Payload\n"
        "value: Payload\n"
        "def default() -> int:\n"
        "    from decimal import Decimal as Payload\n"
        '    return int(Payload("1"))\n'
    )
    findings = _rule_findings(code, "type.annotation", "type.broad")
    assert [(finding.rule, finding.line, finding.column) for finding in findings] == [
        ("type.annotation", 2, 8),
        ("type.broad", 2, 8),
    ]


def test_python_type_aliases_preserve_ast_exemption_across_scopes() -> None:
    code = (
        "from ast import List\n"
        "x: List\n"
        "def helper() -> None:\n"
        "    from typing import List\n"
        "    y: List[int] = []\n"
        "    z: List = []\n"
        "    print(y, z)\n"
    )
    findings = _rule_findings(code, "type.annotation")
    assert [(finding.line, finding.column, finding.message) for finding in findings] == [
        (6, 8, "Supply concrete element types for List")
    ]


def test_python_typing_aliases_survive_unrelated_local_imports() -> None:
    code = (
        "from typing import cast, no_type_check\n"
        "\n"
        "def run(value: int) -> int:\n"
        "    return cast(int, value)\n"
        "\n"
        "@no_type_check\n"
        "def other() -> None:\n"
        "    pass\n"
        "\n"
        "def local() -> None:\n"
        "    from math import ceil as cast, floor as no_type_check\n"
        "    print(cast(1), no_type_check(1))\n"
    )
    findings = _rule_findings(code, "type.assertion", "type.suppression")
    assert len(findings) == 2
    assert {(finding.rule, finding.line) for finding in findings} == {
        ("type.assertion", 4),
        ("type.suppression", 6),
    }


def test_python_local_typing_aliases_are_recognized() -> None:
    code = (
        "def run(value: int) -> int:\n"
        "    from typing import cast as convert, no_type_check as disable\n"
        "    @disable\n"
        "    def inner() -> None:\n"
        "        pass\n"
        "    return convert(int, value)\n"
    )
    findings = _rule_findings(code, "type.assertion", "type.suppression")
    assert len(findings) == 2
    assert {(finding.rule, finding.line) for finding in findings} == {
        ("type.assertion", 6),
        ("type.suppression", 3),
    }


def test_python_type_aliases_follow_nested_function_scopes() -> None:
    code = (
        "from typing import Any as Payload\n"
        "value: Payload\n"
        "def outer() -> None:\n"
        "    from decimal import Decimal as Payload\n"
        "    local: Payload = None\n"
        "    def inner() -> None:\n"
        "        from typing import Any as Payload\n"
        "        nested: Payload = None\n"
    )
    findings = _rule_findings(code, "type.annotation", "type.broad")
    assert {(finding.rule, finding.line, finding.column) for finding in findings} == {
        ("type.annotation", 2, 8),
        ("type.broad", 2, 8),
        ("type.annotation", 8, 17),
        ("type.broad", 8, 17),
    }


def test_python_function_signature_uses_enclosing_scope() -> None:
    code = (
        "def outer():\n"
        "    from decimal import Decimal as Payload\n"
        "    def inner(value: Payload) -> Payload:\n"
        "        from typing import Any as Payload\n"
        "        local: Payload = None\n"
        "        return value\n"
    )
    findings = _rule_findings(code, "type.annotation", "type.broad")
    assert {(finding.rule, finding.line, finding.column) for finding in findings} == {
        ("type.annotation", 5, 16),
        ("type.broad", 5, 16),
    }


def test_python_function_own_imports_do_not_affect_its_signature() -> None:
    code = (
        "from ast import List\n"
        "def helper(value: List) -> List:\n"
        "    from typing import List\n"
        "    body_value: List = value\n"
        "    return body_value\n"
    )
    findings = _rule_findings(code, "type.annotation")
    assert [(finding.line, finding.column, finding.message) for finding in findings] == [
        (4, 17, "Supply concrete element types for List")
    ]


def test_python_nested_block_module_alias_belongs_to_function_scope() -> None:
    code = "def run() -> None:\n    if True:\n        import typing as t\n    value: t.Any = None\n"
    findings = _rule_findings(code, "type.annotation", "type.broad")
    assert {(finding.rule, finding.line, finding.column) for finding in findings} == {
        ("type.annotation", 4, 12),
        ("type.broad", 4, 12),
    }


def test_python_module_nested_block_import_stays_module_scoped() -> None:
    code = "if True:\n    from typing import Any as Payload\nvalue: Payload\n"
    findings = _rule_findings(code, "type.annotation", "type.broad")
    assert {(finding.rule, finding.line, finding.column) for finding in findings} == {
        ("type.annotation", 3, 8),
        ("type.broad", 3, 8),
    }


def test_python_repeated_import_alias_keeps_last_binding() -> None:
    code = (
        "from typing import Any as Payload\n"
        "from decimal import Decimal as Payload\n"
        "value: Payload\n"
    )
    assert not _rule_findings(code, "type.annotation", "type.broad")


def test_python_class_imports_do_not_leak_into_methods() -> None:
    code = (
        "from typing import Any as Payload\n"
        "class C:\n"
        "    from decimal import Decimal as Payload\n"
        "    field: Payload\n"
        "    def method(self, value: Payload) -> Payload:\n"
        "        local: Payload = None\n"
        "        return value\n"
    )
    findings = _rule_findings(code, "type.annotation", "type.broad")
    assert {(finding.rule, finding.line, finding.column) for finding in findings} == {
        ("type.annotation", 6, 16),
        ("type.broad", 6, 16),
    }


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (
            "class C:\n"
            "    from typing import Any as Payload, cast as convert\n"
            "    def method(self, value: Payload = convert(int, 1)) -> Payload:\n"
            "        return value\n",
            {
                ("type.annotation", 3, 29),
                ("type.broad", 3, 29),
                ("type.assertion", 3, 39),
                ("type.annotation", 3, 59),
                ("type.broad", 3, 59),
            },
        ),
        (
            "class C:\n"
            "    from typing import no_type_check as skip\n"
            "    def method(self, arg: int = skip(lambda: 2)()) -> int:\n"
            "        return arg\n",
            {
                ("type.assertion", 3, 33),
                ("type.suppression", 3, 33),
            },
        ),
    ],
)
def test_python_class_body_aliases_reach_method_definition_expressions(
    code: str, expected: set[tuple[str, int, int]]
) -> None:
    findings = _rule_findings(
        code, "type.annotation", "type.broad", "type.assertion", "type.suppression"
    )
    assert {(finding.rule, finding.line, finding.column) for finding in findings} == expected


def test_python_class_body_ast_alias_exempts_method_signature() -> None:
    code = (
        "from typing import List\n"
        "class C:\n"
        "    from ast import List\n"
        "    def process(self, value: List) -> List:\n"
        "        return value\n"
    )
    assert not _rule_findings(code, "type.annotation")


@pytest.mark.parametrize(
    ("module_import", "class_import", "expected"),
    [
        (
            "from decimal import Decimal as Payload",
            "from typing import Any as Payload",
            set(),
        ),
        (
            "from typing import Any as Payload",
            "from decimal import Decimal as Payload",
            {("type.annotation", 5, 16), ("type.broad", 5, 16)},
        ),
    ],
)
def test_python_nested_class_body_uses_innermost_class_scope(
    module_import: str, class_import: str, expected: set[tuple[str, int, int]]
) -> None:
    code = (
        f"{module_import}\n"
        "class Outer:\n"
        f"    {class_import}\n"
        "    class Inner:\n"
        "        field: Payload\n"
    )
    findings = _rule_findings(code, "type.annotation", "type.broad")
    assert {(finding.rule, finding.line, finding.column) for finding in findings} == expected


@pytest.mark.parametrize(
    ("code", "rules"),
    [
        (
            "from typing import Any as T\ndef convert[T](item: T) -> T:\n    return item\n",
            ("type.annotation", "type.broad"),
        ),
        (
            "from typing import Any as Serialized\n"
            "def convert[T](item: T) -> T:\n"
            "    return item\n",
            ("type.annotation", "type.broad"),
        ),
        (
            "from typing import Any as Value\n"
            "def identity(Value: int) -> int:\n"
            "    return Value\n"
            "def convert[Value](item: Value) -> Value:\n"
            "    return item\n",
            ("type.annotation", "type.broad"),
        ),
        (
            "from typing import Callable, cast, no_type_check as validate\n"
            "def paint(cast: Callable[[int], int], validate: Callable[[int], int]) -> int:\n"
            "    return validate(cast(42))\n",
            ("type.assertion", "type.suppression"),
        ),
        (
            "from typing import Any as T, Any as U\n"
            "def collect(*T: int, **U: int) -> int:\n"
            "    return len(T) + len(U)\n",
            ("type.annotation", "type.broad"),
        ),
        (
            "from typing import Any as List\ndef f[List](value: List) -> List:\n    return value\n",
            ("type.annotation", "type.broad"),
        ),
        (
            "from typing import Any as Value\n"
            "def scaled(Value: int = 1) -> int:\n"
            "    return Value\n",
            ("type.annotation", "type.broad"),
        ),
        (
            "from typing import Any as Value\n"
            "async def read(Value: int) -> int:\n"
            "    return Value\n",
            ("type.annotation", "type.broad"),
        ),
    ],
)
def test_python_parameter_bindings_shadow_enclosing_typing_aliases(
    code: str, rules: tuple[str, str]
) -> None:
    assert not _rule_findings(code, *rules)


@pytest.mark.parametrize(
    "code",
    [
        (
            "import typing\n"
            "\n"
            "class Formatter:\n"
            "    def cast(self, value: str) -> str:\n"
            "        return value\n"
            "\n"
            "def f(typing: Formatter) -> str:\n"
            '    return typing.cast("ok")\n'
        ),
        ("import typing\ndef f(typing: int) -> None:\n    typing.no_type_check(typing.Any)\n"),
        (
            "import typing\n"
            "def f(typing: int) -> None:\n"
            "    value: typing.Any = typing.Any\n"
            "    return None\n"
        ),
    ],
)
def test_python_local_bindings_do_not_resolve_typing_markers(code: str) -> None:
    rules = ("type.annotation", "type.assertion", "type.broad", "type.suppression")
    assert not _rule_findings(code, *rules)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (
            "from typing import Any as Value\n"
            "def f(Value: Value = Value) -> Value:\n"
            "    return Value\n",
            {
                ("type.annotation", 2, 14),
                ("type.broad", 2, 14),
                ("type.broad", 2, 22),
                ("type.annotation", 2, 32),
                ("type.broad", 2, 32),
            },
        ),
        (
            "from typing import Any as T\ndef f[T](x: T = T) -> T:\n    return x\n",
            {("type.broad", 2, 17)},
        ),
        (
            "from typing import no_type_check as validate\n"
            "@validate\n"
            "def other(validate: int) -> int:\n"
            "    return validate\n",
            {("type.suppression", 2, 2)},
        ),
    ],
)
def test_python_function_definition_sites_keep_enclosing_typing_aliases(
    code: str, expected: set[tuple[str, int, int]]
) -> None:
    findings = _rule_findings(
        code, "type.annotation", "type.broad", "type.assertion", "type.suppression"
    )
    assert {(finding.rule, finding.line, finding.column) for finding in findings} == expected


@pytest.mark.parametrize(
    "code",
    [
        "from typing import cast\ncollect = lambda cast: cast(1)\n",
        "from typing import Any as Value\nfn = lambda Value: Value\n",
        "from typing import no_type_check as validate\nfn = lambda validate: validate(1)\n",
        (
            "from typing import cast, Any as Width, no_type_check as validate\n"
            "fn = lambda cast, validate=1, /, c=2, *args, Width, **kw: "
            "cast(validate) + c + len(args) + len(str(Width)) + len(str(kw))\n"
        ),
        "from typing import Any as Value\nfn = lambda *, Value: Value\n",
    ],
)
def test_python_lambda_parameters_shadow_enclosing_typing_aliases(code: str) -> None:
    rules = ("type.annotation", "type.assertion", "type.broad", "type.suppression")
    assert not _rule_findings(code, *rules)


def test_python_lambda_default_values_keep_enclosing_typing_aliases() -> None:
    code = "from typing import Any as V\nfn = lambda V=V: V\n"
    findings = _rule_findings(
        code, "type.annotation", "type.assertion", "type.broad", "type.suppression"
    )
    assert [(finding.rule, finding.line, finding.column) for finding in findings] == [
        ("type.broad", 2, 15)
    ]


def test_python_lambda_default_calls_keep_enclosing_typing_aliases() -> None:
    code = "from typing import cast\nfn = lambda cast=cast(int, 1): cast\n"
    findings = _rule_findings(
        code, "type.annotation", "type.assertion", "type.broad", "type.suppression"
    )
    assert [(finding.rule, finding.line, finding.column) for finding in findings] == [
        ("type.assertion", 2, 18)
    ]


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (
            "from typing import Any as Value\nfn = lambda Value: (lambda: Value)\n",
            set(),
        ),
        (
            "from typing import Any as Value\nfn = lambda Value: (lambda Value: Value)\n",
            set(),
        ),
        (
            "from typing import Any as Value\n"
            "def outer(Value: int) -> None:\n"
            "    fn = lambda: Value\n"
            "    print(Value, fn)\n",
            set(),
        ),
        (
            "from typing import Any as Value\n"
            "def outer(Value: int) -> None:\n"
            "    def inner() -> None:\n"
            "        from typing import Any as Value\n"
            "        fn = lambda: Value\n"
            "        local: Value = None\n"
            "        print(fn, local)\n",
            {
                ("type.broad", 5, 22),
                ("type.annotation", 6, 16),
                ("type.broad", 6, 16),
            },
        ),
        (
            "from typing import Any as Value\n"
            "def outer() -> None:\n"
            "    from typing import Any as Value\n"
            "    def inner() -> None:\n"
            "        fn = lambda Value: Value\n"
            "        local: Value = None\n"
            "        print(fn, local)\n",
            {
                ("type.annotation", 6, 16),
                ("type.broad", 6, 16),
            },
        ),
        (
            "from typing import Any as V\ndef f(V, x=lambda: V) -> None:\n    pass\n",
            {("type.broad", 2, 20)},
        ),
        (
            "from typing import Any as Value\nclass C:\n    f = lambda Value: Value\n",
            set(),
        ),
    ],
)
def test_python_lambda_scopes_follow_enclosing_def_aliases(
    code: str, expected: set[tuple[str, int, int]]
) -> None:
    findings = _rule_findings(
        code, "type.annotation", "type.assertion", "type.broad", "type.suppression"
    )
    assert {(finding.rule, finding.line, finding.column) for finding in findings} == expected


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (
            "from typing import Any as Value\nfn = lambda other: Value\n",
            {("type.broad", 2, 20)},
        ),
        (
            "from typing import cast\nfn = lambda other: cast(1)\n",
            {("type.assertion", 2, 20)},
        ),
    ],
)
def test_python_unshadowed_lambda_names_keep_enclosing_typing_aliases(
    code: str, expected: set[tuple[str, int, int]]
) -> None:
    findings = _rule_findings(
        code, "type.annotation", "type.assertion", "type.broad", "type.suppression"
    )
    assert {(finding.rule, finding.line, finding.column) for finding in findings} == expected


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (
            "from typing import Any as V\nx: (lambda V: V)(int)\n",
            set(),
        ),
        (
            'from typing import Any as V\nx: "(lambda V: V)(int)"\n',
            set(),
        ),
        (
            "from typing import Any as V\nx: (lambda V=V: V)()\n",
            {("type.annotation", 2, 14), ("type.broad", 2, 14)},
        ),
        (
            'from typing import Any as V\nx: "(lambda V=V: V)()"\n',
            {("type.annotation", 2, 4)},
        ),
        (
            "from typing import Any as V\nx: (lambda V: V)(V)\n",
            {("type.annotation", 2, 18), ("type.broad", 2, 18)},
        ),
    ],
)
def test_python_annotation_lambdas_shadow_typing_aliases(
    code: str, expected: set[tuple[str, int, int]]
) -> None:
    findings = _rule_findings(
        code, "type.annotation", "type.assertion", "type.broad", "type.suppression"
    )
    assert {(finding.rule, finding.line, finding.column) for finding in findings} == expected


@pytest.mark.parametrize(
    "code",
    [
        (
            "from typing import Annotated, Any as T\n"
            "def f[T](x: Annotated[T, lambda T=T: T]) -> T: return x\n"
        ),
        (
            "from typing import Annotated, no_type_check as T\n"
            "def f[T](x: Annotated[T, lambda T=T: T]) -> T: return x\n"
        ),
        (
            "from typing import Annotated, Any as T\n"
            "class C:\n"
            "    def m[T](self, x: Annotated[T, lambda T=T: T]) -> T:\n"
            "        return x\n"
        ),
        (
            "from typing import Annotated, Any as T\n"
            "def f[T](x: Annotated[T, lambda T=T: (lambda U=T: U)]) -> T: return x\n"
        ),
        (
            "from typing import Annotated, Any as T\n"
            "def f[T](x: Annotated[T, lambda T=T: T] = 5) -> T: return x\n"
        ),
    ],
)
def test_python_lambda_defaults_inside_type_parameter_annotations_follow_annotation_scope(
    code: str,
) -> None:
    rules = ("type.annotation", "type.assertion", "type.broad", "type.suppression")
    assert not _rule_findings(code, *rules)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (
            "from typing import Any as T\ndef f[T](x: T = lambda T=T: T) -> T:\n    return x\n",
            {("type.broad", 2, 26)},
        ),
        (
            "from typing import Annotated, Any as T\n"
            "def f(x: Annotated[int, lambda T=T: T]) -> None:\n"
            "    return None\n",
            {("type.broad", 2, 34)},
        ),
    ],
)
def test_python_lambda_defaults_outside_type_parameter_scope_keep_enclosing_aliases(
    code: str, expected: set[tuple[str, int, int]]
) -> None:
    findings = _rule_findings(
        code, "type.annotation", "type.assertion", "type.broad", "type.suppression"
    )
    assert {(finding.rule, finding.line, finding.column) for finding in findings} == expected
