"""Resolve lexical reads and member ownership without widening syntax contracts."""

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.parsing.treesitter import spelling
from pluvy.semantics.declarations import ScopeDeclarations
from pluvy.semantics.model import ImportedName, Scope, SemanticSyntax, Symbol, SymbolKind
from pluvy.semantics.packages import PackageSymbols
from pluvy.semantics.resolution import ResolutionCache, SymbolResolution, ValueEvidence


class SemanticIndex:
    """Own one snapshot's scopes, declarations, resolved reads and external uses."""

    def __init__(self, context: TreeContext, syntax: SemanticSyntax) -> None:
        self.context = context
        self.syntax = syntax
        self.snapshot_indexes: dict[int, SemanticIndex] = {context.root.id: self}
        self.scopes = [Scope(context.root, None)]
        self.locations: dict[int, int] = {}
        self.declarations: set[int] = set()
        self.classes: dict[str, int] = {}
        self.functions: dict[int, Symbol] = {}
        self.imported_classes: dict[str, Scope] = {}
        self._packages: PackageSymbols | None = None
        self.unresolved_reads: set[str] = set()
        self.attached_members: dict[int, Symbol] = {}
        self._roots: dict[int, Node] = {}
        self._annotated: dict[int, bool] = {}
        self._import_entries: tuple[ImportedName, ...] = ()
        self._symbols_cache: tuple[Symbol, ...] | None = None
        self._cache = ResolutionCache()
        self._resolver = SymbolResolution(self, self._cache)
        self._evidence = ValueEvidence(self, self._resolver)
        self._resolver.attach(self._evidence)
        ScopeDeclarations(self).declare(context.root, 0)
        self._import_entries = syntax.imports(context)
        self._imports()
        self._receivers()
        self._inheritance()
        self._assignments()
        self._iterations()
        self._reads()

    def text(self, node: Node) -> str:
        """Read a node's spelling from the snapshot that owns its syntax tree."""
        return spelling(node, self.owner_index(node).context.source)

    def import_entries(self) -> tuple[ImportedName, ...]:
        """Return the import entries cached once for this snapshot."""
        return self._import_entries

    def attach_packages(self, packages: PackageSymbols) -> None:
        """Attach the project package-peer table shared by selected snapshots."""
        self._packages = packages

    def package_symbol(self, name: str) -> Symbol | None:
        """Return the package peer symbol visible from this snapshot."""
        packages = self._packages
        return packages.symbol(self, name) if packages is not None else None

    def package_class_scope(self, name: str) -> Scope | None:
        """Return the package peer class scope visible from this snapshot."""
        packages = self._packages
        return packages.class_scope(self, name) if packages is not None else None

    def owner_index(self, node: Node) -> "SemanticIndex":
        """Locate the snapshot index that owns the node's syntax tree."""
        return self.snapshot_indexes.get(self._root(node).id, self)

    def symbols(self) -> tuple[Symbol, ...]:
        """Collect each declaration and attached method this snapshot owns once."""
        cached = self._symbols_cache
        if cached is not None:
            return cached
        declarations: dict[int, Symbol] = {}
        for scope in self.scopes:
            for symbol in (*scope.symbols.values(), *scope.static_symbols.values()):
                if self.owns(symbol):
                    declarations[symbol.node.id] = symbol
        for method in self.attached_members.values():
            if self.owns(method):
                declarations[method.node.id] = method
        result = tuple(declarations.values())
        self._symbols_cache = result
        return result

    def owns(self, symbol: Symbol) -> bool:
        """Report whether this index's snapshot owns the symbol's declaration."""
        return self._same_tree(symbol.node)

    def lookup(self, name: str, scope: int, value: bool = False) -> Symbol | None:
        """Locate a name from a scope, skipping names that bind no value when asked."""
        current: int | None = scope
        while current is not None:
            frame = self.scopes[current]
            symbol = frame.symbols.get(name) or frame.static_symbols.get(name)
            if symbol is not None and not (value and not symbol.binds_value):
                return symbol
            current = frame.parent
        return self.package_symbol(name)

    def resolve(self, node: Node) -> Symbol | None:
        """Resolve a node in its owning index, reusing results within one top-level query."""
        return self._resolver.resolve(node)

    def bind(self, name: Node, kind: SymbolKind, scope: int, static: bool = False) -> Symbol:
        """Declare a name in a scope, keeping static members apart where the language does."""
        symbol = Symbol(self.text(name), name, kind, scope)
        frame = self.scopes[scope]
        separate = static and bool(frame.owner) and not self.syntax.shared_member_namespace()
        declarations = frame.static_symbols if separate else frame.symbols
        declarations[symbol.name] = symbol
        self.declarations.add(name.id)
        self._symbols_cache = None
        return symbol

    def _imports(self) -> None:
        for entry in self.import_entries():
            scope = self.locations.get(entry.node.id, 0)
            existing = self.scopes[scope].symbols.get(entry.name)
            if existing is not None and existing.node.start_byte > entry.node.start_byte:
                continue
            symbol = self.bind(entry.node, "variable", scope)
            self.scopes[scope].symbols.pop(symbol.name)
            symbol.name = entry.name
            symbol.kind = "import"
            symbol.binds_value = self.syntax.binds_value(entry.node)
            symbol.library = self.syntax.configured_import(entry, self.context)
            self.scopes[scope].symbols[symbol.name] = symbol

    def _receivers(self) -> None:
        self._symbols_cache = None
        self.attached_members.clear()
        for scope_id, scope in enumerate(self.scopes):
            self._implicit_receiver(scope_id, scope)
            self._explicit_receivers(scope_id, scope)
            self._refresh_scope(scope)
        for function in self.functions.values():
            self._refresh_symbol_type(function)

    def _refresh_scope(self, scope: Scope) -> None:
        """Refresh declared type evidence for every binding one scope owns."""
        for symbol in (*scope.symbols.values(), *scope.static_symbols.values()):
            self._refresh_symbol_type(symbol)

    def _refresh_symbol_type(self, symbol: Symbol) -> None:
        """Evaluate a symbol's annotation in the snapshot that declares it."""
        owner = self.owner_index(symbol.node)
        evidence = symbol.type_evidence()
        symbol.type_name = symbol.type_name or owner._evidence.declared_type(evidence)
        symbol.class_scope = symbol.class_scope or owner._evidence.annotation_scope(evidence)

    def _implicit_receiver(self, scope_id: int, scope: Scope) -> None:
        parent = self.scopes[scope.parent] if scope.parent is not None else None
        if parent is None or not parent.owner:
            return
        for name in self.syntax.implicit_receivers():
            symbol = scope.symbols.get(name)
            if symbol is None:
                symbol = Symbol(name, scope.node, "variable", scope_id)
                scope.symbols[name] = symbol
            symbol.type_name = parent.owner
            symbol.class_scope = parent

    def _explicit_receivers(self, scope_id: int, scope: Scope) -> None:
        for name, annotation in self.syntax.receivers(scope.node):
            if name is not None:
                symbol = scope.symbols.get(self.text(name)) or self.bind(name, "variable", scope_id)
                symbol.annotation = annotation
            self._attached_method(scope, annotation)

    def _attached_method(self, scope: Scope, annotation: Node | None) -> None:
        """Attach the declared method to the type its receiver names."""
        owner = self.class_scope(self._evidence.declared_type(annotation))
        method = self.functions.get(scope.node.id)
        if owner is not None and method is not None:
            owner.symbols[method.name] = method
            self.attached_members[method.node.id] = method

    def _assignments(self) -> None:
        for node in self.context.nodes:
            left, right = self.syntax.assignment(node)
            if left is not None:
                self._assign(left, right, self.syntax.annotation(node))

    def _assign(self, target: Node, value: Node | None, annotation: Node | None) -> None:
        targets = self.syntax.assignment_targets(target)
        if targets != (target,):
            for child in targets:
                self._assign(child, value, annotation)
            return
        symbol = self._assignment_symbol(target)
        if symbol is not None:
            if target not in symbol.writes:
                symbol.writes.append(target)
            if self.syntax.element_target(target):
                self._element_write(symbol, value)
                return
            keep = (
                value is None and annotation is None and not self.syntax.declares_unresolved(target)
            )
            if symbol.kind != "function":
                self._write_value(symbol, value, annotation, keep)
            self._refresh_assignment_type(symbol, value, keep)
            self._kept_element_conflict(symbol, value)

    def _write_value(
        self, symbol: Symbol, value: Node | None, annotation: Node | None, keep: bool
    ) -> None:
        """Record a variable write; a non-declaring write without value or annotation keeps the
        proven evidence."""
        if not keep:
            symbol.value = value
        symbol.annotation = annotation or symbol.annotation

    def _refresh_assignment_type(self, symbol: Symbol, value: Node | None, keep: bool) -> None:
        """Recompute type evidence from the annotation and the written value."""
        if keep and symbol.annotation is None:
            return
        evidence = symbol.type_evidence()
        symbol.type_name = self._evidence.declared_type(evidence) or self._evidence.value_type(
            value
        )
        symbol.class_scope = self._evidence.annotation_scope(evidence) or self.value_scope(value)

    def _element_write(self, symbol: Symbol, value: Node | None) -> None:
        """Withdraw container evidence a conflicting element write can no longer support."""
        record = symbol.value
        if record is None or symbol.annotation is not None:
            return
        if not self.syntax.element_inferred(self.syntax.single_value(record)):
            return
        written = self._evidence.value_type(value)
        if written and written == symbol.type_name:
            return
        symbol.type_name = ""
        symbol.class_scope = None
        symbol.element_conflict = self._element_record(symbol, record)

    def _element_record(self, symbol: Symbol, record: Node) -> Node:
        """Choose the withdrawn record an element write leaves behind.

        Element writes replay in document order, so a record naming a later container of the
        same tree already outlives this write and stays. Records from another tree stay
        withdrawn as well, matching the conservative reading of an unprovable order.
        """
        conflict = symbol.element_conflict
        if conflict is None or conflict.id == record.id:
            return record
        if not self._same_tree(conflict) or not self._same_tree(record):
            return conflict
        return conflict if conflict.start_byte > record.start_byte else record

    def _kept_element_conflict(self, symbol: Symbol, value: Node | None) -> None:
        """Keep withdrawn container evidence withdrawn until a later assignment replaces it.

        A later assignment in the same tree provably replaces the container and may clear the
        record. Unprovable order stays withdrawn.
        """
        conflict = symbol.element_conflict
        if conflict is None:
            return
        if symbol.annotation is not None:
            symbol.element_conflict = None
            return
        if value is None:
            return
        if value.id == conflict.id:
            symbol.type_name = ""
            symbol.class_scope = None
            return
        if not self._same_tree(conflict):
            symbol.type_name = ""
            symbol.class_scope = None
            return
        if value.start_byte <= conflict.start_byte:
            return
        symbol.element_conflict = None

    def _same_tree(self, node: Node) -> bool:
        """Report whether the node belongs to this snapshot's syntax tree."""
        return self._root(node) == self.context.root

    def _root(self, node: Node) -> Node:
        """Walk to the root of the syntax tree that owns a node.

        Tree-sitter exposes no tree handle on a node and computes each parent from the
        root, so every visited ancestor records its root. Later walks stop at the first
        recorded ancestor. Node identities stay valid because the analysis session keeps
        every snapshot tree alive for this index's lifetime.
        """
        visited: list[int] = []
        current = node
        while (root := self._roots.get(current.id)) is None:
            visited.append(current.id)
            parent = current.parent
            if parent is None:
                root = current
                break
            current = parent
        for identity in visited:
            self._roots[identity] = root
        return root

    def _assignment_symbol(self, target: Node) -> Symbol | None:
        scope = self.locations.get(target.id, 0)
        symbol = self.resolve(target)
        if self.syntax.identifier(target) and self._declares(target, symbol, scope):
            kind: SymbolKind = "field" if self.scopes[scope].owner else "variable"
            return self.bind(target, kind, scope)
        if self.syntax.member_expression(target) and symbol is None:
            return self._new_member(target)
        return symbol

    def _declares(self, target: Node, symbol: Symbol | None, scope: int) -> bool:
        if symbol is None:
            return self.syntax.declares_unresolved(target)
        local = self.scopes[scope].symbols.get(self.text(target))
        if local is not None:
            return local.kind == "import" and local.node != target
        return self.syntax.declares_local(target)

    def member(self, scope: Scope, name: str, static: bool = False) -> Symbol | None:
        """Find a member through one scope and its resolved bases."""
        return self._resolver.member(scope, name, static)

    def class_scope(self, name: str) -> Scope | None:
        """Resolve a class name by local, package peer, then explicit import precedence."""
        return self._resolver.class_scope(name)

    def value_scope(self, value: Node | None) -> Scope | None:
        """Resolve the class scope carried by a value or its declared type."""
        return self._evidence.value_scope(value)

    def freeze_resolution(self) -> None:
        """Reuse memoized resolutions across rule-stage reads until a refresh resets them."""
        self._cache.freeze()

    def clear_resolution(self) -> None:
        """Discard preparation-probe resolutions while preserving frozen rule-stage resolution."""
        self._cache.clear()

    def refresh(self) -> None:
        """Resolve references after peer declarations and imported types are connected."""
        self._cache.reset()
        self._symbols_cache = None
        self._receivers()
        self._inheritance()
        self._assignments()
        self._iterations()
        self._reads()

    def _inheritance(self) -> None:
        for scope in self.scopes:
            if not scope.owner:
                continue
            scope.bases.clear()
            for bases in self.syntax.inherited_types(scope.node):
                self._bases(scope, bases)

    def _bases(self, scope: Scope, node: Node) -> None:
        scope.abstract = scope.abstract or self.syntax.abstract_base(self.text(node))
        symbol = self.resolve(node)
        if symbol is not None and symbol.library:
            scope.externally_used = True
        parent = self._base_scope(node)
        if parent is None or parent.node.id == scope.node.id:
            return
        if all(base.node.id != parent.node.id for base in scope.bases):
            scope.bases.append(parent)
        scope.externally_used = scope.externally_used or parent.externally_used

    def _base_scope(self, node: Node) -> Scope | None:
        symbol = self.resolve(node)
        return symbol.class_scope if symbol is not None and symbol.kind == "class" else None

    def _new_member(self, node: Node) -> Symbol | None:
        receiver, name = self.syntax.member_parts(node)
        owner = self.resolve(receiver) if receiver is not None else None
        if owner is None or name is None:
            return None
        for scope_id, scope in enumerate(self.scopes):
            if scope is owner.class_scope:
                parameter = scope.parameter_properties.get(self.text(name))
                return parameter or self.bind(name, "field", scope_id)
        return None

    def _iterations(self) -> None:
        for node in self.context.nodes:
            targets, iterable = self.syntax.iteration(node)
            if iterable is None:
                continue
            owner = self.value_scope(iterable)
            for name in targets:
                symbol = self._assignment_symbol(name)
                if symbol is not None:
                    symbol.class_scope = owner
                    self.declarations.add(name.id)

    def _reads(self) -> None:
        self.unresolved_reads.clear()
        for node in self.context.nodes:
            if not self.syntax.identifier(node) and not self.syntax.member_expression(node):
                continue
            if node.id in self.declarations or self.in_annotation(node):
                continue
            symbol = self.resolve(node)
            if not self.syntax.read(node):
                continue
            if symbol is not None:
                symbol.record_read(node)
            if self.syntax.member_expression(node):
                self._unresolved_member(node, symbol)

    def _unresolved_member(self, node: Node, symbol: Symbol | None) -> None:
        receiver, name = self.syntax.member_parts(node)
        owner = self.resolve(receiver) if receiver is not None else None
        abstract = (
            owner is not None and owner.class_scope is not None and owner.class_scope.abstract
        )
        if name is not None and (symbol is None or abstract):
            self.unresolved_reads.add(self.text(name))

    def in_annotation(self, node: Node) -> bool:
        """Report whether a node sits in a type annotation, answering each node once."""
        known = self._annotated.get(node.id)
        if known is None:
            known = self._annotated[node.id] = self.syntax.in_annotation(node)
        return known
