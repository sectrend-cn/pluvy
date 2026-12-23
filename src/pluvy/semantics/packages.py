"""Package-level peer declarations shared across snapshots of one package."""

import posixpath
from typing import TYPE_CHECKING

from pluvy.semantics.model import Scope, Symbol

if TYPE_CHECKING:
    from pluvy.semantics.index import SemanticIndex

type PackageKey = tuple[str, str, str]
type SymbolContribution = tuple["SemanticIndex", Symbol]
type ScopeContribution = tuple["SemanticIndex", Scope]


class PackageSymbols:
    """Aggregate package peers once per project instead of copying peer symbol maps.

    Snapshots group by ``(interop_group, directory, package)``. Each name keeps
    only its last two contributors in project index order; a lookup uses the
    last contributor unless it is the querying snapshot, then the previous one.
    This preserves self-exclusion and later-peer precedence. Package-level
    classes retain object identity and outrank explicit imports, while local
    classes outrank both. Snapshots with an empty package name, or with a
    per-file package path (Python, JavaScript, TypeScript, TSX and Rust), share
    no group and have no peer candidates.
    """

    def __init__(self, indexes: tuple["SemanticIndex", ...]) -> None:
        self._groups: dict[SemanticIndex, str] = {}
        self._keys: dict[SemanticIndex, PackageKey] = {}
        self._symbols: dict[PackageKey, dict[str, tuple[SymbolContribution, ...]]] = {}
        self._class_scopes: dict[PackageKey, dict[str, tuple[ScopeContribution, ...]]] = {}
        for index in indexes:
            group = index.syntax.interop_group()
            package = index.syntax.package(index.context)
            directory = posixpath.dirname(index.context.source.path)
            self._groups[index] = group
            if not package:
                continue
            key = group, directory, package
            self._keys[index] = key
            for name, symbol in index.scopes[0].symbols.items():
                self._add_symbol(key, name, index, symbol)
            for name, scope in index.classes.items():
                self._add_class(key, name, index, index.scopes[scope])

    def interop_group(self, index: "SemanticIndex") -> str:
        """Return the interop group captured for one selected snapshot."""
        return self._groups[index]

    def symbol(self, index: "SemanticIndex", name: str) -> Symbol | None:
        """Return the package peer symbol visible to a snapshot, excluding itself."""
        key = self._keys.get(index)
        if key is None:
            return None
        table = self._symbols.get(key)
        candidates = table.get(name) if table is not None else None
        if not candidates:
            return None
        contributor, value = candidates[-1]
        if contributor is not index:
            return value
        return candidates[0][1] if len(candidates) == 2 else None

    def class_scope(self, index: "SemanticIndex", name: str) -> Scope | None:
        """Return the package peer class scope visible to a snapshot, excluding itself."""
        key = self._keys.get(index)
        if key is None:
            return None
        table = self._class_scopes.get(key)
        candidates = table.get(name) if table is not None else None
        if not candidates:
            return None
        contributor, value = candidates[-1]
        if contributor is not index:
            return value
        return candidates[0][1] if len(candidates) == 2 else None

    def _add_symbol(
        self, key: PackageKey, name: str, index: "SemanticIndex", symbol: Symbol
    ) -> None:
        table = self._symbols.setdefault(key, {})
        previous = table.get(name)
        entry = (index, symbol)
        table[name] = (entry,) if previous is None else (previous[-1], entry)

    def _add_class(self, key: PackageKey, name: str, index: "SemanticIndex", scope: Scope) -> None:
        table = self._class_scopes.setdefault(key, {})
        previous = table.get(name)
        entry = (index, scope)
        table[name] = (entry,) if previous is None else (previous[-1], entry)
