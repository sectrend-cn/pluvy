"""Normalize Java and Python qualified imports from AST identifiers and separators."""

import pytest

from pluvy.analysis.context import TreeContext
from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.imports import PythonImports
from pluvy.languages.java.semantic_syntax import JavaSemanticSyntax
from pluvy.languages.java.syntax import JavaImports
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Boundary, Checkers, ImportOptions, Policy
from pluvy.source import Language, Source

_SOURCE_PATTERNS = {
    Language.JAVA: "*.java",
    Language.PYTHON: "*.py",
}

_DEEP_JAVA_QUALIFIER = "org.junit." + "a." * 600


def _context(language: Language, path: str, content: str) -> TreeContext:
    source = Source(path, content.encode(), language)
    return TreeContext(source, tree_parser(language).tree(source), Policy())


def _boundary_policy(language: Language, forbidden: tuple[str, ...]) -> Policy:
    boundary = Boundary(
        name="restricted",
        sources=(_SOURCE_PATTERNS[language],),
        forbidden_imports=forbidden,
    )
    return Policy(checkers=Checkers(architecture_import=ImportOptions(boundaries=(boundary,))))


def _rule_findings(content: str, policy: Policy, rule: str) -> tuple[Finding, ...]:
    source = Source("app.py", content.encode(), Language.PYTHON)
    return tuple(finding for finding in check(source, policy) if finding.rule == rule)


