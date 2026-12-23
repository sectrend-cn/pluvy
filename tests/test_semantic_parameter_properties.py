"""Parameter-property reads use a lightweight overlay over linked primary indexes."""

from pathlib import Path

import pytest
from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.cli import main
from pluvy.diagnostics import Finding, Report
from pluvy.languages.typescript.semantic_syntax import TypeScriptSemanticSyntax
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import SemanticSyntax, Symbol
from pluvy.semantics.parameter_properties import (
    ParameterPropertyEvidence,
    ParameterPropertyResolution,
)
from pluvy.semantics.project import ProjectUsage
from pluvy.source import Language, Source

_MODELS = (
    "export class Box<T> { constructor(public readonly value: T) {} }\n"
    "export class Item {\n"
    "  constructor(public value: number) {}\n"
    "  read(): number { return this.value; }\n"
    "}\n"
)
_CONSUMER = (
    'import { Box } from "./models";\n'
    "export class Child extends Box<number> {\n"
    "  read(): number { return this.value; }\n"
    "}\n"
)


def _indexes(files: tuple[tuple[str, str], ...]) -> tuple[SemanticIndex, ...]:
    parser = tree_parser(Language.TYPESCRIPT)
    syntax = TypeScriptSemanticSyntax()
    policy = Policy()
    return tuple(
        SemanticIndex(
            parser.parse(Source(path, code.encode(), Language.TYPESCRIPT), policy),
            syntax,
        )
        for path, code in files
    )


def _overlay(indexes: tuple[SemanticIndex, ...]) -> ParameterPropertyEvidence:
    members = tuple(
        (index, index.syntax.parameter_property_syntax() or index.syntax) for index in indexes
    )
    return ParameterPropertyEvidence(members)


def _scope_bindings(
    index: SemanticIndex,
) -> tuple[tuple[int, tuple[int, ...], tuple[tuple[str, int], ...]], ...]:
    return tuple(
        (
            scope.node.id,
            tuple(base.node.id for base in scope.bases),
            tuple((name, symbol.node.id) for name, symbol in scope.parameter_properties.items()),
        )
        for scope in index.scopes
    )


