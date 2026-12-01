"""A declared result and the type evidence it provides are separate readings of one field."""

import pytest
from tree_sitter import Node

from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.engine import check
from pluvy.languages.go.plugin import GoLanguage
from pluvy.languages.go.semantic_syntax import GoSemanticSyntax
from pluvy.languages.java.plugin import JavaLanguage
from pluvy.languages.java.semantic_syntax import JavaSemanticSyntax
from pluvy.languages.javascript.plugin import JavaScriptLanguage
from pluvy.languages.javascript.semantic_syntax import JavaScriptSemanticSyntax
from pluvy.languages.python.plugin import PythonLanguage
from pluvy.languages.python.semantic_syntax import PythonSemanticSyntax
from pluvy.languages.rust.plugin import RustLanguage
from pluvy.languages.rust.semantic_syntax import RustSemanticSyntax
from pluvy.languages.typescript.plugin import TypeScriptLanguage
from pluvy.languages.typescript.semantic_syntax import TypeScriptSemanticSyntax
from pluvy.parsing.treesitter import walk
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.source import Language, Source

_DECLARED_RESULT_CASES: list[tuple[Language, str, str, SemanticBinding, bool]] = [
    (
        Language.PYTHON,
        "app.py",
        "class Box:\n"
        "    def __init__(self, value: int) -> None:\n"
        "        self.value = value\n"
        "\n"
        "\n"
        "def make() -> Box:\n"
        "    return Box(1)\n"
        "\n"
        "\n"
        "def run():\n"
        "    return make().value\n",
        SemanticBinding(PythonLanguage().parser, PythonSemanticSyntax()),
        True,
    ),
    (
        Language.GO,
        "app.go",
        "package demo\n"
        "\n"
        "type Box struct {\n"
        "\tValue int\n"
        "}\n"
        "\n"
        "func make() (Box, error) {\n"
        "\treturn Box{}, nil\n"
        "}\n"
        "\n"
        "func run() {\n"
        "\tbox, _ := make()\n"
        "\t_ = box.Value\n"
        "}\n",
        SemanticBinding(GoLanguage().parser, GoSemanticSyntax()),
        True,
    ),
    (
        Language.JAVA,
        "Demo.java",
        "public class Demo {\n"
        "    static Box make() { return new Box(); }\n"
        "\n"
        "    static int run() { return make().value; }\n"
        "}\n"
        "\n"
        "class Box { int value; }\n",
        SemanticBinding(JavaLanguage().parser, JavaSemanticSyntax()),
        True,
    ),
    (
        Language.JAVASCRIPT,
        "app.js",
        "export function run(value) {\n  return value;\n}\n",
        SemanticBinding(JavaScriptLanguage().parser, JavaScriptSemanticSyntax()),
        False,
    ),
    (
        Language.TYPESCRIPT,
        "app.ts",
        "class Box {\n"
        "  value: number = 1;\n"
        "}\n"
        "\n"
        "function make(): Box {\n"
        "  return new Box();\n"
        "}\n"
        "\n"
        "function run(): number {\n"
        "  return make().value;\n"
        "}\n",
        SemanticBinding(TypeScriptLanguage().parser, TypeScriptSemanticSyntax()),
        True,
    ),
    (
        Language.TSX,
        "app.tsx",
        "class Box {\n"
        "  value: number = 1;\n"
        "}\n"
        "\n"
        "export function make(): Box {\n"
        "  return new Box();\n"
        "}\n",
        SemanticBinding(TypeScriptLanguage().parser, TypeScriptSemanticSyntax()),
        True,
    ),
    (
        Language.RUST,
        "lib.rs",
        "struct Box { value: i32 }\n"
        "\n"
        "fn make() -> Box { Box { value: 1 } }\n"
        "\n"
        "fn run() -> i32 { make().value }\n",
        SemanticBinding(RustLanguage().parser, RustSemanticSyntax()),
        True,
    ),
]

_CLASSIFIED_MEMBER_CASES: list[tuple[Language, str, str, SemanticBinding, tuple[str, str]]] = [
    (
        Language.PYTHON,
        "app.py",
        "class Box:\n"
        "    def __init__(self, value: int) -> None:\n"
        "        self.value = value\n"
        "\n"
        "\n"
        "def make() -> Box:\n"
        "    return Box(1)\n"
        "\n"
        "\n"
        "def run() -> int:\n"
        "    return make().value\n",
        SemanticBinding(PythonLanguage().parser, PythonSemanticSyntax()),
        ("make", "Box"),
    ),
    (
        Language.GO,
        "app.go",
        "package demo\n"
        "\n"
        "type Box struct {\n"
        "\tValue int\n"
        "}\n"
        "\n"
        "func make() (Box, error) {\n"
        "\treturn Box{}, nil\n"
        "}\n"
        "\n"
        "func run() int {\n"
        "\tbox, _ := make()\n"
        "\treturn box.Value\n"
        "}\n",
        SemanticBinding(GoLanguage().parser, GoSemanticSyntax()),
        ("make", "Box"),
    ),
    (
        Language.JAVA,
        "Demo.java",
        "public class Demo {\n"
        "    static Box make() { return new Box(); }\n"
        "\n"
        "    static int run() { return make().value; }\n"
        "}\n"
        "\n"
        "class Box { int value; }\n",
        SemanticBinding(JavaLanguage().parser, JavaSemanticSyntax()),
        ("make", "Box"),
    ),
    (
        Language.TYPESCRIPT,
        "app.ts",
        "class Box {\n"
        "  value: number = 1;\n"
        "}\n"
        "\n"
        "function make(): Box {\n"
        "  return new Box();\n"
        "}\n"
        "\n"
        "function run(): number {\n"
        "  return make().value;\n"
        "}\n",
        SemanticBinding(TypeScriptLanguage().parser, TypeScriptSemanticSyntax()),
        ("make", "Box"),
    ),
    (
        Language.TYPESCRIPT,
        "promise.ts",
        "class Box {\n"
        "  value: number = 1;\n"
        "}\n"
        "\n"
        "function make(): Promise<Box> {\n"
        "  return Promise.resolve(new Box());\n"
        "}\n",
        SemanticBinding(TypeScriptLanguage().parser, TypeScriptSemanticSyntax()),
        ("make", "Box"),
    ),
]

