"""Connect explicitly imported declarations across the selected immutable snapshots."""

import posixpath

from pluvy.diagnostics import AnalysisError
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ImportedName, UsageEvidence
from pluvy.semantics.overrides import OverrideUsage
from pluvy.semantics.parameter_properties import (
    ParameterPropertyIndex,
    ParameterPropertyUsage,
)


class ProjectUsage:
    """Resolve selected-file imports before evaluating unused declarations."""

    def __init__(self, indexes: tuple[SemanticIndex, ...]) -> None:
        self.indexes = indexes
        self.prepared = False
        self.modules: dict[tuple[str, str], SemanticIndex] = {}
        for index in indexes:
            group = index.syntax.interop_group()
            for name in index.syntax.module_names(index.context):
                self.modules[(group, name)] = index
        self.packages = self._package_groups()

    def prepare(self) -> None:
        """Own project linking and reference refresh before rule evaluation."""
        if self.prepared:
            return
        snapshots = {index.context.root.id: index for index in self.indexes}
        for index in self.indexes:
            index.snapshot_indexes = snapshots
            self._connect(index)
            self._package(index)
        for index in self.indexes:
            index.refresh()
        for index in self.indexes:
            index.refresh()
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
        return UsageEvidence(
            {group: frozenset(names) for group, names in unresolved.items()}, contract_reads
        )

    def _parameter_property_reads(self) -> frozenset[int]:
        groups = {index.syntax.interop_group() for index in self.indexes}
        used: set[int] = set()
        for group in sorted(groups):
            members = [
                (index, index.syntax.parameter_property_syntax())
                for index in self.indexes
                if index.syntax.interop_group() == group
            ]
            if not any(syntax is not None for _, syntax in members):
                continue
            indexes = tuple(
                ParameterPropertyIndex(index.context, syntax or index.syntax)
                for index, syntax in members
            )
            ProjectUsage(indexes).prepare()
            used.update(ParameterPropertyUsage(indexes).used_declarations())
        return frozenset(used)

    def _connect(self, index: SemanticIndex) -> None:
        for entry in index.syntax.imports(index.context):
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

    def _package(self, index: SemanticIndex) -> None:
        key = self._package_key(index)
        if key is None:
            return
        for peer in self.packages.get(key, ()):
            if peer is index:
                continue
            index.peer_symbols.update(peer.scopes[0].symbols)
            index.imported_classes.update(
                (name, peer.scopes[scope]) for name, scope in peer.classes.items()
            )

    def _package_groups(self) -> dict[tuple[str, str, str], tuple[SemanticIndex, ...]]:
        """Group snapshots by interop group, directory and package clause once."""
        grouped: dict[tuple[str, str, str], list[SemanticIndex]] = {}
        for index in self.indexes:
            key = self._package_key(index)
            if key is not None:
                grouped.setdefault(key, []).append(index)
        return {key: tuple(members) for key, members in grouped.items()}

    def _package_key(self, index: SemanticIndex) -> tuple[str, str, str] | None:
        """Name the declared package one snapshot belongs to, if it declares one."""
        package = index.syntax.package(index.context)
        if not package:
            return None
        directory = posixpath.dirname(index.context.source.path)
        return index.syntax.interop_group(), directory, package

    def _module(self, index: SemanticIndex, entry: ImportedName) -> SemanticIndex | None:
        target = index.syntax.import_target(entry, index.context)
        return self.modules.get((index.syntax.interop_group(), target))
