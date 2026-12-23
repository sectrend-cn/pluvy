"""Connect explicitly imported declarations across the selected immutable snapshots."""

from dataclasses import dataclass

from pluvy.diagnostics import AnalysisError
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ImportedName, Scope, Symbol, SymbolKind, UsageEvidence
from pluvy.semantics.overrides import OverrideUsage
from pluvy.semantics.packages import PackageSymbols
from pluvy.semantics.parameter_properties import ParameterPropertyEvidence

type _SymbolKey = tuple[
    int,
    str,
    SymbolKind,
    str,
    int | None,
    tuple[int, ...],
    tuple[int, ...],
    int | None,
    int | None,
    int | None,
    int | None,
    bool,
    bool,
    bool,
    bool,
]
type _ScopeKey = tuple[
    int,
    tuple[int, ...],
    bool,
    bool,
    tuple[tuple[str, _SymbolKey], ...],
    tuple[tuple[str, _SymbolKey], ...],
]
type _IndexKey = tuple[
    tuple[_ScopeKey, ...],
    tuple[tuple[int, _SymbolKey], ...],
    tuple[tuple[int, _SymbolKey], ...],
    tuple[int, ...],
    tuple[str, ...],
]


@dataclass(frozen=True)
class _SymbolSnapshot:
    """Immutable state of one symbol that any refresh stage can write."""

    node_id: int
    name: str
    kind: SymbolKind
    type_name: str
    class_scope_id: int | None
    reads: tuple[int, ...]
    writes: tuple[int, ...]
    value_id: int | None
    annotation_id: int | None
    element_conflict_id: int | None
    target_id: int | None
    external: bool
    library: bool
    exported: bool
    binds_value: bool

    @classmethod
    def capture(cls, symbol: Symbol) -> "_SymbolSnapshot":
        """Capture one symbol's refresh-writable attributes in concrete immutable form."""
        return cls(
            node_id=symbol.node.id,
            name=symbol.name,
            kind=symbol.kind,
            type_name=symbol.type_name,
            class_scope_id=symbol.class_scope.node.id if symbol.class_scope is not None else None,
            reads=tuple(node.id for node in symbol.reads),
            writes=tuple(node.id for node in symbol.writes),
            value_id=symbol.value.id if symbol.value is not None else None,
            annotation_id=symbol.annotation.id if symbol.annotation is not None else None,
            element_conflict_id=(
                symbol.element_conflict.id if symbol.element_conflict is not None else None
            ),
            target_id=symbol.target.node.id if symbol.target is not None else None,
            external=symbol.external,
            library=symbol.library,
            exported=symbol.exported,
            binds_value=symbol.binds_value,
        )

    def _key(self) -> _SymbolKey:
        """Return all captured symbol fields as a concrete immutable tuple."""
        return (
            self.node_id,
            self.name,
            self.kind,
            self.type_name,
            self.class_scope_id,
            self.reads,
            self.writes,
            self.value_id,
            self.annotation_id,
            self.element_conflict_id,
            self.target_id,
            self.external,
            self.library,
            self.exported,
            self.binds_value,
        )


@dataclass(frozen=True)
class _ScopeSnapshot:
    """Immutable state of one scope that any refresh stage can write."""

    node_id: int
    bases: tuple[int, ...]
    abstract: bool
    externally_used: bool
    symbols: tuple[tuple[str, _SymbolSnapshot], ...]
    static_symbols: tuple[tuple[str, _SymbolSnapshot], ...]

    @classmethod
    def capture(cls, scope: Scope) -> "_ScopeSnapshot":
        """Capture base order, flags and ordered binding names with their symbols."""
        return cls(
            node_id=scope.node.id,
            bases=tuple(base.node.id for base in scope.bases),
            abstract=scope.abstract,
            externally_used=scope.externally_used,
            symbols=cls._symbols(scope.symbols),
            static_symbols=cls._symbols(scope.static_symbols),
        )

    @staticmethod
    def _symbols(table: dict[str, Symbol]) -> tuple[tuple[str, _SymbolSnapshot], ...]:
        return tuple((name, _SymbolSnapshot.capture(symbol)) for name, symbol in table.items())

    def _key(self) -> _ScopeKey:
        """Return all captured scope fields as a concrete immutable tuple."""
        return (
            self.node_id,
            self.bases,
            self.abstract,
            self.externally_used,
            tuple((name, symbol._key()) for name, symbol in self.symbols),
            tuple((name, symbol._key()) for name, symbol in self.static_symbols),
        )