def test_parameter_property_evidence_does_not_construct_second_index(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    initializations = 0
    original_init = SemanticIndex.__init__

    def counted_init(self: SemanticIndex, context: TreeContext, syntax: SemanticSyntax) -> None:
        nonlocal initializations
        initializations += 1
        original_init(self, context, syntax)

    refresh_calls = 0
    original_refresh = SemanticIndex.refresh

    def counted_refresh(self: SemanticIndex) -> None:
        nonlocal refresh_calls
        refresh_calls += 1
        original_refresh(self)

    monkeypatch.setattr(SemanticIndex, "__init__", counted_init)
    monkeypatch.setattr(SemanticIndex, "refresh", counted_refresh)
    indexes = _indexes((("models.ts", _MODELS), ("consumer.ts", _CONSUMER)))
    project = ProjectUsage(indexes)
    project.prepare()
    before = tuple(_scope_bindings(index) for index in indexes)
    evidence = project.evidence()
    after = tuple(_scope_bindings(index) for index in indexes)
    assert initializations == len(indexes)
    assert len(indexes) <= refresh_calls <= 2 * len(indexes)
    assert before == after
    assert any(
        symbol.node.id in evidence.contract_reads
        for index in indexes
        for symbol in index.symbols()
        if symbol.kind == "parameter"
    )


def test_parameter_property_evidence_maps_class_scopes_to_parameters() -> None:
    indexes = _indexes(
        (
            (
                "sample.ts",
                "export class Item {\n"
                "  constructor(public value: number) {}\n"
                "  read(): number { return this.value; }\n"
                "}\n",
            ),
        )
    )
    ProjectUsage(indexes).prepare()
    overlay = _overlay(indexes)
    index = indexes[0]
    item_scope = index.scopes[index.classes["Item"]]
    assert item_scope.parameter_properties == {}
    properties = overlay.replay.parameter_properties[id(item_scope)]
    assert list(properties) == ["value"]
    parameter = properties["value"]
    constructor_id = next(
        node_id for node_id, symbol in index.functions.items() if symbol.name == "constructor"
    )
    constructor_scope = next(scope for scope in index.scopes if scope.node.id == constructor_id)
    assert parameter.kind == "parameter"
    assert parameter.name == "value"
    assert constructor_scope.symbols["value"] is parameter


@pytest.mark.parametrize(("expression", "main_bases"), [("Base", 1), ("Alias", 0)])
def test_parameter_property_bases_are_loose_and_independent(
    expression: str, main_bases: int
) -> None:
    code = (
        "export class Base { constructor(public value: number) {} }\n"
        "const Alias = Base;\n"
        f"export class Child extends {expression} {{ read(): number {{ return this.value; }} }}\n"
    )
    indexes = _indexes((("sample.ts", code),))
    ProjectUsage(indexes).prepare()
    index = indexes[0]
    base_scope = index.scopes[index.classes["Base"]]
    child_scope = index.scopes[index.classes["Child"]]
    assert len(child_scope.bases) == main_bases
    overlay = _overlay(indexes)
    assert overlay.replay.bases[id(child_scope)] == (base_scope,)
    assert len(child_scope.bases) == main_bases
    assert overlay.replay.parameter_properties[id(base_scope)]["value"].kind == "parameter"


def test_parameter_property_evidence_resolves_member_chains_linearly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nested member chains resolve each prefix once per query without recursion."""
    prefix = (
        "export class Item { constructor(public value: number) {} } "
        "console.log(new Item(1).value); "
        "export class Link { next: Link = this; } "
    )
    calls = 0
    original = ParameterPropertyResolution.resolve

    def counted(
        self: ParameterPropertyResolution, index: SemanticIndex, node: Node
    ) -> Symbol | None:
        nonlocal calls
        calls += 1
        return original(self, index, node)

    monkeypatch.setattr(ParameterPropertyResolution, "resolve", counted)
    counts: dict[int, int] = {}
    for depth in (6, 9, 12):
        code = prefix + f"export function read(x: Link) {{ return x{'.next' * depth}; }}"
        indexes = _indexes((("sample.ts", code),))
        ProjectUsage(indexes).prepare()
        overlay = _overlay(indexes)
        calls = 0
        assert overlay.used_declarations()
        counts[depth] = calls
    assert counts[6] < counts[9] < counts[12]
    assert counts[9] - counts[6] == counts[12] - counts[9]


def test_used_declarations_does_not_create_overlay_states() -> None:
    code = _MODELS + "const item = new Item(1); console.log(item.value);\n"
    indexes = _indexes((("sample.ts", code),))
    ProjectUsage(indexes).prepare()
    overlay = _overlay(indexes)
    states = overlay.replay._states
    before = len(states)
    assert before > 0
    assert overlay.used_declarations()
    assert len(states) == before


def _audit_files(
    root: Path,
    capsys: pytest.CaptureFixture[str],
    files: dict[str, str],
) -> tuple[int, tuple[Finding, ...], str]:
    (root / ".pluvy").mkdir()
    (root / ".pluvy/pluvy.json").write_text("{}")
    for path, code in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(code)
    exit_code = main(["--root", str(root), "--all", "--format", "json"])
    captured = capsys.readouterr()
    report = Report.model_validate_json(captured.out)
    return exit_code, report.findings, captured.err


def _union_sources(
    extension: str,
    import_kind: str,
    target: str,
    mixed: bool,
) -> dict[str, str]:
    alias = "Alias" if import_kind == "alias" else "Other"
    import_line = {
        "normal": "import {Other} from './lib';",
        "type": "import type {Other} from './lib';",
        "alias": "import {Other as Alias} from './lib';",
    }[import_kind]
    union = f"{alias} | Item"
    item = "export class Item { constructor(public value: number) {} }\n"
    body = {
        "parameter": (
            f"export function read(x: {union}) {{ return x.value; }}\n"
            "console.log(read(new Item(42)));\n"
        ),
        "field": (
            f"export class Holder {{ item: {union} = new Item(1); "
            "read(): number { return this.item.value; } }\n"
            "console.log(new Holder().read());\n"
        ),
        "return": (
            f"export function make(x: {union}): {union} {{ return x; }}\n"
            "console.log(make(new Item(42)).value);\n"
        ),
    }[target]
    sources = {
        f"lib.{extension}": "export class Other { value = 0; }\n",
        f"use.{extension}": f"{import_line}\n{item}{body}",
    }
    if mixed:
        sources["main.go"] = (
            "package widgets\n\ntype Box struct { Value int }\n\n"
            "func (b Box) Read() int { return b.Value }\n"
        )
        sources["helper.js"] = "export const ready = true;\n"
    return sources


@pytest.mark.parametrize("extension", ["ts", "tsx"])
@pytest.mark.parametrize("import_kind", ["normal", "type", "alias"])
@pytest.mark.parametrize("target", ["parameter", "field", "return"])
def test_imported_union_prefix_preserves_parameter_property(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    extension: str,
    import_kind: str,
    target: str,
) -> None:
    exit_code, findings, stderr = _audit_files(
        tmp_path,
        capsys,
        _union_sources(extension, import_kind, target, False),
    )
    assert exit_code == 0
    assert findings == ()
    assert "AnalysisError" not in stderr


@pytest.mark.parametrize("extension", ["ts", "tsx"])
@pytest.mark.parametrize("import_kind", ["normal", "type", "alias"])
@pytest.mark.parametrize("target", ["parameter", "field", "return"])
def test_mixed_session_imported_union_prefix_preserves_parameter_property(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    extension: str,
    import_kind: str,
    target: str,
) -> None:
    exit_code, findings, stderr = _audit_files(
        tmp_path,
        capsys,
        _union_sources(extension, import_kind, target, True),
    )
    assert exit_code == 0
    assert findings == ()
    assert "AnalysisError" not in stderr


@pytest.mark.parametrize(
    ("files", "exit_code", "expected"),
    [
        (
            {
                "lib.ts": "export class Other { value = 0; }\n",
                "use.ts": (
                    "import {Other} from './lib';\n"
                    "export class Item { constructor(public value: number) {} }\n"
                    "export function read(x: Other) { return x.value; }\n"
                ),
            },
            1,
            (
                Finding(
                    path="use.ts",
                    line=2,
                    column=40,
                    rule="unused.parameter",
                    message="Parameter 'value' has no resolved read usage in the audited snapshots",
                ),
            ),
        ),
        (
            {
                "lib.ts": "export class Other { value = 0; }\n",
                "use.ts": (
                    "import {Other} from './lib';\n"
                    "export class Item { value = 0; }\n"
                    "export function read(x: Other | Item) { return x.value; }\n"
                ),
            },
            1,
            (
                Finding(
                    path="lib.ts",
                    line=1,
                    column=22,
                    rule="unused.field",
                    message="Field 'value' has no resolved read usage in the audited snapshots",
                ),
            ),
        ),
    ],
)
def test_union_prefix_negative_controls_keep_baseline_findings(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    files: dict[str, str],
    exit_code: int,
    expected: tuple[Finding, ...],
) -> None:
    actual_exit, actual_findings, stderr = _audit_files(tmp_path, capsys, files)
    assert actual_exit == exit_code
    assert actual_findings == expected
    assert "AnalysisError" not in stderr


def _declaration_field_sources(
    extension: str,
    import_kind: str,
    field_kind: str,
    mixed: bool,
    control: str,
) -> dict[str, str]:
    alias = "Alias" if import_kind == "alias" else "Other"
    import_line = {
        "normal": "import {Other} from './lib';",
        "type": "import type {Other} from './lib';",
        "alias": "import {Other as Alias} from './lib';",
    }[import_kind]
    item = "export class Item {\n  constructor(public value: number) {}\n}\n"
    if field_kind == "union":
        field = f"class A {{ link!: {alias} | Item; }}\n"
    else:
        field = "interface View { value: number; }\nclass A { link!: View; }\n"
    if control == "direct":
        writer = (
            "export class Writer {\n"
            "  constructor(public x: A) {}\n"
            "  write(a: A) {\n"
            "    a.link = new Item(1);\n"
            "  }\n"
            "}\n"
        )
    else:
        assignment = "" if control == "noWrite" else "    this.x = x;\n"
        writer = (
            "export class Writer {\n"
            "  constructor(public x: A) {\n" + assignment + "  }\n"
            "  write() {\n"
            "    this.x.link = new Item(1);\n"
            "  }\n"
            "}\n"
        )
    reader = "export function read(a: A) {\n  return a.link.value;\n}\n"
    sources = {
        f"lib.{extension}": "export class Other { value = 0; }\n",
        f"use.{extension}": f"{import_line}\n{item}{field}{writer}{reader}",
    }
    if mixed:
        sources["main.go"] = (
            "package widgets\n\ntype Box struct { Value int }\n\n"
            "func (b Box) Read() int { return b.Value }\n"
        )
        sources["helper.js"] = "export const ready = true;\n"
    return sources


def _unused_parameter(path: str, line: int, column: int, name: str) -> Finding:
    return Finding(
        path=path,
        line=line,
        column=column,
        rule="unused.parameter",
        message=f"Parameter '{name}' has no resolved read usage in the audited snapshots",
    )


def _declaration_field_expectation(
    extension: str, field_kind: str, control: str
) -> tuple[int, tuple[Finding, ...]]:
    path = f"use.{extension}"
    value = _unused_parameter(path, 3, 22, "value")
    writer_x = _unused_parameter(path, 7 if field_kind == "union" else 8, 22, "x")
    if control == "direct":
        return (1, (value, writer_x)) if field_kind == "union" else (1, (writer_x,))
    if field_kind == "union":
        return 0, ()
    return 1, (value,)


def _declaration_field_cases() -> tuple[tuple[str, str, str, bool, str], ...]:
    return tuple(
        (extension, import_kind, field_kind, mixed, control)
        for extension in ("ts", "tsx")
        for import_kind in ("normal", "type", "alias")
        for field_kind in ("union", "interface")
        for mixed in (False, True)
        for control in ("main", "noWrite", "direct")
    )


@pytest.mark.parametrize("case", _declaration_field_cases())
def test_constructor_property_receiver_write_keeps_declared_field_evidence(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str, str, bool, str],
) -> None:
    """Writing through a parameter property preserves declaration-phase field evidence."""
    extension, import_kind, field_kind, mixed, control = case
    exit_code, findings, stderr = _audit_files(
        tmp_path,
        capsys,
        _declaration_field_sources(extension, import_kind, field_kind, mixed, control),
    )
    expected_exit, expected = _declaration_field_expectation(extension, field_kind, control)
    assert exit_code == expected_exit
    assert findings == expected
    assert "AnalysisError" not in stderr
