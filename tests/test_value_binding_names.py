"""Declared names keep answering a shared value lookup in every grammar."""

import pytest

from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.languages.go.plugin import GoLanguage
from pluvy.languages.go.semantic_syntax import GoSemanticSyntax
from pluvy.languages.java.plugin import JavaLanguage
from pluvy.languages.java.semantic_syntax import JavaSemanticSyntax
from pluvy.languages.javascript.plugin import JavaScriptLanguage
from pluvy.languages.javascript.semantic_syntax import JavaScriptSemanticSyntax
from pluvy.languages.python.plugin import PythonLanguage
from pluvy.languages.python.semantic_syntax import PythonSemanticSyntax
from pluvy.languages.typescript.plugin import TsxLanguage, TypeScriptLanguage
from pluvy.languages.typescript.semantic_syntax import TypeScriptSemanticSyntax
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.source import Language, Source


def _index(language: Language, path: str, content: str, binding: SemanticBinding) -> SemanticIndex:
    source = Source(path, content.encode(), language)
    session = AnalysisSession(Policy())
    session.prepare((source,), {language: binding})
    return session.context(source, binding.parser).require_index()


@pytest.mark.parametrize(
    ("language", "path", "content", "binding", "names"),
    [
        (
            Language.PYTHON,
            "app.py",
            "import json\n\ndef encode(value: int) -> str:\n    return json.dumps(value)\n",
            SemanticBinding(PythonLanguage().parser, PythonSemanticSyntax()),
            ("encode", "json"),
        ),
        (
            Language.GO,
            "app.go",
            'package demo\n\nimport "fmt"\n\n'
            "func encode(value int) string { return fmt.Sprint(value) }\n",
            SemanticBinding(GoLanguage().parser, GoSemanticSyntax()),
            ("encode", "fmt"),
        ),
        (
            Language.JAVA,
            "Demo.java",
            "import java.util.List;\n\npublic class Demo {\n"
            "    static String encode(int value) { return String.valueOf(value); }\n}\n",
            SemanticBinding(JavaLanguage().parser, JavaSemanticSyntax()),
            ("Demo", "List"),
        ),
        (
            Language.JAVASCRIPT,
            "app.js",
            'import fs from "fs";\n\nexport function encode(value) {\n'
            "  return fs.existsSync(value);\n}\n",
            SemanticBinding(JavaScriptLanguage().parser, JavaScriptSemanticSyntax()),
            ("encode", "fs"),
        ),
        (
            Language.TYPESCRIPT,
            "app.ts",
            'import { readFileSync } from "fs";\n\n'
            "export function encode(value: string): string {\n"
            '  return readFileSync(value, "utf8");\n}\n',
            SemanticBinding(TypeScriptLanguage().parser, TypeScriptSemanticSyntax()),
            ("encode", "readFileSync"),
        ),
        (
            Language.TSX,
            "app.tsx",
            'import * as React from "react";\n\n'
            "export function encode(value: number): string {\n  return String(value);\n}\n",
            SemanticBinding(TsxLanguage().parser, TypeScriptSemanticSyntax()),
            ("encode", "React"),
        ),
    ],
)
def test_declared_names_answer_a_value_lookup(
    language: Language,
    path: str,
    content: str,
    binding: SemanticBinding,
    names: tuple[str, ...],
) -> None:
    """A grammar's own function and import stay visible when the lookup asks for a value.

    Java declares no module-level function, so its top-level class answers here and the
    method is covered by its own case beside it.
    """
    source = Source(path, content.encode(), language)
    assert not binding.parser.parse(source, Policy()).root.has_error, content
    index = _index(language, path, content, binding)
    for name in names:
        symbol = index.lookup(name, 0, value=True)
        assert symbol is not None and symbol.name == name


def test_class_member_name_still_answers_a_value_lookup() -> None:
    """A method keeps answering a value lookup in the class scope that owns it."""
    content = (
        "public class Demo {\n"
        "    static String encode(int value) { return String.valueOf(value); }\n}\n"
    )
    binding = SemanticBinding(JavaLanguage().parser, JavaSemanticSyntax())
    source = Source("Demo.java", content.encode(), Language.JAVA)
    assert not binding.parser.parse(source, Policy()).root.has_error, content
    index = _index(Language.JAVA, "Demo.java", content, binding)
    assert index.lookup("encode", index.classes["Demo"], value=True) is not None