@dataclass(frozen=True)
class _IndexSnapshot:
    """Immutable state of one index that any refresh stage can write."""

    scopes: tuple[_ScopeSnapshot, ...]
    functions: tuple[tuple[int, _SymbolSnapshot], ...]
    attached_members: tuple[tuple[int, _SymbolSnapshot], ...]
    declarations: tuple[int, ...]
    unresolved_reads: tuple[str, ...]

    @classmethod
    def capture(cls, index: SemanticIndex) -> "_IndexSnapshot":
        """Capture scopes, uncaptured functions, attached members, declarations and reads."""
        captured = {
            symbol.node.id
            for scope in index.scopes
            for table in (scope.symbols, scope.static_symbols)
            for symbol in table.values()
        }
        captured.update(symbol.node.id for symbol in index.attached_members.values())
        functions = tuple(
            (key, _SymbolSnapshot.capture(symbol))
            for key, symbol in index.functions.items()
            if symbol.node.id not in captured
        )
        return cls(
            scopes=tuple(_ScopeSnapshot.capture(scope) for scope in index.scopes),
            functions=functions,
            attached_members=tuple(
                (key, _SymbolSnapshot.capture(symbol))
                for key, symbol in index.attached_members.items()
            ),
            declarations=tuple(sorted(index.declarations)),
            unresolved_reads=tuple(sorted(index.unresolved_reads)),
        )

    def _key(self) -> _IndexKey:
        """Return all captured index fields as a concrete immutable tuple."""
        return (
            tuple(scope._key() for scope in self.scopes),
            tuple((key, symbol._key()) for key, symbol in self.functions),
            tuple((key, symbol._key()) for key, symbol in self.attached_members),
            self.declarations,
            self.unresolved_reads,
        )


@dataclass(frozen=True)
class _ProjectSnapshot:
    """Concrete immutable state of every project index across all refresh stages.

    Fields come from every write site in the five refresh stages:
    - ``_receivers`` binds implicit and explicit receiver symbols, annotations,
      symbol ``type_name``/``class_scope`` and function receiver evidence, adds
      declarations and inserts attached methods into owner scope symbols and the
      ordered ``attached_members`` table.
    - ``_inheritance`` rewrites each owner's ordered ``bases`` and ORs
      ``abstract`` and ``externally_used``.
    - ``_assignments`` adds or replaces scope ``symbols`` bindings and
      declarations, appends ordered ``writes`` and updates ``value``,
      ``annotation``, ``type_name``, ``class_scope`` and ``element_conflict``.
    - ``_iterations`` binds iteration targets into scope symbol tables and
      declarations and sets their ``class_scope``.
    - ``_reads`` appends ordered symbol ``reads`` and fills ``unresolved_reads``.

    Each scope snapshot keeps its ordered symbol and static-symbol names with
    complete symbol state; index snapshots keep function symbols not already
    captured by scope tables, ``attached_members`` key order, ``declarations``
    and ``unresolved_reads``. Memoization caches (``_roots``, ``_annotated``,
    ``ResolutionCache`` and the ``symbols()`` cache) are excluded because they
    hold no semantic state.
    """

    indexes: tuple[_IndexSnapshot, ...]

    @classmethod
    def capture(cls, indexes: tuple[SemanticIndex, ...]) -> "_ProjectSnapshot":
        """Capture every selected index in project order for itemwise equality."""
        return cls(tuple(_IndexSnapshot.capture(index) for index in indexes))

    def _key(self) -> tuple[_IndexKey, ...]:
        """Return every captured index state as a concrete immutable tuple."""
        return tuple(index._key() for index in self.indexes)