@pytest.mark.parametrize(
    ("language", "path", "content", "forbidden", "dependencies"),
    [
        (
            Language.JAVA,
            "app.java",
            "import org . junit.jupiter.api.Test;\nclass Example {}\n",
            ("org.junit.*",),
            ("org.junit.jupiter.api.Test",),
        ),
        (
            Language.JAVA,
            "app.java",
            "import static org./* framework */junit.jupiter.api.Assertions.*;\nclass Example {}\n",
            ("org.junit.*",),
            ("org.junit.jupiter.api.Assertions.*",),
        ),
        (
            Language.JAVA,
            "app.java",
            "import /*c*/ org . junit.Test;\nclass Example {}\n",
            ("org.junit.*",),
            ("org.junit.Test",),
        ),
        (
            Language.JAVA,
            "app.java",
            "import org./*c*/junit.*;\nclass Example {}\n",
            ("org.junit.*",),
            ("org.junit.*",),
        ),
        (
            Language.JAVA,
            "app.java",
            "import static org . junit . Assert . assertEquals;\nclass Example {}\n",
            ("org.junit.*",),
            ("org.junit.Assert.assertEquals",),
        ),
        (
            Language.JAVA,
            "app.java",
            "import org.//c\n junit.Test;\nclass Example {}\n",
            ("org.junit.*",),
            ("org.junit.Test",),
        ),
        (
            Language.JAVA,
            "app.java",
            "import org.junit.jupiter.api.Test;\nclass Example {}\n",
            ("org.junit.*",),
            ("org.junit.jupiter.api.Test",),
        ),
        (
            Language.JAVA,
            "app.java",
            "import org.example.Allowed;\nclass Example {}\n",
            ("org.junit.*",),
            (),
        ),
        (
            Language.PYTHON,
            "app.py",
            "import aegis . core as core\n",
            ("aegis", "aegis.*"),
            ("aegis.core",),
        ),
        (
            Language.PYTHON,
            "app.py",
            "from aegis . core import api\n",
            ("aegis", "aegis.*"),
            ("aegis.core", "aegis.core.api"),
        ),
        (
            Language.PYTHON,
            "app.py",
            "import aegis . \\\n core\n",
            ("aegis", "aegis.*"),
            ("aegis.core",),
        ),
        (
            Language.PYTHON,
            "pkg/mod.py",
            "from . . pkg . mod import x\n",
            ("pkg.*",),
            ("pkg.mod", "pkg.mod.x"),
        ),
        (
            Language.PYTHON,
            "pkg/mod.py",
            "from . \\\n    aegis.core import api\n",
            ("pkg.aegis.*",),
            ("pkg.aegis.core", "pkg.aegis.core.api"),
        ),
        (
            Language.PYTHON,
            "pkg/mod.py",
            "from .. \\\n    pkg.mod import x\n",
            ("pkg.*",),
            ("pkg.mod", "pkg.mod.x"),
        ),
        (
            Language.PYTHON,
            "pkg/mod.py",
            "from .a \\\n    .core import x\n",
            ("pkg.a.*",),
            ("pkg.a.core", "pkg.a.core.x"),
        ),
        (
            Language.JAVA,
            "app.java",
            f"import {_DEEP_JAVA_QUALIFIER}Test;\nclass Example {{}}\n",
            ("org.junit.*",),
            (f"{_DEEP_JAVA_QUALIFIER}Test",),
        ),
        (
            Language.JAVA,
            "app.java",
            f"import {_DEEP_JAVA_QUALIFIER}*;\nclass Example {{}}\n",
            ("org.junit.*",),
            (f"{_DEEP_JAVA_QUALIFIER}*",),
        ),
        (
            Language.PYTHON,
            "app.py",
            "import aegis.core as core\n",
            ("aegis", "aegis.*"),
            ("aegis.core",),
        ),
        (
            Language.PYTHON,
            "app.py",
            "from aegis.core import api\n",
            ("aegis", "aegis.*"),
            ("aegis.core", "aegis.core.api"),
        ),
        (
            Language.PYTHON,
            "pkg/mod.py",
            "from . import x\n",
            ("pkg", "pkg.*"),
            ("pkg", "pkg.x"),
        ),
        (
            Language.PYTHON,
            "pkg/mod.py",
            "from .aegis.core import api\n",
            ("pkg.aegis.*",),
            ("pkg.aegis.core", "pkg.aegis.core.api"),
        ),
        (
            Language.PYTHON,
            "app.py",
            "from aegis . core import *\n",
            ("aegis", "aegis.*"),
            ("aegis.core", "aegis.core.*"),
        ),
        (
            Language.PYTHON,
            "app.py",
            "import a . b, c . d\n",
            ("a.*", "c.*"),
            ("a.b", "c.d"),
        ),
        (
            Language.PYTHON,
            "pkg/mod.py",
            "from .a import b as c, d\n",
            ("pkg.a.*",),
            ("pkg.a.b", "pkg.a.d"),
        ),
        (
            Language.PYTHON,
            "app.py",
            "import other . package\n",
            ("aegis", "aegis.*"),
            (),
        ),
    ],
)
def test_architecture_import_uses_normalized_import_identities(
    language: Language,
    path: str,
    content: str,
    forbidden: tuple[str, ...],
    dependencies: tuple[str, ...],
) -> None:
    policy = _boundary_policy(language, forbidden)
    findings = tuple(
        finding
        for finding in check(Source(path, content.encode(), language), policy)
        if finding.rule == "architecture.import"
    )
    assert [finding.message for finding in findings] == [
        f"restricted: forbidden dependency {dependency}" for dependency in dependencies
    ]
    assert [(finding.line, finding.column) for finding in findings] == [
        (1, 1) for _ in dependencies
    ]


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("import org . junit.jupiter.api.Test;\n", ("org.junit.jupiter.api.Test",)),
        (
            "import static org./* framework */junit.jupiter.api.Assertions.*;\n",
            ("org.junit.jupiter.api.Assertions.*",),
        ),
        ("import org.junit.jupiter.api.Test;\n", ("org.junit.jupiter.api.Test",)),
        ("import /*c*/ org.junit.Test;\n", ("org.junit.Test",)),
        ("import org./*c*/junit.*;\n", ("org.junit.*",)),
        ("import org.//c\n junit.Test;\n", ("org.junit.Test",)),
        (
            "import static org . junit . Assert . assertEquals;\n",
            ("org.junit.Assert.assertEquals",),
        ),
        ("import static vendor.Api.send;\n", ("vendor.Api.send",)),
        (
            f"import {_DEEP_JAVA_QUALIFIER}Test;\n",
            (f"{_DEEP_JAVA_QUALIFIER}Test",),
        ),
        (
            f"import {_DEEP_JAVA_QUALIFIER}*;\n",
            (f"{_DEEP_JAVA_QUALIFIER}*",),
        ),
    ],
)
def test_java_imports_extract_normalized_module_names(
    content: str, expected: tuple[str, ...]
) -> None:
    context = _context(Language.JAVA, "app.java", content)
    assert tuple(item.module for item in JavaImports().extract(context)) == expected


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (
            "import org . junit.jupiter.api.Test;\nclass Example {}\n",
            (("Test", "org.junit.jupiter.api.Test"),),
        ),
        (
            "import org.junit.jupiter.api.Test;\nclass Example {}\n",
            (("Test", "org.junit.jupiter.api.Test"),),
        ),
        (
            "import /*c*/ org . junit.Test;\nclass Example {}\n",
            (("Test", "org.junit.Test"),),
        ),
        (
            "import static org . junit . Assert . assertEquals;\nclass Example {}\n",
            (("assertEquals", "org.junit.Assert.assertEquals"),),
        ),
        (
            "import org.//c\n junit.Test;\nclass Example {}\n",
            (("Test", "org.junit.Test"),),
        ),
        (
            "import static org./* framework */junit.jupiter.api.Assertions.*;\nclass Example {}\n",
            (),
        ),
    ],
)
def test_java_semantic_imports_share_normalized_module_names(
    content: str, expected: tuple[tuple[str, str], ...]
) -> None:
    context = _context(Language.JAVA, "app.java", content)
    imports = JavaSemanticSyntax().imports(context)
    assert tuple((entry.name, entry.module) for entry in imports) == expected


