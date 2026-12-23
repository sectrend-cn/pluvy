"""Constructor properties retain declaration identity across member reads."""

import subprocess
from collections import Counter
from pathlib import Path

import pytest

from pluvy.cli import main
from pluvy.diagnostics import Finding, Report
from pluvy.engine import check
from pluvy.policy.models import Policy
from pluvy.source import Language, Source

_CHAIN_HOPS = 1250
_PROPERTY_CLASS = "export class Item { constructor(public value: number) {} } "


def _unused(code: str, language: Language = Language.TYPESCRIPT) -> tuple[Finding, ...]:
    findings = check(Source("sample.ts", code.encode(), language), Policy())
    return tuple(f for f in findings if f.rule in {"unused.parameter", "unused.field"})


@pytest.mark.parametrize("language", [Language.TYPESCRIPT, Language.TSX])
@pytest.mark.parametrize(
    "modifier",
    [
        "public",
        "protected",
        "private",
        "readonly",
        "public readonly",
        "protected readonly",
        "private readonly",
    ],
)
def test_this_read_uses_parameter_property(language: Language, modifier: str) -> None:
    code = (
        f"export class Item {{ constructor({modifier} value: number) {{}} "
        "read(): number { return this.value; } }"
    )
    assert _unused(code, language) == ()


@pytest.mark.parametrize("declaration", ["value: number", "value: number = 1", "value?: number"])
def test_unread_property_retains_parameter_diagnostic(declaration: str) -> None:
    code = f"export class Item {{ constructor(public {declaration}) {{}} }}"
    findings = _unused(code)
    assert len(findings) == 1
    assert findings[0].rule == "unused.parameter"
    assert findings[0].column == code.index("value") + 1


@pytest.mark.parametrize(
    "body", ["this.value = 2;", "value = 2;", "const item = {value: 2}; console.log(item.value);"]
)
def test_writes_and_unrelated_object_reads_do_not_use_property(body: str) -> None:
    code = f"export class Item {{ constructor(public value: number = 1) {{ {body} }} }}"
    findings = tuple(f for f in _unused(code) if f.rule == "unused.parameter")
    assert len(findings) == 1
    assert findings[0].rule == "unused.parameter"


@pytest.mark.parametrize(
    "use",
    [
        "console.log(new Item(1).value);",
        "const item = new Item(1); console.log(item.value);",
        "export function read(item: Item): number { return item.value; }",
        "export class Child extends Item { read(): number { return this.value; } }",
    ],
)
def test_external_and_inherited_reads_use_property(use: str) -> None:
    code = "export class Item { constructor(public value: number) {} } " + use
    assert _unused(code) == ()


@pytest.mark.parametrize(
    "code",
    [
        "export class Box<T> { constructor(readonly value: T) {} "
        "read(): T { return this.value; } }",
        "export class Box<T> { constructor(readonly value: T) {} } "
        "export function read(box: Box<number>): number { return box.value; }",
        "export class Item { constructor(readonly value: number = 1) {} "
        "read(): number { return this.value; } }",
        "export class Item { constructor(readonly value?: number) {} "
        "read(): number | undefined { return this.value; } }",
        "export class State { record(): number { return 1; } } "
        "export class Item { constructor(private readonly state: State = new State()) {} "
        "read(): number { return this.state.record(); } }",
    ],
)
def test_generic_optional_and_default_properties(code: str) -> None:
    assert _unused(code) == ()


@pytest.mark.parametrize("body", ["console.log(value);", "const read = () => value; read();"])
def test_lexical_reads_still_use_parameter(body: str) -> None:
    code = f"export class Item {{ constructor(private value: number) {{ {body} }} }}"
    assert _unused(code) == ()


@pytest.mark.parametrize(
    "body",
    [
        "{ const value = 1; console.log(value); }",
        "function read(value: number): number { return value; } console.log(read(1));",
    ],
)
def test_shadowed_parameter_does_not_use_property(body: str) -> None:
    code = f"export class Item {{ constructor(private value: number) {{ {body} }} }}"
    findings = _unused(code)
    assert len(findings) == 1
    assert findings[0].column == code.index("value") + 1


@pytest.mark.parametrize("member", ["value = 1;", "constructor(public value: number) {}"])
def test_unrelated_same_named_members_do_not_use_property(member: str) -> None:
    code = (
        "export class Unread { constructor(public value: number) {} }\n"
        f"export class Read {{ {member} read(): number {{ return this.value; }} }}"
    )
    findings = _unused(code)
    assert len(findings) == 1
    assert (findings[0].rule, findings[0].line) == ("unused.parameter", 1)


