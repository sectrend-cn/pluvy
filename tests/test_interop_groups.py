"""Mixed-language sessions keep each interop group's uncertainty to itself.

The default interop group is shared by Python, Go, Java, JavaScript, TypeScript and TSX,
while Rust owns a separate group. A joint session over a mixed directory therefore reports
exactly what the Rust-only and six-language sessions report, whatever the snapshot order.
"""

from dataclasses import dataclass

import pytest
from test_language_adapters import _only_policy

from pluvy.analysis.analyzer import TypedAnalyzer
from pluvy.analysis.context import TreeContext
from pluvy.analysis.session import AnalysisSession, SemanticBinding
from pluvy.plugins.builtins import builtin_analyzers, builtin_registry
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import SemanticSyntax, UsageEvidence
from pluvy.source import Language, Source

_Findings = tuple[tuple[str, int, int, str], ...]


@dataclass(frozen=True)
class _Snapshot:
    """One in-memory source of a mixed-language corpus."""

    path: str
    code: str
    language: Language


@dataclass(frozen=True)
class _Case:
    """One mixed-language corpus and the findings a joint session must report."""

    name: str
    snapshots: tuple[_Snapshot, ...]
    groups: tuple[str, ...]
    expected: _Findings


_READS = _Case(
    name="reviewer-mixed-reads",
    snapshots=(
        _Snapshot(
            "store.py",
            "class Store:\n    def __init__(self) -> None:\n        self._pending = 1\n",
            Language.PYTHON,
        ),
        _Snapshot(
            "worker.rs",
            "pub trait Worker { fn _pending(&self); }\n"
            "pub fn run<T: Worker>(w: &T) { w._pending(); }\n",
            Language.RUST,
        ),
    ),
    groups=("", "rust"),
    expected=(("store.py", 3, 14, "unused.field"),),
)

_MODULES = _Case(
    name="reviewer-mixed-modules",
    snapshots=(
        _Snapshot(
            "app.py",
            "from lib import task\n\ndef go() -> None:\n    task()\n",
            Language.PYTHON,
        ),
        _Snapshot("lib.py", "def task() -> int:\n    return 7\n", Language.PYTHON),
        _Snapshot("lib.rs", "pub fn task() {}\n", Language.RUST),
    ),
    groups=("", "rust"),
    expected=(("app.py", 4, 5, "unused.return"),),
)

_COLLISIONS = _Case(
    name="same-named-fields-methods-modules-functions",
    snapshots=(
        _Snapshot(
            "Ledger.java",
            "public class Ledger {\n"
            "    private int total;\n"
            "\n"
            "    public Ledger(int total) {\n"
            "        this.total = total;\n"
            "    }\n"
            "}\n",
            Language.JAVA,
        ),
        _Snapshot(
            "app.py",
            "from lib import task\n\n\ndef go() -> None:\n    task()\n",
            Language.PYTHON,
        ),
        _Snapshot(
            "lib.py",
            "def task() -> int:\n    return 7\n\n\ndef helper() -> int:\n    return 1\n",
            Language.PYTHON,
        ),
        _Snapshot(
            "lib.rs",
            "use self::helper as h;\n"
            "\n"
            "fn helper() -> i32 {\n"
            "    1\n"
            "}\n"
            "\n"
            "pub fn task() {}\n"
            "\n"
            "pub fn run() -> i32 {\n"
            "    h()\n"
            "}\n",
            Language.RUST,
        ),
        _Snapshot(
            "meter.go",
            "package collide\n\ntype meter struct {\n\tcount int\n}\n"
            "\n"
            "func New() *meter {\n\treturn &meter{}\n}\n",
            Language.GO,
        ),
        _Snapshot(
            "panel.ts",
            "export class Panel {\n  private flush(): void {}\n  show(): void {}\n}\n",
            Language.TYPESCRIPT,
        ),
        _Snapshot(
            "store.py",
            "class Store:\n    def __init__(self) -> None:\n        self._pending = 1\n",
            Language.PYTHON,
        ),
        _Snapshot(
            "web.js", "export function render(o) {\n  return o.secret;\n}\n", Language.JAVASCRIPT
        ),
        _Snapshot(
            "worker.rs",
            "pub trait Worker {\n"
            "    fn _pending(&self);\n"
            "    fn flush(&self);\n"
            "    fn count(&self) -> i32;\n"
            "    fn total(&self) -> i32;\n"
            "}\n"
            "\n"
            "pub struct Vault {\n"
            "    secret: i32,\n"
            "    pub open: i32,\n"
            "}\n"
            "\n"
            "pub fn run<T: Worker>(w: &T) -> i32 {\n"
            "    w._pending();\n"
            "    w.flush();\n"
            "    w.count() + w.total()\n"
            "}\n"
            "\n"
            "pub fn make() -> Vault {\n"
            "    Vault { secret: 1, open: 2 }\n"
            "}\n",
            Language.RUST,
        ),
    ),
    groups=("", "rust"),
    expected=(
        ("Ledger.java", 2, 17, "unused.field"),
        ("app.py", 5, 5, "unused.return"),
        ("meter.go", 4, 2, "unused.field"),
        ("store.py", 3, 14, "unused.field"),
        ("worker.rs", 9, 5, "unused.field"),
        ("worker.rs", 10, 9, "unused.field"),
    ),
)

