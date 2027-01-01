"""Exercise independent grammar registration and snapshot compatibility boundaries."""

from dataclasses import dataclass, field

import pytest

from pluvy.analysis.analyzer import TypedAnalyzer
from pluvy.analysis.context import TreeContext
from pluvy.analysis.contracts import ContextParser
from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.architecture.options import (
    DispatchOptions,
    ObjectModelOptions,
    OwnershipOptions,
    StructureOptions,
)
from pluvy.diagnostics import AnalysisError, ParseWarning, SyntaxFailure
from pluvy.engine import check
from pluvy.imports import PythonImports, RelativeImportResolver, TreeImports
from pluvy.languages.javascript.plugin import JavaScriptLanguage
from pluvy.languages.python.semantic_syntax import PythonSemanticSyntax
from pluvy.metrics.options import FunctionSizeOptions
from pluvy.plugins.builtins import builtin_analyzers, builtin_registry, tree_parser
from pluvy.plugins.bundles import BundleRegistry
from pluvy.plugins.languages import LanguageRegistry
from pluvy.plugins.profiles import AnalysisProfile
from pluvy.plugins.registry import AnalyzerRegistry
from pluvy.policy.contracts import CheckerOptions
from pluvy.policy.models import Boundary, Checkers, ImportOptions, Policy
from pluvy.policy.type_options import TypeContractOptions
from pluvy.semantics.boundaries import BoundaryRule
from pluvy.semantics.encoding_options import BroadTypeOptions
from pluvy.semantics.failure_options import FailureHandlingOptions
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import SemanticSyntax, UsageEvidence
from pluvy.semantics.project import ProjectUsage
from pluvy.semantics.projection.options import GuardedProjectionOptions
from pluvy.semantics.testing.options import (
    TestDeletionOptions as DeletionOptions,
)
from pluvy.semantics.testing.options import (
    TestIntegrityOptions as IntegrityOptions,
)
from pluvy.source import Language, LanguageDefinition, Source


def test_language_discovery_registers_without_any_rules() -> None:
    registry = LanguageRegistry()
    language = Language("independent")
    registry.register(LanguageDefinition(language, (".example",)))
    assert registry.language_for("nested/source.example") == language
    with pytest.raises(AnalysisError, match="Conflicting language suffix"):
        registry.register(LanguageDefinition(Language("ambiguous"), (".new", ".example")))
    assert registry.language_for("source.new") is None


