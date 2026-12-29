"""Rust import targets, exports, package identity and interop groups."""

import posixpath
from typing import TYPE_CHECKING

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.languages.rust.attributes import _attribute_paths
from pluvy.languages.rust.bindings import _value_entry
from pluvy.languages.rust.imports import (
    MODULES as _MODULES,
)
from pluvy.languages.rust.imports import (
    ImportEvidence,
    UseEntry,
    _declaration_entries,
    _import_evidence,
    _module_root,
)
from pluvy.languages.rust.modules import (
    ModuleUses,
    RustModuleItems,
    _module_reachable,
    _module_uses_for,
    _target,
)
from pluvy.languages.semantic_nodes import SemanticNodes
from pluvy.parsing.treesitter import field
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ImportedName

if TYPE_CHECKING:
    from collections.abc import Callable


class RustProjectEvidence(SemanticNodes):
    """Resolve Rust import evidence, exports, package identity and interop groups."""

    if TYPE_CHECKING:
        _expanded: dict[int, tuple[tuple[Node, tuple[UseEntry, ...]], ...]]
        _imports: dict[int, ImportEvidence]
        _module_evidence: dict[int, ModuleUses]
        module_items: Callable[[Node], RustModuleItems]

    def module_uses(self, context: TreeContext) -> ModuleUses:
        """Reuse each snapshot's resolved module paths instead of rescanning per declaration."""
        return _module_uses_for(self._module_evidence, context.root)

    def import_evidence(self, context: TreeContext) -> ImportEvidence:
        """Expand each snapshot's use tree once and reuse it for bindings and identities."""
        key = context.root.id
        evidence = self._imports.get(key)
        if evidence is None:
            declarations = self._expanded_entries(context)
            items = self.module_items(context.root)
            namespaces = {d.id: _import_namespaces(d, e, items) for d, e in declarations}
            evidence = self._imports[key] = _import_evidence(context, declarations, namespaces)
        return evidence

    def _expanded_entries(
        self, context: TreeContext
    ) -> tuple[tuple[Node, tuple[UseEntry, ...]], ...]:
        """Expand one snapshot's binding declarations once for every reader of them."""
        key = context.root.id
        if (expanded := self._expanded.get(key)) is None:
            expanded = self._expanded[key] = _declaration_entries(context.nodes)
        return expanded

    def imported_entry(self, index: SemanticIndex, node_id: int, name: str) -> ImportedName | None:
        """Select the first import binding one node declares under a name."""
        entry = self.import_evidence(index.context).primary.get(node_id)
        return entry if entry is not None and entry.name == name else None

    def interop_group(self) -> str:
        """Rust snapshots never import or read another language's declarations."""
        return "rust"

    def package(self, context: TreeContext) -> str:
        """Rust modules never share lexical scope by directory; keep each file its own package."""
        return context.source.path

    def exported(self, node: Node, name: str, context: TreeContext) -> bool:
        if node.type == "closure_expression":
            return False
        if name == "main" and _crate_root(node, context):
            return True
        if _attribute_paths(node) or any(c.type == "visibility_modifier" for c in node.children):
            return True
        if _contract_member(node):
            return True
        return _module_reachable(node, self.module_uses(context))

    def imports(self, context: TreeContext) -> tuple[ImportedName, ...]:
        return self.import_evidence(context).entries

    def configured_import(self, entry: ImportedName, context: TreeContext) -> bool:
        """A configured crate root also covers items imported from that external crate."""
        configured = context.policy.third_party_modules
        root = _module_root(entry.module)
        if root in _MODULES:
            return False
        if entry.module in configured:
            return True
        if root not in configured:
            return False
        return entry.node.id in self.import_evidence(context).external

    def import_target(self, entry: ImportedName, context: TreeContext) -> str:
        """Link only a keyword-rooted import to the file-level declaration it names."""
        if _module_root(entry.module) not in _MODULES:
            return ""
        items = self.module_items(context.root)
        target = _target(entry.node, tuple(entry.module.split("::")), items)
        if target is None or target.parent is None or target.parent.type != "source_file":
            return ""
        return posixpath.splitext(context.source.path)[0]


def _import_namespaces(
    owner: Node, expanded: tuple[UseEntry, ...], items: RustModuleItems
) -> tuple[frozenset[str], frozenset[int]]:
    """Split one declaration's imported names into value names and type-only nodes."""
    values = {
        entry.name for entry in expanded if not entry.wildcard and _value_entry(owner, entry, items)
    }
    types = {entry.node.id for entry in expanded if not _value_entry(owner, entry, items)}
    return frozenset(values), frozenset(types)


def _crate_root(node: Node, context: TreeContext) -> bool:
    """Report whether a root function may be a binary entry point; lib.rs has none."""
    return (
        node.parent is not None
        and node.parent.type == "source_file"
        and posixpath.basename(context.source.path) != "lib.rs"
    )


def _contract_member(node: Node) -> bool:
    parent = node.parent
    if parent is None or parent.type != "declaration_list":
        return False
    owner = parent.parent
    return (
        owner is None
        or owner.type == "trait_item"
        or (owner.type == "impl_item" and field(owner, "trait") is not None)
    )