_SELF_IMPORT = _Case(
    name="rust-self-import-over-same-named-python-module",
    snapshots=(
        _Snapshot(
            "lib.rs",
            "mod inner {\n"
            "    pub fn task() {}\n"
            "}\n"
            "\n"
            "use self::inner::task;\n"
            "\n"
            "pub fn run() {\n"
            "    task();\n"
            "}\n",
            Language.RUST,
        ),
        _Snapshot(
            "lib.py",
            "class Store:\n    def __init__(self) -> None:\n        self._pending = 1\n",
            Language.PYTHON,
        ),
    ),
    groups=("", "rust"),
    expected=(("lib.py", 3, 14, "unused.field"),),
)

_PACKAGE_PEERS = _Case(
    name="go-and-java-share-directory-and-package-name",
    snapshots=(
        _Snapshot(
            "toolbox/metre.go",
            "package toolbox\n\ntype metre struct {\n\tcount int\n}\n"
            "\n"
            "func New() *metre {\n\treturn &metre{}\n}\n"
            "\n"
            "func use() int {\n\treturn probe()\n}\n",
            Language.GO,
        ),
        _Snapshot(
            "toolbox/Ledger.java",
            "package toolbox;\n"
            "\n"
            "public class Ledger {\n"
            "    private int total;\n"
            "\n"
            "    public Ledger(int total) {\n"
            "        this.total = total;\n"
            "    }\n"
            "\n"
            "    private static int probe() {\n"
            "        return 1;\n"
            "    }\n"
            "}\n",
            Language.JAVA,
        ),
    ),
    groups=("",),
    expected=(
        ("toolbox/Ledger.java", 4, 17, "unused.field"),
        ("toolbox/Ledger.java", 10, 24, "unused.function"),
        ("toolbox/metre.go", 4, 2, "unused.field"),
        ("toolbox/metre.go", 11, 6, "unused.function"),
    ),
)

_CASES = (_READS, _MODULES, _COLLISIONS, _SELF_IMPORT, _PACKAGE_PEERS)

_GROUPS: tuple[tuple[Language, str], ...] = (
    (Language.PYTHON, ""),
    (Language.GO, ""),
    (Language.JAVA, ""),
    (Language.JAVASCRIPT, ""),
    (Language.TYPESCRIPT, ""),
    (Language.TSX, ""),
    (Language.RUST, "rust"),
)


def _analyzers() -> dict[Language, TypedAnalyzer]:
    return {analyzer.definition.language: analyzer for analyzer in builtin_analyzers()}


def _bindings() -> dict[Language, SemanticBinding]:
    bindings: dict[Language, SemanticBinding] = {}
    for analyzer in builtin_analyzers():
        binding = analyzer.semantic_binding
        if binding is not None:
            bindings[analyzer.definition.language] = binding
    return bindings


def _findings(snapshots: tuple[_Snapshot, ...]) -> _Findings:
    policy = Policy()
    session = AnalysisSession(policy)
    analyzers = _analyzers()
    sources = tuple(
        Source(snapshot.path, snapshot.code.encode(), snapshot.language) for snapshot in snapshots
    )
    session.prepare(sources, _bindings())
    return tuple(
        sorted(
            (finding.path, finding.line, finding.column, finding.rule)
            for source in sources
            for finding in analyzers[source.language].analyze(source, policy, session)
        )
    )