@pytest.mark.parametrize(
    ("language", "content", "expected"),
    [
        (Language.GO, b'package p\nimport "vendor"', ("vendor",)),
        (Language.JAVASCRIPT, b'import value from "vendor";', ("vendor",)),
        (Language.TYPESCRIPT, b'import value = require("vendor");', ("vendor",)),
        (Language.TYPESCRIPT, b'import value = require(/* loader */ "vendor");', ("vendor",)),
        (Language.JAVASCRIPT, b'const value = require("vendor");', ("vendor",)),
        (Language.JAVASCRIPT, b'const value = require(/* loader */ "vendor");', ("vendor",)),
        (
            Language.JAVASCRIPT,
            b'const value = import(/* webpackIgnore: true */ "vendor");',
            ("vendor",),
        ),
        (
            Language.JAVASCRIPT,
            b'const value = import("vendor", { with: { type: "json" } });',
            ("vendor",),
        ),
        (
            Language.JAVASCRIPT,
            b'const value = import(/* options */ "vendor", /* meta */ { with: {} });',
            ("vendor",),
        ),
        (Language.JAVASCRIPT, b'const value = import(("node:path"));', ("node:path",)),
        (Language.JAVASCRIPT, b'const value = require(("node:os"));', ("node:os",)),
        (Language.JAVASCRIPT, b'const value = require((/* c */ "node:os"));', ("node:os",)),
        (Language.JAVASCRIPT, b'const value = require((((("node:fs")))));', ("node:fs",)),
        (Language.JAVASCRIPT, b'const value = import(("node:fs"), options);', ("node:fs",)),
        (Language.JAVASCRIPT, b'const value = import("node:fs", options);', ("node:fs",)),
        (Language.JAVASCRIPT, b'const value = import("node:fs", (options));', ("node:fs",)),
        (
            Language.JAVASCRIPT,
            b'const value = import(("node:fs"), ((options)));',
            ("node:fs",),
        ),
        (
            Language.JAVASCRIPT,
            b'const value = import("node:fs", cfg.importOptions);',
            ("node:fs",),
        ),
        (Language.JAVASCRIPT, b'const value = import("node:fs", makeOpts());', ("node:fs",)),
        (Language.JAVASCRIPT, b'const value = import("node:fs", ({ with: {} }));', ("node:fs",)),
        (
            Language.JAVASCRIPT,
            b'const value = import("node:fs", await loadOptions());',
            ("node:fs",),
        ),
        (Language.TYPESCRIPT, b'const value = import(("node:path"));', ("node:path",)),
        (Language.TYPESCRIPT, b'const value = require(("node:os"));', ("node:os",)),
        (
            Language.TYPESCRIPT,
            b'const value = import("node:fs", cfg.importOptions);',
            ("node:fs",),
        ),
        (
            Language.TYPESCRIPT,
            b'const value = import("node:fs", await loadOptions());',
            ("node:fs",),
        ),
        (Language.TSX, b'const value = import(("node:path"));', ("node:path",)),
        (Language.TSX, b'const value = require(("node:os"));', ("node:os",)),
        (
            Language.TSX,
            b'const value = import("node:fs", cfg.importOptions);',
            ("node:fs",),
        ),
        (
            Language.TSX,
            b'const value = import("node:fs", await loadOptions());',
            ("node:fs",),
        ),
        (Language.JAVASCRIPT, b"const value = require(name);", ()),
        (Language.JAVASCRIPT, b"const value = import(name);", ()),
        (Language.JAVASCRIPT, b'const value = require("one", "two");', ()),
        (Language.JAVASCRIPT, b'const value = import("one", "two");', ()),
        (Language.JAVASCRIPT, b'const value = import("one", { with: {} }, "extra");', ()),
        (Language.JAVASCRIPT, b'const value = import("one", options, "extra");', ()),
        (Language.JAVASCRIPT, b'const value = import("one", 123);', ()),
        (Language.JAVASCRIPT, b'const value = import("one", true);', ()),
        (Language.JAVASCRIPT, b'const value = import("one", false);', ()),
        (Language.JAVASCRIPT, b'const value = import("one", null);', ()),
        (Language.JAVASCRIPT, b'const value = import("one", undefined);', ()),
        (Language.JAVASCRIPT, b'const value = import("one", `tpl`);', ()),
        (Language.JAVASCRIPT, b'const value = import("one", ("two"));', ()),
        (Language.JAVASCRIPT, b'const value = import("one", (null));', ()),
        (Language.JAVASCRIPT, b'const value = import(("a", "b"));', ()),
        (Language.JAVASCRIPT, b'const value = require(("a", "b"));', ()),
        (Language.JAVASCRIPT, b'const value = import("a", (options, extra));', ()),
        (Language.JAVASCRIPT, b'const value = require(("ven\\x64or"));', ()),
        (Language.JAVASCRIPT, b'const value = import(("ven\\x64or"));', ()),
        (Language.JAVASCRIPT, b'const value = require("ven\\x64or");', ()),
        (Language.JAVASCRIPT, b'const value = import("ven\\x64or");', ()),
        (Language.JAVASCRIPT, b"const value = import(`tpl${name}`);", ()),
        (Language.JAVASCRIPT, b'import value from "ven\\x64or";', ()),
        (Language.JAVASCRIPT, b'const value = import("node:fs", ());', ()),
        (Language.JAVASCRIPT, b'const value = import("node:fs", (/* c */));', ()),
        (Language.JAVASCRIPT, b'const value = import("node:fs", ...opts);', ()),
        (Language.JAVASCRIPT, b'const value = import("node:fs", (...opts));', ()),
        (Language.TYPESCRIPT, b'const value = import("node:fs", ...opts);', ()),
        (Language.TSX, b'const value = import("node:fs", ());', ()),
        (Language.JAVASCRIPT, b'const value = import("node:fs", -1);', ()),
        (Language.JAVASCRIPT, b'const value = import("node:fs", (+2));', ()),
        (Language.JAVASCRIPT, b'const value = import("node:fs", !true);', ()),
        (Language.JAVASCRIPT, b'const value = import("node:fs", void 0);', ()),
        (Language.TYPESCRIPT, b'const value = import("node:fs", -1);', ()),
        (Language.TYPESCRIPT, b'const value = import("node:fs", (+2));', ()),
        (Language.TYPESCRIPT, b'const value = import("node:fs", !true);', ()),
        (Language.TYPESCRIPT, b'const value = import("node:fs", void 0);', ()),
        (Language.TSX, b'const value = import("node:fs", -1);', ()),
        (Language.TSX, b'const value = import("node:fs", (+2));', ()),
        (Language.TSX, b'const value = import("node:fs", !true);', ()),
        (Language.TSX, b'const value = import("node:fs", void 0);', ()),
    ],
)
def test_compatibility_dependency_facade_retains_literal_semantics(
    language: Language, content: bytes, expected: tuple[str, ...]
) -> None:
    source = Source("sample", content, language)
    context = TreeContext(source, tree_parser(language).tree(source), Policy())
    assert tuple(item.module for item in TreeImports().extract(context)) == expected


