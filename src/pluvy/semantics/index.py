"""Resolve lexical reads and member ownership without widening syntax contracts."""

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.parsing.treesitter import spelling, walk
from pluvy.semantics.model import Scope, SemanticSyntax, Symbol, SymbolKind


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
        self.peer_symbols: dict[str, Symbol] = {}
        self.unresolved_reads: set[str] = set()
        self.attached_members: dict[int, Symbol] = {}
        self._binding_scopes: dict[int, int] = {}
        self._regions: dict[int, int] = {}
        self._declare(context.root, 0)
        self._imports()
        self._receivers()
        self._inheritance()
        self._assignments()
        self._iterations()
        self._reads()

    def text(self, node: Node) -> str:
        """Read a node's spelling from the snapshot that owns its syntax tree."""
        return spelling(node, self.owner_index(node).context.source)

    def owner_index(self, node: Node) -> "SemanticIndex":
        """Locate the snapshot index that owns the node's syntax tree."""
        return self.snapshot_indexes.get(self._root(node).id, self)

    def symbols(self) -> tuple[Symbol, ...]:
        """Collect each declaration and attached method this snapshot owns once."""
        declarations: dict[int, Symbol] = {}
        for scope in self.scopes:
            for symbol in (*scope.symbols.values(), *scope.static_symbols.values()):
                if self.owns(symbol):
                    declarations[symbol.node.id] = symbol
        for method in self.attached_members.values():
            if self.owns(method):
                declarations[method.node.id] = method
        return tuple(declarations.values())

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
        return self.peer_symbols.get(name)

    def resolve(self, node: Node) -> Symbol | None:
        """Resolve a node in the index that owns its syntax tree."""
        owner = self.owner_index(node)
        if owner is not self:
            return owner.resolve(node)
        if self.syntax.reference(node):
            return self._resolved_reference(node)
        if self.syntax.member_expression(node):
            return self._member(node)
        child = self.syntax.wrapped_value(node)
        return self.resolve(child) if child is not None else None

    def _resolved_reference(self, node: Node) -> Symbol | None:
        """Follow local declarations and import aliases inside one snapshot."""
        symbol = self.lookup(
            self.text(node), self.locations.get(node.id, 0), not self.in_annotation(node)
        )
        seen: set[int] = set()
        while symbol is not None and symbol.target is not None and symbol.node.id not in seen:
            seen.add(symbol.node.id)
            symbol = symbol.target
        return symbol

    def _bind(self, name: Node, kind: SymbolKind, scope: int, static: bool = False) -> Symbol:
        symbol = Symbol(self.text(name), name, kind, scope)
        frame = self.scopes[scope]
        separate = static and bool(frame.owner) and not self.syntax.shared_member_namespace()
        declarations = frame.static_symbols if separate else frame.symbols
        declarations[symbol.name] = symbol
        self.declarations.add(name.id)
        return symbol

    def _declare(self, node: Node, scope: int) -> None:
        """Declare one node's subtree and record the region its later siblings inherit."""
        scope = self._binding_scopes.get(node.id, scope)
        self.locations[node.id] = scope
        own = self._owned_scope(node, scope)
        if own != scope:
            self._link_exterior(node, scope)
        region = self._binding_region(node, own)
        current = own
        for child in node.named_children:
            self._declare(child, own if self.syntax.hoisted(child) else current)
            if self.syntax.sequential_scope(child):
                current = self._regions[child.id]
        self._fields(node, own)
        self._regions[node.id] = self._following_region(own, scope, region, current)

    def _following_region(self, own: int, scope: int, region: int, current: int) -> int:
        """Choose the region a declared node hands to its later siblings."""
        if own != scope:
            return scope
        return region if region != own else current

    def _owned_scope(self, node: Node, scope: int) -> int:
        """Open the class, function or block scope a node owns, if it owns one."""
        if self.syntax.class_name(node) is not None:
            return self._class(node, scope)
        if self.syntax.function(node):
            return self._function(node, scope)
        if not self.syntax.block_scope(node):
            return scope
        self.scopes.append(Scope(node, scope))
        return len(self.scopes) - 1

    def _link_exterior(self, node: Node, scope: int) -> None:
        """Evaluate the values a scope owns before its own bindings exist."""
        for exterior in self.syntax.scope_exterior(node):
            self._binding_scopes[exterior.id] = scope

    def _binding_region(self, node: Node, scope: int) -> int:
        """Open the region a sequential node's own bindings govern."""
        if not self.syntax.sequential_scope(node):
            return scope
        return self._following(node, scope)

    def _following(self, statement: Node, scope: int) -> int:
        """Open the region a sequential binding statement's own names govern."""
        target, _ = self.syntax.assignment(statement)
        names = self._leaves(target) if target is not None else ()
        if not names:
            return scope
        self.scopes.append(Scope(statement, scope))
        region = len(self.scopes) - 1
        for name in names:
            self._binding_scopes[name.id] = region
        return region

    def _leaves(self, target: Node) -> tuple[Node, ...]:
        targets = self.syntax.assignment_targets(target)
        if targets == (target,):
            return targets
        return tuple(leaf for child in targets for leaf in self._leaves(child))

    def _fields(self, node: Node, scope: int) -> None:
        for name in self.syntax.field_names(node):
            symbol = self._bind(name, "field", scope)
            symbol.annotation = self.syntax.annotation(node)
            symbol.value = self.syntax.value(node)

    def _class(self, node: Node, scope: int) -> int:
        name = self.syntax.class_name(node)
        if name is None:
            return scope
        symbol = self._bind(name, "class", scope)
        symbol.type_name = symbol.name
        self.classes[symbol.name] = len(self.scopes)
        self.scopes.append(Scope(node, scope, owner=symbol.name))
        symbol.class_scope = self.scopes[-1]
        return len(self.scopes) - 1

    def _function(self, node: Node, scope: int) -> int:
        name = self.syntax.function_name(node)
        if name is not None:
            named = self._binding_scopes.get(name.id, scope)
            symbol = self._bind(name, "function", named, self.syntax.static_member(node))
            symbol.binds_value = self.syntax.binds_value(node)
            symbol.value = node
            declared = self.syntax.result_annotation(node)
            symbol.annotation = declared
            symbol.annotation_text = self.text(declared) if declared is not None else ""
            symbol.result_type = (
                self.syntax.result_type(node, declared) if declared is not None else None
            )
            symbol.exported = self.syntax.exported(node, symbol.name, self.context)
            self.functions[node.id] = symbol
        self.scopes.append(Scope(node, scope))
        own = len(self.scopes) - 1
        for parameter in self.syntax.parameters(node):
            symbol = self._bind(parameter, "parameter", own)
            symbol.annotation = self.syntax.parameter_annotation(parameter, node)
            if self.scopes[scope].owner and self.syntax.parameter_property(
                parameter, node, self.context
            ):
                self.scopes[scope].parameter_properties[symbol.name] = symbol
        return own

    def _imports(self) -> None:
        for entry in self.syntax.imports(self.context):
            scope = self.locations.get(entry.node.id, 0)
            existing = self.scopes[scope].symbols.get(entry.name)
            if existing is not None and existing.node.start_byte > entry.node.start_byte:
                continue
            symbol = self._bind(entry.node, "variable", scope)
            self.scopes[scope].symbols.pop(symbol.name)
            symbol.name = entry.name
            symbol.kind = "import"
            symbol.binds_value = self.syntax.binds_value(entry.node)
            symbol.library = self.syntax.configured_import(entry, self.context)
            self.scopes[scope].symbols[symbol.name] = symbol

    def _receivers(self) -> None:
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
        symbol.type_name = symbol.type_name or owner._declared_type(evidence)
        symbol.class_scope = symbol.class_scope or owner._annotation_scope(evidence)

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
                symbol = scope.symbols.get(self.text(name)) or self._bind(
                    name, "variable", scope_id
                )
                symbol.annotation = annotation
            self._attached_method(scope, annotation)

    def _attached_method(self, scope: Scope, annotation: Node | None) -> None:
        """Attach the declared method to the type its receiver names."""
        owner = self.class_scope(self._declared_type(annotation))
        method = self.functions.get(scope.node.id)
        if owner is not None and method is not None:
            owner.symbols[method.name] = method
            self.attached_members[method.node.id] = method

    def _annotation_scope(self, node: Node | None) -> Scope | None:
        if node is not None and (owner := self.owner_index(node)) is not self:
            return owner._annotation_scope(node)
        if node is None:
            return None
        node = self.syntax.element_type(node) or node
        for child in walk(node):
            symbol = self.resolve(child)
            if symbol is not None and symbol.kind == "class":
                return symbol.class_scope
        return self.class_scope(self._declared_type(node))

    def _declared_type(self, node: Node | None) -> str:
        if node is not None and (owner := self.owner_index(node)) is not self:
            return owner._declared_type(node)
        if node is None:
            return ""
        return next(
            (self.text(n) for n in walk(node) if self.class_scope(self.text(n)) is not None), ""
        )

    def _assignments(self) -> None:
        for node in walk(self.context.root):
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
            if symbol.kind != "function":
                symbol.value = value
                symbol.annotation = annotation or symbol.annotation
            evidence = symbol.type_evidence()
            symbol.type_name = self._declared_type(evidence) or self._value_type(value)
            symbol.class_scope = self._annotation_scope(evidence) or self.value_scope(value)
            self._kept_element_conflict(symbol, value)

    def _element_write(self, symbol: Symbol, value: Node | None) -> None:
        """Withdraw container evidence a conflicting element write can no longer support."""
        record = symbol.value
        if record is None or symbol.annotation is not None:
            return
        if not self.syntax.element_inferred(self.syntax.single_value(record)):
            return
        written = self._value_type(value)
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
        """Walk to the root of the syntax tree that owns a node."""
        root = node
        while root.parent is not None:
            root = root.parent
        return root

    def _assignment_symbol(self, target: Node) -> Symbol | None:
        scope = self.locations.get(target.id, 0)
        symbol = self.resolve(target)
        if self.syntax.identifier(target) and self._declares(target, symbol, scope):
            kind: SymbolKind = "field" if self.scopes[scope].owner else "variable"
            return self._bind(target, kind, scope)
        if self.syntax.member_expression(target) and symbol is None:
            return self._new_member(target)
        return symbol

    def _declares(self, target: Node, symbol: Symbol | None, scope: int) -> bool:
        if symbol is None:
            return True
        local = self.scopes[scope].symbols.get(self.text(target))
        if local is not None:
            return local.kind == "import" and local.node != target
        return self.syntax.declares_local(target)

    def _value_type(self, value: Node | None) -> str:
        if value is not None and (owner := self.owner_index(value)) is not self:
            return owner._value_type(value)
        if value is None:
            return ""
        value = self.syntax.single_value(value)
        node = self._spelled_value_type(value)
        if node is not None:
            return self._declared_type(self.syntax.element_type(node) or node)
        callee = self.syntax.constructor(value)
        if callee is not None:
            return self._declared_type(callee)
        symbol = self.resolve(value)
        return symbol.type_name if symbol is not None else ""

    def _spelled_value_type(self, value: Node) -> Node | None:
        """Accept a spelled value type only where no declared binding stands behind it."""
        node = self.syntax.value_type_node(value)
        if node is None or self._shadowed_call(value) or self._shadowed_name(node):
            return None
        return node

    def _shadowed_name(self, node: Node) -> bool:
        """Report whether a declared non-class binding owns a spelled type name."""
        symbol = self.resolve(node)
        return symbol is not None and symbol.kind != "class"

    def _shadowed_call(self, value: Node) -> bool:
        """Report whether a real call target already owns this value's type."""
        current: Node | None = value
        while current is not None:
            callee = self.syntax.constructor(current) if self.syntax.is_call(current) else None
            if callee is not None:
                return self._declared_call_target(callee)
            current = self.syntax.wrapped_value(current)
        return False

    def _declared_call_target(self, callee: Node) -> bool:
        """Outrank spelling whenever the call target resolves to a declared symbol."""
        return self.resolve(callee) is not None or self._call_scope(callee) is not None

    def _member(self, node: Node) -> Symbol | None:
        receiver, name = self.syntax.member_parts(node)
        if receiver is None or name is None:
            return None
        if self.syntax.base_receiver(receiver):
            return self._base_member(receiver, self.text(name))
        scope = self.value_scope(receiver)
        owner = self.resolve(receiver)
        static = owner is not None and (
            owner.kind == "class" or self.syntax.static_member(owner.node)
        )
        return self.member(scope, self.text(name), static) if scope is not None else None

    def _base_member(self, receiver: Node, name: str) -> Symbol | None:
        callee = self.syntax.constructor(receiver)
        if callee is not None and self.resolve(callee) is not None:
            return None
        current: int | None = self.locations.get(receiver.id, 0)
        static = False
        while current is not None:
            scope = self.scopes[current]
            if self.syntax.function(scope.node):
                static = self.syntax.static_member(scope.node)
            if scope.owner:
                return next(
                    (member for base in scope.bases if (member := self.member(base, name, static))),
                    None,
                )
            current = scope.parent
        return None

    def member(self, scope: Scope, name: str, static: bool = False) -> Symbol | None:
        pending = [scope]
        seen: set[int] = set()
        while pending:
            current = pending.pop()
            if current.node.id in seen:
                continue
            seen.add(current.node.id)
            symbol = current.static_symbols.get(name) if static else current.symbols.get(name)
            if symbol is not None:
                return symbol
            pending.extend(current.bases)
        return self.member(scope, name) if static else None

    def class_scope(self, name: str) -> Scope | None:
        local = self.classes.get(name)
        return self.scopes[local] if local is not None else self.imported_classes.get(name)

    def value_scope(self, value: Node | None) -> Scope | None:
        if value is not None and (owner := self.owner_index(value)) is not self:
            return owner.value_scope(value)
        if value is None:
            return None
        value = self.syntax.single_value(value)
        node = self._spelled_value_type(value)
        if node is not None:
            return self._annotation_scope(node)
        callee = self.syntax.constructor(value)
        if callee is not None:
            return self._call_scope(callee)
        symbol = self.resolve(value)
        return symbol.class_scope if symbol is not None else None

    def _call_scope(self, callee: Node) -> Scope | None:
        symbol = self.resolve(callee)
        if symbol is not None:
            return symbol.class_scope
        receiver, name = self.syntax.member_parts(callee)
        if (
            receiver is not None
            and name is not None
            and self.syntax.collection_values(self.text(name))
        ):
            return self.value_scope(receiver)
        return None

    def refresh(self) -> None:
        """Resolve references after peer declarations and imported types are connected."""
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
                return parameter or self._bind(name, "field", scope_id)
        return None

    def _iterations(self) -> None:
        for node in walk(self.context.root):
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
        for node in walk(self.context.root):
            if node.id in self.declarations or self.in_annotation(node):
                continue
            if not self.syntax.identifier(node) and not self.syntax.member_expression(node):
                continue
            symbol = self.resolve(node)
            if not self.syntax.read(node):
                continue
            if symbol is not None:
                if node not in symbol.reads:
                    symbol.reads.append(node)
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
        return self.syntax.in_annotation(node)