def _selected(findings: _Findings, paths: frozenset[str]) -> _Findings:
    return tuple(finding for finding in findings if finding[0] in paths)


def _grouped(snapshots: tuple[_Snapshot, ...]) -> dict[str, tuple[_Snapshot, ...]]:
    """Partition snapshots by the interop group each language adapter declares."""
    bindings = _bindings()
    grouped: dict[str, tuple[_Snapshot, ...]] = {}
    for snapshot in snapshots:
        group = bindings[snapshot.language].syntax.interop_group()
        grouped[group] = (*grouped.get(group, ()), snapshot)
    return grouped


@pytest.mark.parametrize("case", _CASES, ids=[case.name for case in _CASES])
def test_joint_session_reports_the_documented_findings(case: _Case) -> None:
    """A mixed directory reports the collisions plan A keeps apart."""
    assert _findings(case.snapshots) == case.expected


@pytest.mark.parametrize("case", _CASES, ids=[case.name for case in _CASES])
def test_reversed_snapshot_order_reports_the_same_findings(case: _Case) -> None:
    """Module tables and uncertainty never depend on which language registered first."""
    assert _findings(tuple(reversed(case.snapshots))) == case.expected


@pytest.mark.parametrize("case", _CASES, ids=[case.name for case in _CASES])
def test_joint_session_equals_every_interop_group_session(case: _Case) -> None:
    """A joint session reports exactly what each interop group reports on its own."""
    joint = _findings(case.snapshots)
    grouped = _grouped(case.snapshots)
    assert set(grouped) == set(case.groups)
    for members in grouped.values():
        paths = frozenset(snapshot.path for snapshot in members)
        assert _selected(joint, paths) == _findings(members)


@pytest.mark.parametrize(
    ("language", "group"), _GROUPS, ids=[language.value for language, _ in _GROUPS]
)
def test_adapters_declare_their_interop_group(language: Language, group: str) -> None:
    """Only Rust leaves the shared default group."""
    assert _bindings()[language].syntax.interop_group() == group


def test_usage_evidence_scopes_member_names_by_group() -> None:
    """Grouped uncertainty never leaks a member name into another group."""
    evidence = UsageEvidence(
        {"": frozenset({"pending"}), "rust": frozenset({"_pending"})},
        frozenset({4, 9}),
    )
    assert evidence.uncertain("") == frozenset({"pending"})
    assert evidence.uncertain("rust") == frozenset({"_pending"})
    assert evidence.uncertain("go") == frozenset()
    assert evidence.contract_reads == frozenset({4, 9})


def test_typescript_semantic_peers_include_javascript_family(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A TypeScript-only semantic requirement still indexes its JavaScript family."""
    indexed: list[Language] = []
    original = SemanticIndex.__init__

    def counted_index(self: SemanticIndex, context: TreeContext, syntax: SemanticSyntax) -> None:
        indexed.append(context.source.language)
        original(self, context, syntax)

    monkeypatch.setattr(SemanticIndex, "__init__", counted_index)
    policy = _only_policy("type.assertion")
    sources = (
        Source(
            "app.ts",
            b"export function convert(value: unknown): number {\n  return value as number;\n}\n",
            Language.TYPESCRIPT,
        ),
        Source(
            "view.tsx",
            b"export function convert(value: unknown): number {\n  return value as number;\n}\n",
            Language.TSX,
        ),
        Source(
            "web.js", b"export function run(value) {\n  return value;\n}\n", Language.JAVASCRIPT
        ),
        Source(
            "meter.go",
            b"package demo\n\nfunc Run(value int) int {\n\treturn value\n}\n",
            Language.GO,
        ),
    )
    findings = builtin_registry().analyze_sources(sources, policy)
    assert sorted(language.value for language in indexed) == ["javascript", "tsx", "typescript"]
    assert {(finding.path, finding.rule) for finding in findings} == {
        ("app.ts", "type.assertion"),
        ("view.tsx", "type.assertion"),
    }