def test_python_import_facade_preserves_module_and_member_evidence() -> None:
    source = Source("pkg/source.py", b"from .model import Entity as Alias\n", Language.PYTHON)
    context = TreeContext(source, tree_parser(source.language).tree(source), Policy())
    assert tuple(item.module for item in PythonImports().extract(context)) == (
        "pkg.model",
        "pkg.model.Entity",
    )


def test_relative_resolver_facade_preserves_normalized_source_identity() -> None:
    source = Source("pkg/source.js", b'import value from "./model.js";', Language.JAVASCRIPT)
    context = JavaScriptLanguage().parser.parse(source, Policy())
    dependency = TreeImports().extract(context)[0]
    assert RelativeImportResolver().names(dependency, source) == (
        "./model.js",
        "pkg/model.js",
        "pkg/model",
    )


def test_typescript_import_require_uses_shared_architecture_policy() -> None:
    source = Source("app.ts", b'import item = require("vendor");\nitem();', Language.TYPESCRIPT)
    boundary = Boundary(name="blocked vendor", sources=("*.ts",), forbidden_imports=("vendor",))
    policy = Policy(checkers=Checkers(architecture_import=ImportOptions(boundaries=(boundary,))))
    findings = tuple(
        finding for finding in check(source, policy) if finding.rule == "architecture.import"
    )
    assert len(findings) == 1
    assert findings[0].line == 1
    assert findings[0].message == "blocked vendor: forbidden dependency vendor"


@pytest.mark.parametrize(
    ("language", "path", "source_pattern"),
    [
        (Language.JAVASCRIPT, "app.js", "*.js"),
        (Language.TYPESCRIPT, "app.ts", "*.ts"),
        (Language.TSX, "app.tsx", "*.tsx"),
    ],
)
def test_js_family_commented_and_option_imports_report_forbidden_dependencies(
    language: Language, path: str, source_pattern: str
) -> None:
    content = (
        b'const fs = require(/* loader */ "node:fs");\n'
        b'const path = import(/* webpackIgnore: true */ "node:path");\n'
        b'const data = import("node:fs", { with: { type: "json" } });\n'
        b'const wrapped = require(("node:fs"));\n'
        b'const parenthesized = import(("node:path"));\n'
        b'const optioned = import("node:fs", options);\n'
    )
    boundary = Boundary(name="frontend", sources=(source_pattern,), forbidden_imports=("node:*",))
    policy = Policy(checkers=Checkers(architecture_import=ImportOptions(boundaries=(boundary,))))
    findings = tuple(
        finding
        for finding in check(Source(path, content, language), policy)
        if finding.rule == "architecture.import"
    )
    assert [finding.message for finding in findings] == [
        "frontend: forbidden dependency node:fs",
        "frontend: forbidden dependency node:path",
        "frontend: forbidden dependency node:fs",
        "frontend: forbidden dependency node:fs",
        "frontend: forbidden dependency node:path",
        "frontend: forbidden dependency node:fs",
    ]