def test_nested_same_named_class_keeps_property_identity() -> None:
    code = (
        "export class Item { constructor(public value: number) {} }\n"
        "export function read(): number {\n"
        "  class Item { constructor(public value: number) {} }\n"
        "  const item = new Item(1); return item.value;\n"
        "}"
    )
    findings = _unused(code)
    assert len(findings) == 1
    assert (findings[0].rule, findings[0].line) == ("unused.parameter", 1)


def test_child_property_does_not_use_shadowed_base_property() -> None:
    code = (
        "export class Base { constructor(public value: number) {} }\n"
        "export class Child extends Base { value = 2; read(): number { return this.value; } }"
    )
    findings = _unused(code)
    assert len(findings) == 1
    assert (findings[0].rule, findings[0].line) == ("unused.parameter", 1)


def test_method_parameter_is_distinct_from_property_read() -> None:
    code = (
        "export class Item {\n"
        "  constructor(private readonly value: number) {}\n"
        "  read(value: number): number { return this.value; }\n"
        "}"
    )
    findings = _unused(code)
    assert len(findings) == 1
    assert (findings[0].rule, findings[0].line) == ("unused.parameter", 3)


def test_ordinary_constructor_parameter_is_not_a_property() -> None:
    code = (
        "export class Item {\n"
        "  value = 1;\n"
        "  constructor(value: number) {}\n"
        "  read(): number { return this.value; }\n"
        "}"
    )
    findings = _unused(code)
    assert len(findings) == 1
    assert (findings[0].rule, findings[0].line) == ("unused.parameter", 3)


@pytest.mark.parametrize(
    "consumer",
    [
        'import {Used} from "./models"; '
        "export function read(item: Used<number>): number { return item.value; }",
        'import {Used as Base} from "./models"; '
        "export class Child extends Base<number> { read(): number { return this.value; } }",
    ],
)
def test_cross_file_reads_preserve_occurrence_identity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], consumer: str
) -> None:
    (tmp_path / ".pluvy").mkdir()
    (tmp_path / ".pluvy/pluvy.json").write_text("{}")
    (tmp_path / "models.ts").write_text(
        "export class Used<T> { constructor(public readonly value: T) {} }\n"
        "export class Unread<T> { constructor(public readonly value: T) {} }\n"
    )
    (tmp_path / "consumer.ts").write_text(consumer)
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    assert [(f.path, f.rule, f.line, f.column) for f in report.findings] == [
        ("models.ts", "unused.parameter", 2, 54)
    ]


def test_bare_outer_variable_does_not_read_instance_property() -> None:
    code = (
        "const value = 1;\n"
        "export class Item {\n"
        "  constructor(private value: number) {}\n"
        "  read(): number { return value; }\n"
        "}"
    )
    findings = _unused(code)
    assert len(findings) == 1
    assert (findings[0].rule, findings[0].line) == ("unused.parameter", 3)


def test_shadowed_base_class_retains_inherited_property_identity() -> None:
    code = (
        "export class Base { constructor(public value: number) {} }\n"
        "export function read(): number {\n"
        "  class Base { constructor(public value: number) {} }\n"
        "  class Child extends Base { read(): number { return this.value; } }\n"
        "  return new Child(1).read();\n"
        "}"
    )
    findings = _unused(code)
    assert len(findings) == 1
    assert (findings[0].rule, findings[0].line) == ("unused.parameter", 1)


@pytest.mark.parametrize("generic", ["", "<T>"])
def test_abstract_class_parameter_property_is_used(generic: str) -> None:
    code = (
        f"export abstract class Base{generic} {{ constructor(protected value: number) {{}} "
        "read(): number { return this.value; } }"
    )
    assert _unused(code) == ()


def test_outer_base_is_not_replaced_by_later_nested_class() -> None:
    code = (
        "export class Base { constructor(public value: number) {} }\n"
        "export class Child extends Base { read(): number { return this.value; } }\n"
        "export function nested() {\n"
        "  class Base { constructor(public value: number) {} }\n"
        "  return Base;\n"
        "}"
    )
    findings = _unused(code)
    assert len(findings) == 1
    assert (findings[0].rule, findings[0].line) == ("unused.parameter", 4)