_RESULT_CONTRACT_CASES: list[tuple[Language, str, str, bool]] = [
    (
        Language.PYTHON,
        "none.py",
        "def run() -> None:\n    pass\n\n\ndef go() -> None:\n    run()\n",
        False,
    ),
    (
        Language.PYTHON,
        "no_return.py",
        "from typing import NoReturn\n\n\ndef stop() -> NoReturn:\n"
        "    raise SystemExit\n\n\ndef go() -> None:\n    stop()\n",
        False,
    ),
    (
        Language.PYTHON,
        "value.py",
        "def make() -> int:\n    return 1\n\n\ndef go() -> None:\n    make()\n",
        True,
    ),
    (
        Language.PYTHON,
        "bare.py",
        "def make():\n    return 1\n\n\ndef go() -> None:\n    make()\n",
        True,
    ),
    (
        Language.GO,
        "empty.go",
        "package demo\n\nfunc make() () {\n}\n\nfunc run() {\n\tmake()\n}\n",
        False,
    ),
    (
        Language.GO,
        "bare.go",
        "package demo\n\nfunc make() {\n}\n\nfunc run() {\n\tmake()\n}\n",
        False,
    ),
    (
        Language.GO,
        "value.go",
        "package demo\n\nfunc make() (int, error) {\n"
        "\treturn 1, nil\n}\n\nfunc run() {\n\tmake()\n}\n",
        True,
    ),
    (
        Language.JAVA,
        "VoidReturn.java",
        "public class VoidReturn {\n"
        "    static void ping() {}\n"
        "\n"
        "    static void run() { ping(); }\n"
        "}\n",
        False,
    ),
    (
        Language.JAVA,
        "BoxedVoid.java",
        "public class BoxedVoid {\n"
        "    static Void ping() { return null; }\n"
        "\n"
        "    static void run() { ping(); }\n"
        "}\n",
        True,
    ),
    (
        Language.JAVA,
        "Generic.java",
        "public class Generic {\n"
        "    static <R> R make() { return null; }\n"
        "\n"
        "    static void run() { make(); }\n"
        "}\n",
        True,
    ),
    (
        Language.TYPESCRIPT,
        "void.ts",
        "function ping(): void {}\n\nfunction run(): void {\n  ping();\n}\n",
        False,
    ),
    (
        Language.TYPESCRIPT,
        "undefined.ts",
        "function ping(): undefined {}\n\nfunction run(): void {\n  ping();\n}\n",
        False,
    ),
    (
        Language.TYPESCRIPT,
        "never.ts",
        "function stop(): never { throw new Error(); }\n\nfunction run(): void {\n  stop();\n}\n",
        False,
    ),
    (
        Language.TYPESCRIPT,
        "any.ts",
        "function make(): any { return 1; }\n\nfunction run(): void {\n  make();\n}\n",
        True,
    ),
    (
        Language.TYPESCRIPT,
        "unknown.ts",
        "function make(): unknown { return 1; }\n\nfunction run(): void {\n  make();\n}\n",
        True,
    ),
    (
        Language.RUST,
        "unit.rs",
        "fn act() -> () {}\n\nfn run() { act(); }\n",
        False,
    ),
    (
        Language.RUST,
        "bare.rs",
        "fn act() {}\n\nfn run() { act(); }\n",
        False,
    ),
    (
        Language.RUST,
        "value.rs",
        "fn make() -> i32 { 1 }\n\nfn run() { make(); }\n",
        True,
    ),
]


def _index(language: Language, path: str, content: str, binding: SemanticBinding) -> SemanticIndex:
    source = Source(path, content.encode(), language)
    session = AnalysisSession(Policy())
    session.prepare((source,), {language: binding})
    return session.context(source, binding.parser).require_index()


class _UnwrappedResultSyntax(PythonSemanticSyntax):
    """Report the class a wrapper names as the evidence of a declared result."""

    def result_type(self, node: Node, declared: Node) -> Node | None:
        """Keep the written declaration while offering the class its wrapper names."""
        wrapped = tuple(
            child for child in walk(declared) if child.type == "type" and child != declared
        )
        return wrapped[0] if wrapped else super().result_type(node, declared)