def test_parenthesized_require_binds_commonjs_module_import() -> None:
    source = Source("app.js", b'const fs = require(("node:fs"));\n', Language.JAVASCRIPT)
    analyzers = {analyzer.definition.language: analyzer for analyzer in builtin_analyzers()}
    binding = analyzers[Language.JAVASCRIPT].semantic_binding
    assert binding is not None
    context = tree_parser(Language.JAVASCRIPT).parse(source, Policy())
    index = SemanticIndex(context, binding.syntax.for_session())
    assert [(entry.name, entry.module) for entry in index.import_entries()] == [("fs", "node:fs")]


@pytest.mark.parametrize(
    "content",
    [
        b'const one = require("node:fs", "extra");\n',
        b'const two = import("node:fs", "extra");\n',
        b"const three = import(`node:fs`);\n",
        b'const four = require("node:\\x66s");\n',
        b"const five = import(nodeName);\n",
        b'const six = import("node:fs", ());\n',
        b'const seven = import("node:fs", (/* c */));\n',
        b'const eight = import("node:fs", ...opts);\n',
        b'const nine = import("node:fs", -1);\n',
        b'const ten = import("node:fs", (+2));\n',
        b'const eleven = import("node:fs", !true);\n',
        b'const twelve = import("node:fs", void 0);\n',
    ],
)
def test_js_family_non_literal_call_forms_are_not_dependencies(content: bytes) -> None:
    boundary = Boundary(name="frontend", sources=("*.js",), forbidden_imports=("node:*",))
    policy = Policy(checkers=Checkers(architecture_import=ImportOptions(boundaries=(boundary,))))
    findings = tuple(
        finding
        for finding in check(Source("app.js", content, Language.JAVASCRIPT), policy)
        if finding.rule == "architecture.import"
    )
    assert findings == ()


def test_selected_semantic_snapshot_takes_precedence_over_stale_reference() -> None:
    selected = Source(
        "app.py", b"def action(value: int) -> int:\n    return value\n", Language.PYTHON
    )
    stale = Source("app.py", b"def action(stale: int) -> int:\n    return 1\n", Language.PYTHON)
    registry = builtin_registry()
    assert registry.analyze_sources((selected,), Policy(), (stale,)) == registry.analyze_sources(
        (selected,), Policy()
    )


def test_conflicting_semantic_snapshots_fail_before_linking() -> None:
    first = Source("app.py", b"value: int = 1\n", Language.PYTHON)
    second = Source("app.py", b"value: str = 'second'\n", Language.PYTHON)
    with pytest.raises(AnalysisError, match="Conflicting semantic snapshots"):
        assert builtin_registry().analyze_sources((first, second), Policy()) == ()


class _RejectingSemanticParser(ContextParser):
    """Reject a snapshot while exposing parse lifetime for session recovery evidence."""

    def __init__(self) -> None:
        self.calls = 0

    def parse(self, source: Source, policy: Policy) -> TreeContext:
        self.calls += 1
        raise SyntaxFailure(
            (ParseWarning(path=source.path, line=1, column=1, message="semantic grammar rejected"),)
        )


def test_rejected_semantic_snapshot_is_parsed_and_warned_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    parser = _RejectingSemanticParser()
    bundles = BundleRegistry()
    bundles.register(BoundaryRule())
    analyzer = TypedAnalyzer(
        "rejected",
        LanguageDefinition(Language.PYTHON, (".py",)),
        parser,
        bundles,
        AnalysisProfile(("type.boundary",)),
        PythonSemanticSyntax(),
    )
    registry = AnalyzerRegistry()
    registry.register(analyzer)
    source = Source("rejected.py", b"invalid", Language.PYTHON)
    assert registry.analyze_sources((source, source), Policy()) == ()
    assert parser.calls == 1
    assert caplog.text.count("semantic grammar rejected") == 1