@pytest.mark.parametrize(
    ("path", "content", "expected"),
    [
        ("app.py", "import aegis . core as core\n", ("aegis.core",)),
        ("app.py", "from aegis . core import api\n", ("aegis.core", "aegis.core.api")),
        ("app.py", "import aegis . \\\n core\n", ("aegis.core",)),
        ("pkg/mod.py", "from . . pkg . mod import x\n", ("pkg.mod", "pkg.mod.x")),
        ("app.py", "import aegis.core as core\n", ("aegis.core",)),
        ("app.py", "from aegis.core import api\n", ("aegis.core", "aegis.core.api")),
        (
            "pkg/source.py",
            "from .model import Entity as Alias\n",
            ("pkg.model", "pkg.model.Entity"),
        ),
        ("pkg/mod.py", "from . import x\n", ("pkg", "pkg.x")),
        ("pkg/mod.py", "from .. import x\n", ("", "x")),
        (
            "pkg/mod.py",
            "from . \\\n    aegis.core import api\n",
            ("pkg.aegis.core", "pkg.aegis.core.api"),
        ),
        (
            "pkg/mod.py",
            "from .. \\\n    pkg.mod import x\n",
            ("pkg.mod", "pkg.mod.x"),
        ),
        (
            "pkg/mod.py",
            "from .a \\\n    .core import x\n",
            ("pkg.a.core", "pkg.a.core.x"),
        ),
        ("app.py", "import a . b, c . d\n", ("a.b", "c.d")),
        ("pkg/mod.py", "from .a import b as c, d\n", ("pkg.a", "pkg.a.b", "pkg.a.d")),
        (
            "pkg/mod.py",
            "from .aegis.core import api\n",
            ("pkg.aegis.core", "pkg.aegis.core.api"),
        ),
        ("app.py", "from aegis . core import *\n", ("aegis.core", "aegis.core.*")),
    ],
)
def test_python_imports_extract_normalized_module_names(
    path: str, content: str, expected: tuple[str, ...]
) -> None:
    context = _context(Language.PYTHON, path, content)
    assert tuple(item.module for item in PythonImports().extract(context)) == expected


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("import json\nimport json . decoder\ns = json.dumps(1)\n", 1),
        ("import json\nimport json . decoder\ns = json.loads(json.dumps(1))\n", 1),
        ("import json\nimport json . \\\n encoder\ns = json.dumps(1)\n", 1),
        ("import json\nimport json . decoder\nprint(json.dumps(1))\n", 0),
    ],
)
def test_unaliased_dotted_import_keeps_root_binding_for_json(content: str, expected: int) -> None:
    assert len(_rule_findings(content, Policy(), "type.broad")) == expected


@pytest.mark.parametrize(
    ("content", "forbidden", "expected"),
    [
        ("import vendor . api\n", ("vendor.api",), ("vendor.api",)),
        ("import aegis . core\n", ("aegis.*",), ("aegis.core",)),
        ("import aegis . core\n", ("aegis.api",), ()),
    ],
)
def test_architecture_import_keeps_full_dotted_python_module(
    content: str, forbidden: tuple[str, ...], expected: tuple[str, ...]
) -> None:
    policy = _boundary_policy(Language.PYTHON, forbidden)
    findings = _rule_findings(content, policy, "architecture.import")
    assert tuple(finding.message for finding in findings) == tuple(
        f"restricted: forbidden dependency {dependency}" for dependency in expected
    )
