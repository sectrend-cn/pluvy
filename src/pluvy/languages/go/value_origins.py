"""Resolve Go value origins through concrete calls without expanding type constraints."""

from typing import Literal

from tree_sitter import Node

from pluvy.languages.go.project_values import GoProjectValues
from pluvy.languages.semantic_nodes import SemanticNodes
from pluvy.parsing.treesitter import field
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import Scope, Symbol

type EncoderKind = Literal["json", "xml"]


class GoValueOrigins:
    """Retain declaration ownership while walking aliases and actual argument bindings."""

    def __init__(self, index: SemanticIndex, values: GoProjectValues) -> None:
        self.index = index
        self.values = values

    def owner(self, node: Node) -> SemanticIndex:
        return self.values.owner(node)

    def resolve(self, node: Node) -> Symbol | None:
        return self.values.resolve(node)

    def encoder_parameter(self, node: Node) -> EncoderKind | None:
        """Prove that a bare identifier names a standard encoder parameter at its call position."""
        index = self.owner(node)
        identifier = index.syntax.single_value(node)
        if identifier.type != "identifier":
            return None
        symbol = index.resolve(identifier)
        if symbol is None or symbol.kind != "parameter" or symbol.annotation is None:
            return None
        if any(index.syntax.declares_unresolved(write) for write in symbol.writes):
            return None
        qualified = self._encoder_type(symbol.annotation)
        package = self._encoder_package(index, qualified) if qualified is not None else None
        entry = self.values.import_entry(package) if package is not None else None
        return self._encoder_module(entry.module) if entry is not None else None

    def encoder_alias(self, node: Node) -> EncoderKind | None:
        """Prove one untouched `:=` alias of an unwritten standard encoder parameter."""
        index = self.owner(node)
        identifier = index.syntax.single_value(node)
        alias = index.resolve(identifier) if identifier.type == "identifier" else None
        value = self._alias_value(alias)
        if value is None:
            return None
        kind = self.encoder_parameter(value)
        parameter = self.owner(value).resolve(value)
        if kind is None or parameter is None or parameter.writes:
            return None
        return kind

    def _alias_value(self, alias: Symbol | None) -> Node | None:
        """Return the bare right-hand identifier of a variable's only single `:=` declaration."""
        if alias is None or alias.kind != "variable":
            return None
        declaration = self._sole_declaration(alias)
        if declaration is None:
            return None
        right = field(declaration, "right")
        if right is None:
            return None
        value = self.owner(alias.node).syntax.single_value(right)
        return value if value.type == "identifier" else None

    def _sole_declaration(self, alias: Symbol) -> Node | None:
        """Return the `:=` short declaration when the variable is its only target and write."""
        targets = alias.node.parent
        if targets is None:
            return None
        declaration = targets.parent
        if declaration is None or declaration.type != "short_var_declaration":
            return None
        if not self._declares_sole_target(alias, declaration, targets):
            return None
        return declaration

    def _declares_sole_target(self, alias: Symbol, declaration: Node, targets: Node) -> bool:
        """Require one `:=` target whose identity is the variable's only write."""
        left = field(declaration, "left")
        if left is None or left.id != targets.id:
            return False
        if not any(child.type == ":=" for child in declaration.children):
            return False
        sole = self.owner(alias.node).syntax.single_value(targets)
        return (
            len(alias.writes) == 1
            and alias.writes[0].id == alias.node.id
            and sole.id == alias.node.id
        )

    def _encoder_type(self, annotation: Node) -> Node | None:
        nonvalue = SemanticNodes.nonvalue_children
        pointer = self._unwrapped_type(annotation, nonvalue)
        if pointer.type != "pointer_type":
            return None
        target = self._type_child(pointer, nonvalue)
        if target is None:
            return None
        qualified = self._unwrapped_type(target, nonvalue)
        return qualified if qualified.type == "qualified_type" else None

    def _unwrapped_type(self, node: Node, nonvalue: frozenset[str]) -> Node:
        while node.type == "parenthesized_type":
            child = self._type_child(node, nonvalue)
            if child is None:
                break
            node = child
        return node

    @staticmethod
    def _type_child(node: Node, nonvalue: frozenset[str]) -> Node | None:
        children = [child for child in node.named_children if child.type not in nonvalue]
        return children[0] if len(children) == 1 else None

    @staticmethod
    def _encoder_package(index: SemanticIndex, qualified: Node) -> Node | None:
        package = field(qualified, "package")
        name = field(qualified, "name")
        if package is None or name is None or index.text(name) != "Encoder":
            return None
        return package

    @staticmethod
    def _encoder_module(module: str) -> EncoderKind | None:
        if module == "encoding/json":
            return "json"
        if module == "encoding/xml":
            return "xml"
        return None

    def structural_scopes(
        self, node: Node, seen: frozenset[int] = frozenset()
    ) -> tuple[Scope, ...]:
        """Equality reads struct and array contents, but never pointer targets."""
        if node.id in seen:
            return ()
        seen = seen | {node.id}
        index = self.owner(node)
        node = index.syntax.single_value(node)
        if node.type in {"pointer_type", "slice_type", "map_type"}:
            return ()
        if node.type == "unary_expression" and index.text(node).startswith("&"):
            return ()
        callee = index.syntax.call(node)
        if callee is not None and index.text(callee) == "new":
            return ()
        annotation = index.syntax.value_type_node(node)
        if node.type == "array_type":
            annotation = field(node, "element")
        if node.type == "parenthesized_type":
            annotation = next(iter(node.named_children), None)
        if annotation is not None:
            return self.structural_scopes(annotation, seen)
        return self._structural_symbol_scopes(node, seen)

    def _structural_symbol_scopes(self, node: Node, seen: frozenset[int]) -> tuple[Scope, ...]:
        index = self.owner(node)
        callee = index.syntax.call(node)
        if callee is not None:
            if index.text(callee) == "new":
                return ()
            target = self.resolve(callee)
            return tuple(
                scope
                for result in self._results(target)
                for scope in self.structural_scopes(result, seen)
            )
        symbol = self.resolve(node)
        return self._structural_origin(symbol, seen) if symbol is not None else ()

    def _structural_origin(self, symbol: Symbol, seen: frozenset[int]) -> tuple[Scope, ...]:
        if symbol.kind == "class" and symbol.class_scope is not None:
            annotation = field(symbol.class_scope.node, "type")
            if annotation is not None and annotation.type != "struct_type":
                return self.structural_scopes(annotation, seen)
            return (symbol.class_scope,)
        origin = symbol.annotation or symbol.value
        if origin is not None and symbol.kind != "function":
            return self.structural_scopes(origin, seen)
        return ()

    def scopes(self, node: Node, seen: frozenset[int] = frozenset()) -> tuple[Scope, ...]:
        if node.id in seen:
            return ()
        seen = seen | {node.id}
        index = self.owner(node)
        node = index.syntax.single_value(node)
        wrapped = index.syntax.wrapped_value(node)
        if wrapped is not None:
            return self.scopes(wrapped, seen)
        annotation = index.syntax.value_type_node(node) or index.syntax.element_type(node)
        if annotation is not None:
            return self.scopes(annotation, seen)
        return self._resolved_scopes(node, seen)

    def _resolved_scopes(self, node: Node, seen: frozenset[int]) -> tuple[Scope, ...]:
        index = self.owner(node)
        if node.type == "type_identifier":
            scope = index.class_scope(index.text(node))
            if scope is not None:
                return self._class_scopes(scope, seen)
        symbol = self.resolve(node)
        if symbol is not None:
            return self._symbol_scopes(symbol, seen)
        return self._call_scopes(node, seen)

    def _call_scopes(self, node: Node, seen: frozenset[int]) -> tuple[Scope, ...]:
        index = self.owner(node)
        callee = index.syntax.call(node)
        target = self.resolve(callee) if callee is not None else None
        if target is not None:
            return tuple(
                scope for result in self._results(target) for scope in self.scopes(result, seen)
            )
        scope = index.value_scope(node)
        return (scope,) if scope is not None else ()

    def _results(self, target: Symbol | None) -> tuple[Node, ...]:
        if target is None or target.annotation is None:
            return ()
        annotation = target.annotation
        if annotation.type != "parameter_list":
            return (annotation,)
        return tuple(
            result
            for parameter in annotation.named_children
            if (result := field(parameter, "type")) is not None
        )

    def _symbol_scopes(self, symbol: Symbol, seen: frozenset[int]) -> tuple[Scope, ...]:
        if symbol.kind == "parameter" and symbol.class_scope is None:
            return self._parameter_scopes(symbol, seen)
        if symbol.kind == "class" and symbol.class_scope is not None:
            return self._class_scopes(symbol.class_scope, seen)
        if symbol.annotation is not None:
            scopes = self.scopes(symbol.annotation, seen)
            if scopes:
                return scopes
        if symbol.value is not None and symbol.kind != "function":
            return self.scopes(symbol.value, seen)
        return (symbol.class_scope,) if symbol.class_scope is not None else ()

    def _class_scopes(self, scope: Scope, seen: frozenset[int]) -> tuple[Scope, ...]:
        annotation = field(scope.node, "type")
        if annotation is not None and annotation.type != "struct_type":
            return self.scopes(annotation, seen)
        return (scope,)

    def _parameter_scopes(self, symbol: Symbol, seen: frozenset[int]) -> tuple[Scope, ...]:
        if symbol.annotation is not None:
            scopes = self.scopes(symbol.annotation, seen)
            if scopes:
                return scopes
        owner = self.owner(symbol.node)
        function = owner.scopes[symbol.scope].node
        if field(function, "type_parameters") is None:
            return ()
        return tuple(
            scope for value in self.arguments(symbol) for scope in self.scopes(value, seen)
        )

    def arguments(self, parameter: Symbol) -> tuple[Node, ...]:
        index = self.values.owner(parameter.node)
        function = index.scopes[parameter.scope].node
        parameters = index.syntax.parameters(function)
        positions = [slot for slot, name in enumerate(parameters) if name == parameter.node]
        if not positions:
            return ()
        return tuple(
            argument
            for peer, call, target in self.values.call_sites(function)
            if target.value == function
            and (argument := self._argument(peer, call, positions[0])) is not None
        )

    def _argument(self, peer: SemanticIndex, call: Node, position: int) -> Node | None:
        if call.type == "type_conversion_expression":
            return field(call, "operand") if position == 0 else None
        arguments = peer.syntax.arguments(call)
        return arguments[position] if position < len(arguments) else None
