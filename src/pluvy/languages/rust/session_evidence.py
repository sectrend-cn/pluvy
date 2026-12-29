"""Per-session Rust snapshot evidence caches and their lifecycle."""

import copy
from typing import Self

from tree_sitter import Node

from pluvy.languages.rust.bindings import RustScopeNames
from pluvy.languages.rust.captures import RustCaptureEvidence
from pluvy.languages.rust.imports import ImportEvidence, UseEntry
from pluvy.languages.rust.modules import ModuleUses, RustModuleItems, _module_uses_for
from pluvy.languages.semantic_nodes import SemanticNodes


class RustSessionEvidence(SemanticNodes):
    """Own per-snapshot evidence caches and derive isolated session copies."""

    def __init__(self) -> None:
        self._module_evidence: dict[int, ModuleUses] = {}
        self._imports: dict[int, ImportEvidence] = {}
        self._renamed: dict[int, frozenset[str]] = {}
        self._expanded: dict[int, tuple[tuple[Node, tuple[UseEntry, ...]], ...]] = {}
        self._captures: dict[int, RustCaptureEvidence] = {}
        self._names: dict[int, RustScopeNames] = {}

    def for_session(self) -> Self:
        """Give each analysis session its own copy that owns its per-snapshot evidence."""
        session = copy.copy(self)
        caches = ("_module_evidence", "_imports", "_renamed", "_expanded", "_captures", "_names")
        for name in caches:
            object.__setattr__(session, name, {})
        return session

    def module_items(self, root: Node) -> RustModuleItems:
        """Reuse one snapshot's module item index for every reader."""
        return _module_uses_for(self._module_evidence, root).items

    def capture_evidence(self, root: Node) -> RustCaptureEvidence:
        """Reuse one snapshot's macro capture evidence for every reader."""
        return RustCaptureEvidence.for_root(self._captures, root)

    def scope_names(self, root: Node) -> RustScopeNames:
        """Reuse one snapshot's scope candidate index for every reader."""
        return RustScopeNames.for_root(self._names, root)


def _tree_root(node: Node) -> Node:
    root = node
    while root.parent is not None:
        root = root.parent
    return root