class ProjectUsage:
    """Resolve selected-file imports before evaluating unused declarations."""

    def __init__(self, indexes: tuple[SemanticIndex, ...]) -> None:
        self.indexes = indexes
        self.prepared = False
        self._linked = False
        self.packages = PackageSymbols(indexes)
        self.modules: dict[tuple[str, str], SemanticIndex] = {}
        for index in indexes:
            index.attach_packages(self.packages)
            group = self.packages.interop_group(index)
            for name in index.syntax.module_names(index.context):
                self.modules[(group, name)] = index

    def link(self) -> None:
        """Connect imports, packages and refreshed references without usage evidence."""
        if self._linked:
            return
        root_indexes = {index.context.root.id: index for index in self.indexes}
        for index in self.indexes:
            index.snapshot_indexes = root_indexes
            self._connect(index)
        before = _ProjectSnapshot.capture(self.indexes)
        for index in self.indexes:
            index.refresh()
        after = _ProjectSnapshot.capture(self.indexes)
        if before._key() != after._key():
            for index in self.indexes:
                index.refresh()
        for index in self.indexes:
            index.freeze_resolution()
        self._linked = True

    def prepare(self) -> None:
        """Own project linking and reference refresh before rule evaluation."""
        self.link()
        self.prepared = True

    def evidence(self) -> UsageEvidence:
        """Expose resolved facts without selecting or executing any rule policy."""
        if not self.prepared:
            raise AnalysisError("Project semantic evidence must be prepared before evaluation")
        contract_reads = (
            OverrideUsage(self.indexes)
            .used_declarations()
            .union(
                self._parameter_property_reads(),
                *(index.syntax.consumed_fields(index) for index in self.indexes),
            )
        )
        unresolved: dict[str, set[str]] = {}
        for index in self.indexes:
            group = index.syntax.interop_group()
            unresolved.setdefault(group, set()).update(index.unresolved_reads)
        for index in self.indexes:
            index.clear_resolution()
        return UsageEvidence(
            {group: frozenset(names) for group, names in unresolved.items()}, contract_reads
        )

    def _parameter_property_reads(self) -> frozenset[int]:
        groups = {index.syntax.interop_group() for index in self.indexes}
        used: set[int] = set()
        for group in sorted(groups):
            pairs = [
                (index, index.syntax.parameter_property_syntax())
                for index in self.indexes
                if index.syntax.interop_group() == group
            ]
            if not any(syntax is not None for _, syntax in pairs):
                continue
            members = tuple((index, syntax or index.syntax) for index, syntax in pairs)
            used.update(ParameterPropertyEvidence(members).used_declarations())
        return frozenset(used)

    def _connect(self, index: SemanticIndex) -> None:
        for entry in index.import_entries():
            peer = self._module(index, entry)
            local = index.lookup(entry.name, index.locations.get(entry.node.id, 0))
            if peer is None or local is None or local.library:
                continue
            target = peer.scopes[0].symbols.get(entry.original or entry.name)
            if target is not None:
                local.target = target
                if target.kind == "class" and target.class_scope is not None:
                    index.imported_classes[entry.name] = target.class_scope
            else:
                local.class_scope = peer.scopes[0]
                for name, scope in peer.classes.items():
                    index.imported_classes[f"{entry.name}.{name}"] = peer.scopes[scope]

    def _module(self, index: SemanticIndex, entry: ImportedName) -> SemanticIndex | None:
        target = index.syntax.import_target(entry, index.context)
        return self.modules.get((index.syntax.interop_group(), target))
