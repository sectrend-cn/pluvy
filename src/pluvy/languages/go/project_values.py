"""Project-level Go index facts shared by every value-origin query."""

import posixpath

from tree_sitter import Node

from pluvy.parsing.treesitter import field
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ImportedName, Symbol

type _CallSite = tuple[SemanticIndex, Node, Symbol]


class GoProjectValues:
    """Own full-project node ownership, Go imports, package members and ordered call sites."""

    def __init__(self, index: SemanticIndex) -> None:
        peers = self._peers(index)
        self._indexes = peers
        self._owners = index.snapshot_indexes
        self.roots = self.root_identity(index)
        self._imports: dict[tuple[int, int], ImportedName] = {}
        for peer in peers:
            root_id = peer.context.root.id
            for entry in peer.import_entries():
                self._imports[(root_id, entry.node.id)] = entry
        self._packages = self._package_tables(peers)
        self._sites: dict[int, tuple[_CallSite, ...]] | None = None

    @classmethod
    def root_identity(cls, index: SemanticIndex) -> tuple[int, ...]:
        """Return the ordered full-project root ids identifying the index's current project."""
        return tuple(peer.context.root.id for peer in index.snapshot_indexes.values())

    @classmethod
    def _peers(cls, index: SemanticIndex) -> tuple[SemanticIndex, ...]:
        return tuple(
            peer
            for peer in index.snapshot_indexes.values()
            if peer.context.source.language == index.context.source.language
        )

    @staticmethod
    def _package_tables(
        peers: tuple[SemanticIndex, ...],
    ) -> dict[str, tuple[dict[str, Symbol], ...]]:
        tables: dict[str, list[dict[str, Symbol]]] = {}
        for peer in peers:
            directory = posixpath.dirname(peer.context.source.path)
            if directory:
                tables.setdefault(directory, []).append(peer.scopes[0].symbols)
        return {directory: tuple(entries) for directory, entries in tables.items()}

    def owner(self, node: Node) -> SemanticIndex:
        root = node
        while root.parent is not None:
            root = root.parent
        return self._owners[root.id]

    def resolve(self, node: Node) -> Symbol | None:
        index = self.owner(node)
        if node.type == "generic_type":
            name = field(node, "type")
            return self.resolve(name) if name is not None else None
        symbol = index.resolve(node)
        if symbol is not None:
            return symbol
        return self.imported(node)

    def imported(self, node: Node) -> Symbol | None:
        index = self.owner(node)
        receiver, member = index.syntax.member_parts(node)
        if node.type == "qualified_type":
            receiver, member = field(node, "package"), field(node, "name")
        if receiver is None or member is None:
            return None
        entry = self.import_entry(receiver)
        if entry is None:
            return None
        return self.package_member(entry.module, index.text(member))

    def import_entry(self, package_name: Node) -> ImportedName | None:
        """Return the import entry bound to a package name at its lexical position."""
        index = self.owner(package_name)
        binding = index.lookup(index.text(package_name), index.locations.get(package_name.id, 0))
        if binding is None:
            return None
        return self._imports.get((index.context.root.id, binding.node.id))

    def package_member(self, module: str, name: str) -> Symbol | None:
        candidate: Symbol | None = None
        for directory in self._matching_directories(module):
            for symbols in self._packages.get(directory, ()):
                symbol = symbols.get(name)
                if symbol is None:
                    continue
                if candidate is not None:
                    return None
                candidate = symbol
        return candidate

    @staticmethod
    def _matching_directories(module: str) -> tuple[str, ...]:
        directories: list[str] = []
        start = 0
        while True:
            directory = module[start:]
            if directory:
                directories.append(directory)
            slash = module.find("/", start)
            if slash < 0:
                break
            start = slash + 1
        return tuple(directories)

    def call_sites(self, function: Node) -> tuple[_CallSite, ...]:
        return self._call_site_table().get(function.id, ())

    def _call_site_table(self) -> dict[int, tuple[_CallSite, ...]]:
        cached = self._sites
        if cached is not None:
            return cached
        buckets: dict[int, list[_CallSite]] = {}
        for peer in self._indexes:
            self._collect_sites(peer, buckets)
        table = {key: tuple(items) for key, items in buckets.items()}
        self._sites = table
        return table

    def _collect_sites(self, peer: SemanticIndex, buckets: dict[int, list[_CallSite]]) -> None:
        for call in peer.context.nodes:
            located = self._call_site(peer, call)
            if located is None:
                continue
            key, site = located
            buckets.setdefault(key, []).append(site)

    def _call_site(self, peer: SemanticIndex, call: Node) -> tuple[int, _CallSite] | None:
        callee = peer.syntax.call(call)
        if call.type == "type_conversion_expression":
            callee = field(call, "type")
        if callee is None:
            return None
        target = self.resolve(callee)
        if target is None:
            return None
        value = target.value
        if value is None:
            return None
        return value.id, (peer, call, target)