def test_instanceof_read_uses_resolved_parameter_property() -> None:
    code = (
        "export class Value extends Error { constructor(readonly text: string) { super(); } }\n"
        "export class Other { constructor(readonly text: string) {} }\n"
        "export function read(value: Error): string {\n"
        "  return value instanceof Value ? value.text : value.message;\n"
        "}"
    )
    findings = _unused(code)
    assert len(findings) == 1
    assert (findings[0].rule, findings[0].line) == ("unused.parameter", 2)


def test_guarded_ternary_initializer_preserves_property_owner() -> None:
    code = (
        "export class Failure extends Error {\n"
        "  constructor(readonly status: number) { super(); }\n"
        "}\n"
        "export function read(): number {\n"
        "  try { throw new Error(); } catch (error) {\n"
        "    const failure = error instanceof Failure ? error : new Failure(503);\n"
        "    return failure.status;\n"
        "  }\n"
        "}"
    )
    assert _unused(code) == ()


@pytest.mark.parametrize(
    "body",
    [
        'return value instanceof Value ? "present" : value.text;',
        'if (value instanceof Value) { value = new Error(); return value.text; } return "";',
        'if (value instanceof Value) { const value = {text: "local"}; '
        'return value.text; } return "";',
        "if (value instanceof Value) { function read(value: Error) { return value.text; } "
        'return read(value); } return "";',
    ],
)
def test_guard_must_cover_the_same_unmodified_receiver(body: str) -> None:
    code = (
        "export class Value extends Error { constructor(readonly text: string) { super(); } }\n"
        f"export function read(value: Error): string {{ {body} }}"
    )
    findings = _unused(code)
    assert len(findings) == 1
    assert (findings[0].rule, findings[0].line) == ("unused.parameter", 1)


def test_read_after_property_write_still_counts() -> None:
    code = (
        "export class Item { constructor(public value: number) { this.value = 2; } "
        "read(): number { return this.value; } }"
    )
    assert _unused(code) == ()


def test_property_reads_do_not_change_return_diagnostics() -> None:
    code = (
        "export class State { read(): number { return 1; } }\n"
        "export class Item { constructor(private state: State) {} "
        "run(): void { this.state.read(); } }\n"
        "function value(): number { return 1; } value();"
    )
    findings = check(Source("sample.ts", code.encode(), Language.TYPESCRIPT), Policy())
    assert [(f.rule, f.line, f.message) for f in findings] == [
        ("unused.return", 3, "Return value from 'value' is discarded")
    ]


@pytest.mark.parametrize("other", ["Item", "Other"])
def test_conditional_receivers_require_agreeing_class_identities(other: str) -> None:
    code = (
        "export class Item { constructor(public value: number) {} }\n"
        "export class Other { constructor(public value: number) {} }\n"
        "export function read(flag: boolean): number {\n"
        f"  const item = flag ? new Item(1) : new {other}(2); return item.value;\n"
        "}"
    )
    findings = _unused(code)
    expected_lines = [2] if other == "Item" else [1, 2]
    assert [finding.line for finding in findings] == expected_lines


def test_unrelated_conditions_do_not_narrow_receiver() -> None:
    code = (
        "export class Value { constructor(readonly text: string) {} }\n"
        "export function read(value: Error, flag: boolean): string {\n"
        '  return flag ? value.text : "";\n'
        "}"
    )
    findings = _unused(code)
    assert len(findings) == 1
    assert (findings[0].rule, findings[0].line) == ("unused.parameter", 1)


def test_destructured_constructor_binding_is_not_a_property() -> None:
    code = (
        "export class Item {\n"
        "  value = 1;\n"
        "  constructor({value}: {value: number}) {}\n"
        "  read = (unused: number): number => this.value;\n"
        "}"
    )
    findings = tuple(f for f in _unused(code) if f.rule == "unused.parameter")
    assert [finding.line for finding in findings] == [3, 4]


def _forwarding_chain() -> str:
    """Spell a Rust function that forwards one generic receiver through many bindings."""
    hops = "".join(f"    let a{index} = a{index - 1};\n" for index in range(1, _CHAIN_HOPS + 1))
    return (
        "pub trait Item { fn count(&self) -> u32; }\n"
        "pub fn go<T: Item>(x: &T) -> u32 {\n"
        "    let a0 = x;\n"
        f"{hops}"
        f"    a{_CHAIN_HOPS}.count()\n"
        "}\n"
    )


