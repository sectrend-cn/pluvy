"""Configured third-party specifiers keep matching one exact import module."""

import pytest

from pluvy.engine import check
from pluvy.policy.models import Policy
from pluvy.source import Language, Source


@pytest.mark.parametrize(
    ("language", "path", "content", "module", "position"),
    [
        (
            Language.PYTHON,
            "app.py",
            "from vendor.sub import fetch\n\ndef run() -> str:\n    return fetch()\n",
            "vendor.sub",
            (4, 12),
        ),
        (
            Language.JAVASCRIPT,
            "app.js",
            'import { fetch } from "vendor/sub";\nexport function run() { return fetch(); }\n',
            "vendor/sub",
            (2, 32),
        ),
        (
            Language.TYPESCRIPT,
            "app.ts",
            'import { fetch } from "vendor/sub";\n'
            "export function run(): string { return fetch(); }\n",
            "vendor/sub",
            (2, 40),
        ),
        (
            Language.GO,
            "app.go",
            'package demo\n\nimport "vendor/sub"\n\nfunc run() string { return sub.Fetch() }\n',
            "vendor/sub",
            (5, 28),
        ),
        (
            Language.JAVA,
            "app.java",
            "import vendor.sub.Client;\n\npublic class Demo {\n"
            "    public String run() { return Client.fetch(); }\n}\n",
            "vendor.sub.Client",
            (4, 34),
        ),
    ],
)
def test_configured_package_root_keeps_exact_import_matching(
    language: Language,
    path: str,
    content: str,
    module: str,
    position: tuple[int, int],
) -> None:
    """A configured package root never classifies a deeper submodule import."""
    source = Source(path, content.encode(), language)
    exact = check(source, Policy(third_party_modules=(module,)))
    assert [(f.line, f.column) for f in exact if f.rule == "type.boundary"] == [position]
    rooted = check(source, Policy(third_party_modules=("vendor",)))
    assert [f for f in rooted if f.rule == "type.boundary"] == []