def _only_policy(*enabled: str, third_party_modules: tuple[str, ...] = ()) -> Policy:
    """Keep only the named checkers enabled through typed policy options."""

    def selected(name: str) -> bool:
        return name in enabled

    checkers = Checkers(
        flow_handling=FailureHandlingOptions(enabled=selected("flow.handling")),
        test_integrity=IntegrityOptions(enabled=selected("test.integrity")),
        test_deletion=DeletionOptions(enabled=selected("test.deletion")),
        guarded_projection=GuardedProjectionOptions(
            enabled=selected("structure.guarded_projection")
        ),
        type_annotation=CheckerOptions(enabled=selected("type.annotation")),
        type_signature=CheckerOptions(enabled=selected("type.signature")),
        type_assertion=CheckerOptions(enabled=selected("type.assertion")),
        type_suppression=CheckerOptions(enabled=selected("type.suppression")),
        imports_wildcard=CheckerOptions(enabled=selected("imports.wildcard")),
        type_contract=TypeContractOptions(enabled=selected("type.contract")),
        type_boundary=CheckerOptions(enabled=selected("type.boundary")),
        unused_parameter=CheckerOptions(enabled=selected("unused.parameter")),
        unused_function=CheckerOptions(enabled=selected("unused.function")),
        unused_field=CheckerOptions(enabled=selected("unused.field")),
        unused_return=CheckerOptions(enabled=selected("unused.return")),
        type_broad=BroadTypeOptions(enabled=selected("type.broad")),
        architecture_owner=OwnershipOptions(enabled=selected("architecture.owner")),
        architecture_structure=StructureOptions(enabled=selected("architecture.structure")),
        architecture_import=ImportOptions(enabled=selected("architecture.import")),
        architecture_dispatch=DispatchOptions(enabled=selected("architecture.dispatch")),
        architecture_object_model=ObjectModelOptions(enabled=selected("architecture.object_model")),
        function_size=FunctionSizeOptions(enabled=selected("function_size")),
    )
    return Policy(checkers=checkers, third_party_modules=third_party_modules)


@dataclass
class _Preparation:
    """Record which languages build indexes and which project stages run."""

    index_languages: list[Language] = field(default_factory=list)
    linked: list[tuple[Language, ...]] = field(default_factory=list)
    prepared: int = 0
    evidenced: int = 0
    sessions: list[AnalysisSession] = field(default_factory=list)


def _observe_preparation(monkeypatch: pytest.MonkeyPatch) -> _Preparation:
    observation = _Preparation()
    original_index = SemanticIndex.__init__
    original_link = ProjectUsage.link
    original_prepare = ProjectUsage.prepare
    original_evidence = ProjectUsage.evidence
    original_session = AnalysisSession.prepare

    def counted_index(self: SemanticIndex, context: TreeContext, syntax: SemanticSyntax) -> None:
        observation.index_languages.append(context.source.language)
        original_index(self, context, syntax)

    def counted_link(self: ProjectUsage) -> None:
        observation.linked.append(tuple(index.context.source.language for index in self.indexes))
        original_link(self)

    def counted_prepare(self: ProjectUsage) -> None:
        observation.prepared += 1
        original_prepare(self)

    def counted_evidence(self: ProjectUsage) -> UsageEvidence:
        observation.evidenced += 1
        return original_evidence(self)

    def captured_session(
        self: AnalysisSession,
        sources: tuple[Source, ...],
        bindings: dict[Language, SemanticBinding],
        prepare_usage: bool = True,
    ) -> None:
        observation.sessions.append(self)
        original_session(self, sources, bindings, prepare_usage)

    monkeypatch.setattr(SemanticIndex, "__init__", counted_index)
    monkeypatch.setattr(ProjectUsage, "link", counted_link)
    monkeypatch.setattr(ProjectUsage, "prepare", counted_prepare)
    monkeypatch.setattr(ProjectUsage, "evidence", counted_evidence)
    monkeypatch.setattr(AnalysisSession, "prepare", captured_session)
    return observation


_GO_FIXTURE = (
    b"package pkg\n\n"
    b"type SN struct {\n"
    b"\tA int\n"
    b"\tB string\n"
    b"}\n\n"
    b"func (s *SN) Compute(x int) int {\n"
    b"\treturn s.A + x\n"
    b"}\n"
)
_PYTHON_TOOL = b"import os\nfrom os import *\n\ndef ok() -> int:\n    return 1\n"