def _policy_root(root: Path) -> None:
    (root / ".pluvy").mkdir()
    (root / ".pluvy/pluvy.json").write_text("{}")


def _chain_findings(capsys: pytest.CaptureFixture[str]) -> list[tuple[str, str, int]]:
    report = Report.model_validate_json(capsys.readouterr().out)
    return sorted((finding.path, finding.rule, finding.line) for finding in report.findings)


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(("git", "-C", str(root), *arguments), check=True, capture_output=True)


def _audit_sources(
    root: Path,
    capsys: pytest.CaptureFixture[str],
    *snippets: str,
) -> tuple[int, list[tuple[str, int, int, str]], str]:
    _policy_root(root)
    for name, snippet in zip(("models.ts", "use.ts", "view.ts"), snippets, strict=False):
        (root / name).write_text(snippet)
    exit_code = main(["--root", str(root), "--all", "--format", "json"])
    captured = capsys.readouterr()
    if not captured.out.strip():
        return exit_code, [], captured.err
    report = Report.model_validate_json(captured.out)
    errors = [
        (finding.path, finding.line, finding.column, finding.rule)
        for finding in report.findings
        if finding.severity == "error"
    ]
    return exit_code, errors, captured.err


def test_element_write_conflict_keeps_parameter_property_withdrawn(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snippet = (
        _PROPERTY_CLASS + "class Other {value=1;} const items=[new Item(1)]; "
        "const a=items[0]; items[0]=new Other(); console.log(a.value);"
    )
    exit_code, errors, _ = _audit_sources(tmp_path, capsys, snippet)
    assert exit_code == 1
    assert errors == [("models.ts", 1, 40, "unused.parameter")]


def test_cross_file_element_write_keeps_matching_alias_property(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code, errors, _ = _audit_sources(
        tmp_path,
        capsys,
        _PROPERTY_CLASS,
        'import {Item as Alias} from "./models"; export const items=[new Alias(1)];',
        'import {items} from "./use"; import {Item as Alias} from "./models"; '
        "items[0]=new Alias(2); console.log(items[0].value);",
    )
    assert exit_code == 0
    assert errors == []


def test_constructor_field_base_does_not_inherit_hidden_property(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snippet = (
        _PROPERTY_CLASS
        + "class Holder { constructor(public ctor: typeof Item) { this.ctor = ctor; } } "
        "const Base=new Holder(Item).ctor; "
        "export class Child extends Base { read() { return this.value; } }"
    )
    exit_code, errors, _ = _audit_sources(tmp_path, capsys, snippet)
    assert exit_code == 1
    assert errors == [("models.ts", 1, 40, "unused.parameter")]


def test_loose_base_member_write_binds_property_owner(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snippet = (
        _PROPERTY_CLASS + "interface D { extra: Item; } class D {} class Parent { d: D=new D(); } "
        "const Alias=Parent; "
        "export class Child extends Alias { read() { "
        "this.d.extra=new Item(1); return this.d.extra.value; } }"
    )
    exit_code, errors, _ = _audit_sources(tmp_path, capsys, snippet)
    assert exit_code == 0
    assert errors == []


def test_indirect_member_write_keeps_inherited_property_used(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snippet = (
        _PROPERTY_CLASS + "class D extends Item {} export class Holder { "
        "constructor(public d:D){this.d=d;} set(){this.d.value=2;} } "
        "console.log(new D(1).value);"
    )
    exit_code, errors, stderr = _audit_sources(tmp_path, capsys, snippet)
    assert exit_code == 0
    assert errors == []
    assert "AnalysisError" not in stderr
    assert "Architecture gate error" not in stderr


def test_direct_member_write_shadows_inherited_property(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snippet = (
        _PROPERTY_CLASS + "class D extends Item {} export class Holder { set(d:D){d.value=2;} } "
        "console.log(new D(1).value);"
    )
    exit_code, errors, _ = _audit_sources(tmp_path, capsys, snippet)
    assert exit_code == 1
    assert errors == [("models.ts", 1, 40, "unused.parameter")]


def test_cross_file_indirect_member_write_keeps_inherited_property_used(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    consumer = (
        'import { Item } from "./models"; class D extends Item {} '
        "export class Holder { constructor(public d:D){this.d=d;} "
        "set(){this.d.value=2;} } console.log(new D(1).value);"
    )
    exit_code, errors, stderr = _audit_sources(tmp_path, capsys, _PROPERTY_CLASS, consumer)
    assert exit_code == 0
    assert errors == []
    assert "AnalysisError" not in stderr
    assert "Architecture gate error" not in stderr


def test_mixed_language_self_referential_annotation_does_not_recurse(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _policy_root(tmp_path)
    (tmp_path / "models.ts").write_text(_PROPERTY_CLASS + "console.log(new Item(1).value);")
    (tmp_path / "reader.py").write_text(
        "import datetime as dt\ndef read(dt: dt.date) -> int:\n    return dt.day\n"
    )
    exit_code = main(["--root", str(tmp_path), "--all", "--format", "json"])
    captured = capsys.readouterr()
    report = Report.model_validate_json(captured.out)
    assert exit_code == 0
    assert report.findings == ()
    assert "AnalysisError" not in captured.err
    assert "Architecture gate error" not in captured.err


def test_type_query_annotation_terminates_with_baseline_unused_parameter(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snippet = _PROPERTY_CLASS + ("export function read(x: typeof x.value) { return x.value; }")
    exit_code, errors, stderr = _audit_sources(tmp_path, capsys, snippet)
    assert exit_code == 1
    assert errors == [("models.ts", 1, 40, "unused.parameter")]
    assert "AnalysisError" not in stderr
    assert "Architecture gate error" not in stderr


def test_deep_parameter_property_member_chain_does_not_abort_scan(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snippet = (
        _PROPERTY_CLASS
        + "console.log(new Item(1).value); "
        + "export class Link { next: Link = this; } "
        + "export function read(x: Link) { return x"
        + ".next" * 340
        + "; }"
    )
    exit_code, errors, stderr = _audit_sources(tmp_path, capsys, snippet)
    assert exit_code == 0
    assert errors == []
    assert "AnalysisError" not in stderr
    assert "Architecture gate error" not in stderr


def test_long_alias_chain_keeps_parameter_property_size_finding(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bindings = "".join(f"const x{index}=x{index - 1};" for index in range(1, 506))
    snippet = (
        _PROPERTY_CLASS
        + "console.log(new Item(1).value); "
        + "interface Link {next: Link} export function read(x0: Link) { "
        + bindings
        + "return x505.next; }"
    )
    exit_code, errors, stderr = _audit_sources(tmp_path, capsys, snippet)
    assert exit_code == 1
    assert errors == [("models.ts", 1, 127, "size.statements")]
    assert "AnalysisError" not in stderr
    assert "Architecture gate error" not in stderr


@pytest.mark.parametrize("companion", ["", ".js", ".ts", ".tsx"])
def test_rust_forwarding_chain_shares_a_session_with_script_snapshots(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], companion: str
) -> None:
    """Rust snapshots stay out of the script parameter-property evidence graph.

    The chain forwards a generic receiver far deeper than the interpreter's recursion
    limit, so a session that ran the Rust snapshot through that graph would abort the
    whole scan instead of reporting the two size findings the Rust snapshot owns.
    """
    _policy_root(tmp_path)
    (tmp_path / "lib.rs").write_text(_forwarding_chain())
    if companion:
        (tmp_path / f"view{companion}").write_text("export const ready = true;\n")
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 1
    assert _chain_findings(capsys) == [
        ("lib.rs", "size.lines", 2),
        ("lib.rs", "size.statements", 2),
    ]


def test_rust_forwarding_chain_keeps_a_script_in_a_sibling_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The session scope, not the shared directory, decides which snapshots join."""
    _policy_root(tmp_path)
    (tmp_path / "zzz.rs").write_text(_forwarding_chain())
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "aardvark.ts").write_text("export const ready = true;\n")
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 1
    assert _chain_findings(capsys) == [
        ("zzz.rs", "size.lines", 2),
        ("zzz.rs", "size.statements", 2),
    ]


@pytest.mark.parametrize("mode", ["--base", "--staged"])
def test_rust_forwarding_chain_survives_a_changed_script_snapshot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], mode: str
) -> None:
    """A changed script file never sends an unchanged Rust snapshot into that graph."""
    _policy_root(tmp_path)
    (tmp_path / "lib.rs").write_text(_forwarding_chain())
    view = tmp_path / "view.ts"
    view.write_text("export const ready = true;\n")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "gate@example.invalid")
    _git(tmp_path, "config", "user.name", "Gate Test")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "scripts")
    view.write_text("export const ready = false;\n")
    options = [mode] + (["HEAD"] if mode == "--base" else [])
    if mode == "--staged":
        _git(tmp_path, "add", "view.ts")
    assert main(["--root", str(tmp_path), *options, "--format", "json"]) == 0
    assert _chain_findings(capsys) == []


@pytest.mark.parametrize(
    ("code", "exit_code", "errors"),
    [
        (
            "export class Item { constructor(public value: number) {} } "
            "class A extends Item {} class B extends Item {} const x=new B(1); "
            "export class Writer {constructor(public x:A){this.x=x;} write(){x.value=2;} } "
            "console.log(new A(1).value);",
            0,
            [],
        ),
        (
            "export class Item { constructor(public value: number) {} } "
            "class A extends Item {} class B extends Item {} const x=new B(1); "
            "export class Writer {constructor(public x:A){this.x=x;} "
            "write(){this.x.value=2;} } console.log(new A(1).value);",
            0,
            [],
        ),
        (
            "export class Item { constructor(public value: number) {} } "
            "class A extends Item {} class B extends Item {} const x=new B(1); "
            "export class Writer {constructor(public x:A){this.x=x;} write(){x.value=2;} } "
            "console.log(new B(1).value);",
            1,
            [("models.ts", 1, 40, "unused.parameter")],
        ),
    ],
)
def test_outer_variable_member_assignments_keep_distinct_symbol_state(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    code: str,
    exit_code: int,
    errors: list[tuple[str, int, int, str]],
) -> None:
    actual_exit, actual_errors, _ = _audit_sources(tmp_path, capsys, code)
    assert actual_exit == exit_code
    assert actual_errors == errors


@pytest.mark.parametrize(
    "snippet",
    [
        _PROPERTY_CLASS
        + "class Other {value=1;} interface A {link:Item;} interface B {link:Item;} "
        "class A {} class B {} export function fill(x:A){for(x of [new B()]){"
        "x.link=new Item(1);}} export function change(a:A){a.link=new Other();} "
        "console.log(new B().link.value);",
        _PROPERTY_CLASS
        + "class Other {value=1;} interface A {link:Item;} interface B {link:Item;} "
        "class A {} class B {} export function fill(x:A,bs:B[]){for(x of bs){"
        "x.link=new Item(1);}} export function change(a:A){a.link=new Other();} "
        "export function read(b:B){return b.link.value;}",
    ],
)
def test_loop_reusing_parameter_keeps_distinct_member_state(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], snippet: str
) -> None:
    exit_code, errors, _ = _audit_sources(tmp_path, capsys, snippet)
    assert exit_code == 0
    assert errors == []


@pytest.mark.parametrize(
    ("body", "exit_code", "errors"),
    [
        (
            "    @classmethod\n    def read(cls) -> int:\n        return cls.value",
            0,
            [],
        ),
        (
            "    def read(self) -> int:\n        return self.value",
            1,
            [("reader.py", 3, 9, "unused.function")],
        ),
    ],
)
def test_python_implicit_receiver_reads_linked_parameter_property(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    body: str,
    exit_code: int,
    errors: list[tuple[str, int, int, str]],
) -> None:
    _policy_root(tmp_path)
    (tmp_path / "models.ts").write_text(_PROPERTY_CLASS)
    (tmp_path / "reader.py").write_text(
        "from models import Item\nclass Child(Item):\n" + body + "\n"
    )
    actual_exit = main(["--root", str(tmp_path), "--all", "--format", "json"])
    captured = capsys.readouterr()
    report = Report.model_validate_json(captured.out)
    actual_errors = [
        (finding.path, finding.line, finding.column, finding.rule)
        for finding in report.findings
        if finding.severity == "error"
    ]
    assert actual_exit == exit_code
    assert actual_errors == errors
    assert "AnalysisError" not in captured.err
    assert "Architecture gate error" not in captured.err


def test_long_forward_type_query_parameter_chain_reports_baseline_diagnostics(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    params = ",".join([f"x{index}:typeof x{index + 1}.k" for index in range(143)] + ["x143:Link"])
    snippet = (
        _PROPERTY_CLASS
        + "interface Link {k:Link;value:number;} export function f("
        + params
        + "){return x0.value;}"
    )
    exit_code, errors, stderr = _audit_sources(tmp_path, capsys, snippet)
    assert exit_code == 1
    assert Counter(rule for *_, rule in errors) == {
        "unused.parameter": 144,
        "size.parameters": 1,
    }
    assert "AnalysisError" not in stderr
    assert "Architecture gate error" not in stderr