@pytest.mark.parametrize(
    ("language", "path", "content", "binding", "declares"),
    _DECLARED_RESULT_CASES,
    ids=[case[0].value + "-" + case[1] for case in _DECLARED_RESULT_CASES],
)
def test_a_declared_result_is_its_own_type_evidence(
    language: Language,
    path: str,
    content: str,
    binding: SemanticBinding,
    declares: bool,
) -> None:
    """Every grammar reads a declared result as the result and as its own type evidence.

    A grammar that declares no result keeps both fields empty, so the pair never claims
    evidence the snapshot does not have.
    """
    source = Source(path, content.encode(), language)
    assert not binding.parser.parse(source, Policy()).root.has_error, content
    index = _index(language, path, content, binding)
    functions = tuple(index.functions.values())
    assert functions
    declared = tuple(symbol for symbol in functions if symbol.annotation is not None)
    assert bool(declared) is declares
    for symbol in functions:
        assert symbol.result_type is symbol.annotation
        if symbol.annotation is None:
            assert symbol.annotation_text == ""
        else:
            assert symbol.annotation_text


@pytest.mark.parametrize(
    ("language", "path", "content", "binding", "expected"),
    _CLASSIFIED_MEMBER_CASES,
    ids=[case[0].value + "-" + case[4][0] + "-" + case[4][1] for case in _CLASSIFIED_MEMBER_CASES],
)
def test_a_typed_result_still_classifies_the_members_its_callers_read(
    language: Language,
    path: str,
    content: str,
    binding: SemanticBinding,
    expected: tuple[str, str],
) -> None:
    """A declared result names the class its members belong to, including a wrapped result.

    ``Promise<Box>`` and a multi-value Go result both reach the class they name, so the
    type evidence the index reads is the same object the grammar declared.
    """
    name, type_name = expected
    source = Source(path, content.encode(), language)
    assert not binding.parser.parse(source, Policy()).root.has_error, content
    index = _index(language, path, content, binding)
    symbol = next(symbol for symbol in index.functions.values() if symbol.name == name)
    assert symbol.type_name == type_name
    assert symbol.class_scope is not None and symbol.class_scope.owner == type_name


@pytest.mark.parametrize(
    ("language", "path", "content", "discarded"),
    _RESULT_CONTRACT_CASES,
    ids=[case[0].value + "-" + case[1] for case in _RESULT_CONTRACT_CASES],
)
def test_a_discarded_call_reports_only_a_result_the_declaration_proves(
    language: Language,
    path: str,
    content: str,
    discarded: bool,
) -> None:
    """The result contracts keep reading the declaration, not its type evidence.

    An absent result, the unit type and the declared no-result names report nothing, while
    a value, a boxed or generic Java result and a broad TypeScript result still report the
    discarded value. The unannotated function keeps reporting the value its body returns.
    """
    findings = check(Source(path, content.encode(), language), Policy())
    returns = tuple(finding for finding in findings if finding.rule == "unused.return")
    assert bool(returns) is discarded


def test_type_evidence_reads_the_result_only_for_a_function() -> None:
    """Read a function's type from its result evidence and a field's from its annotation."""
    content = "class Box:\n    value: int = 1\n\n\ndef make() -> Box:\n    return Box()\n"
    binding = SemanticBinding(PythonLanguage().parser, PythonSemanticSyntax())
    index = _index(Language.PYTHON, "app.py", content, binding)
    function = next(symbol for symbol in index.functions.values() if symbol.name == "make")
    assert function.result_type is function.annotation
    assert function.type_evidence() is function.result_type
    declared = next(symbol for symbol in index.symbols() if symbol.kind == "field")
    assert declared.result_type is None
    assert declared.annotation is not None
    assert declared.type_evidence() is declared.annotation


def test_a_grammar_can_report_evidence_that_differs_from_its_declaration() -> None:
    """The index derives a function's type from the hook, so a grammar may name another type.

    A declaration of ``Wrapper[Box]`` stays the written result the result contracts read,
    while the hook offers the class the wrapper names, and the index derives the function's
    type from that class instead, including after a reassignment of the function name.
    """
    content = (
        "class Wrapper:\n"
        "    value: int = 1\n"
        "\n"
        "\n"
        "class Box:\n"
        "    inner: int = 2\n"
        "\n"
        "\n"
        "def make() -> Wrapper[Box]:\n"
        "    return Wrapper()\n"
        "\n"
        "\n"
        "make = make\n"
    )
    binding = SemanticBinding(PythonLanguage().parser, _UnwrappedResultSyntax())
    index = _index(Language.PYTHON, "app.py", content, binding)
    function = next(symbol for symbol in index.functions.values() if symbol.name == "make")
    assert function.annotation is not None and function.annotation_text
    assert function.result_type is not None and function.result_type is not function.annotation
    assert len(function.writes) == 1
    assert function.type_name == "Box"
    assert function.class_scope is not None and function.class_scope.owner == "Box"