def _mixed_sources() -> tuple[tuple[Source, ...], Source]:
    go_sources = tuple(Source(f"pkg/f{index}.go", _GO_FIXTURE, Language.GO) for index in range(15))
    return go_sources, Source("tool.py", _PYTHON_TOOL, Language.PYTHON)


def test_wildcard_only_skips_semantic_indexes_and_project_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observation = _observe_preparation(monkeypatch)
    go_sources, python_source = _mixed_sources()
    sources = (*go_sources, python_source)
    findings = builtin_registry().analyze_sources(sources, _only_policy("imports.wildcard"))
    assert observation.index_languages == []
    assert observation.linked == []
    assert (observation.prepared, observation.evidenced) == (0, 0)
    assert [
        (finding.path, finding.line, finding.column, finding.rule, finding.message)
        for finding in findings
    ] == [("tool.py", 2, 1, "imports.wildcard", "Import explicit supported names")]
    analyzers = {analyzer.definition.language: analyzer for analyzer in builtin_analyzers()}
    assert not analyzers[Language.PYTHON].needs_semantics(_only_policy("imports.wildcard"))
    assert not builtin_registry().needs_usage(sources, _only_policy("imports.wildcard"))
    assert builtin_registry().needs_usage(sources, _only_policy("unused.field"))
    session = observation.sessions[-1]
    for source in sources:
        context = session.context(source, tree_parser(source.language))
        assert context.semantic_index is None
        assert context.usage_evidence is None


def test_suppression_only_indexes_python_without_full_usage_preparation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observation = _observe_preparation(monkeypatch)
    go_sources, python_source = _mixed_sources()
    sources = (*go_sources, python_source)
    findings = builtin_registry().analyze_sources(sources, _only_policy("type.suppression"))
    assert findings == ()
    assert observation.index_languages == [Language.PYTHON]
    assert (observation.prepared, observation.evidenced) == (0, 0)
    assert observation.linked == [(Language.PYTHON,)]
    analyzers = {analyzer.definition.language: analyzer for analyzer in builtin_analyzers()}
    assert analyzers[Language.PYTHON].needs_semantics(_only_policy("type.suppression"))
    session = observation.sessions[-1]
    for source in go_sources:
        context = session.context(source, tree_parser(source.language))
        assert context.semantic_index is None
        assert context.usage_evidence is None


def test_usage_consumer_indexes_reference_language_for_member_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observation = _observe_preparation(monkeypatch)
    store = Source(
        "store.py",
        b"class Store:\n    def __init__(self) -> None:\n        self._pending = 1\n",
        Language.PYTHON,
    )
    web = Source(
        "web.js",
        b"export function render(o) { return o._pending; }\n",
        Language.JAVASCRIPT,
    )
    findings = builtin_registry().analyze_sources((store,), Policy(), (store, web))
    assert sorted(observation.index_languages, key=lambda item: item.value) == [
        Language.JAVASCRIPT,
        Language.PYTHON,
    ]
    assert findings == ()


def test_reference_language_is_not_indexed_when_no_usage_consumer_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observation = _observe_preparation(monkeypatch)
    go_references, python_source = _mixed_sources()
    findings = builtin_registry().analyze_sources(
        (python_source,), _only_policy("imports.wildcard"), go_references
    )
    assert observation.index_languages == []
    assert observation.linked == []
    assert (observation.prepared, observation.evidenced) == (0, 0)
    assert [
        (finding.path, finding.line, finding.column, finding.rule, finding.message)
        for finding in findings
    ] == [("tool.py", 2, 1, "imports.wildcard", "Import explicit supported names")]


def test_reference_language_is_not_indexed_for_non_usage_semantic_rules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observation = _observe_preparation(monkeypatch)
    go_references, python_source = _mixed_sources()
    findings = builtin_registry().analyze_sources(
        (python_source,), _only_policy("type.suppression"), go_references
    )
    assert findings == ()
    assert observation.index_languages == [Language.PYTHON]
    assert observation.linked == [(Language.PYTHON,)]
    assert (observation.prepared, observation.evidenced) == (0, 0)
