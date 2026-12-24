"""Declaration phase: open one snapshot's lexical scopes and bind its declared names."""

from typing import TYPE_CHECKING

from tree_sitter import Node

from pluvy.semantics.model import Scope

if TYPE_CHECKING:
    from pluvy.semantics.index import SemanticIndex


class ScopeDeclarations:
    """Own the one-time declaration walk and the transient regions it opens.

    The walk runs once while a ``SemanticIndex`` is constructed. Binding-scope
    overrides and the region each node hands to its later siblings exist only during
    that walk, so they live here; the index keeps the scopes, locations, classes,
    functions and declarations the walk produces.
    """

    def __init__(self, index: "SemanticIndex") -> None:
        self.index = index
        self.syntax = index.syntax
        self._binding_scopes: dict[int, int] = {}
        self._regions: dict[int, int] = {}

    def declare(self, node: Node, scope: int) -> None:
        """Declare one node's subtree and record the region its later siblings inherit."""
        scope = self._binding_scopes.get(node.id, scope)
        self.index.locations[node.id] = scope
        own = self._owned_scope(node, scope)
        if own != scope:
            self._link_exterior(node, scope)
        region = self._binding_region(node, own)
        current = own
        for child in node.named_children:
            self.declare(child, own if self.syntax.hoisted(child) else current)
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
        self.index.scopes.append(Scope(node, scope))
        return len(self.index.scopes) - 1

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
        self.index.scopes.append(Scope(statement, scope))
        region = len(self.index.scopes) - 1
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
            symbol = self.index.bind(name, "field", scope)
            symbol.annotation = self.syntax.annotation(node)
            symbol.value = self.syntax.value(node)

    def _class(self, node: Node, scope: int) -> int:
        name = self.syntax.class_name(node)
        if name is None:
            return scope
        symbol = self.index.bind(name, "class", scope)
        symbol.type_name = symbol.name
        self.index.classes[symbol.name] = len(self.index.scopes)
        self.index.scopes.append(Scope(node, scope, owner=symbol.name))
        symbol.class_scope = self.index.scopes[-1]
        return len(self.index.scopes) - 1

    def _function(self, node: Node, scope: int) -> int:
        name = self.syntax.function_name(node)
        if name is not None:
            named = self._binding_scopes.get(name.id, scope)
            symbol = self.index.bind(name, "function", named, self.syntax.static_member(node))
            symbol.binds_value = self.syntax.binds_value(node)
            symbol.value = node
            declared = self.syntax.result_annotation(node)
            symbol.annotation = declared
            symbol.annotation_text = self.index.text(declared) if declared is not None else ""
            symbol.result_type = (
                self.syntax.result_type(node, declared) if declared is not None else None
            )
            symbol.exported = self.syntax.exported(node, symbol.name, self.index.context)
            self.index.functions[node.id] = symbol
        self.index.scopes.append(Scope(node, scope))
        own = len(self.index.scopes) - 1
        for parameter in self.syntax.parameters(node):
            symbol = self.index.bind(parameter, "parameter", own)
            symbol.annotation = self.syntax.parameter_annotation(parameter, node)
            if self.index.scopes[scope].owner and self.syntax.parameter_property(
                parameter, node, self.index.context
            ):
                self.index.scopes[scope].parameter_properties[symbol.name] = symbol
        for result in self.syntax.named_results(node):
            symbol = self.index.bind(result, "variable", own)
            symbol.annotation = self.syntax.parameter_annotation(result, node)
        return own
