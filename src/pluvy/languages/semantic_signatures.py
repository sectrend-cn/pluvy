"""Reusable function-signature and parameter-slot interpretation for semantic adapters."""

from abc import ABC, abstractmethod

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.parsing.treesitter import field, spelling, walk
from pluvy.semantics.model import ParameterSlot


class SemanticSignatures(ABC):
    """Interpret function signatures, explicit parameters and declared result bindings."""

    receiver_names: tuple[str, ...] = ()
    variadic_patterns = frozenset[str]()

    def result_annotation(self, node: Node) -> Node | None:
        return field(node, "return_type") or field(node, "result")

    def result_type(self, node: Node, declared: Node) -> Node | None:
        """A declared result is its own type evidence by default."""
        return declared

    def parameter_annotation(self, node: Node, stop: Node) -> Node | None:
        current: Node | None = node
        while current is not None and current != stop:
            annotation = field(current, "type")
            if annotation is not None:
                return annotation
            current = current.parent
        return None

    def named_results(self, node: Node) -> tuple[Node, ...]:
        """Named result bindings; languages without them declare none."""
        return ()

    @abstractmethod
    def parameters(self, node: Node) -> tuple[Node, ...]:
        """Return the adapter's explicit parameter bindings."""

    def parameter_slots(
        self, node: Node, context: TreeContext
    ) -> tuple[tuple[ParameterSlot, Node], ...]:
        parameters = field(node, "parameters")
        if parameters is None:
            return ()
        result: list[tuple[ParameterSlot, Node]] = []
        keyword_only = False
        position = 0
        for parameter in self.parameters(node):
            name = spelling(parameter, context.source)
            if name in self.receiver_names:
                continue
            root = parameter
            while root.parent is not None and root.parent != parameters:
                root = root.parent
            previous = root.prev_named_sibling
            keyword_only = keyword_only or (
                previous is not None and previous.type == "keyword_separator"
            )
            slot = self._parameter_slot(root, name, position, keyword_only)
            result.append((slot, parameter))
            keyword_only = keyword_only or slot.kind == "variadic"
            position += 1
        return tuple(result)

    def _parameter_slot(
        self, node: Node, name: str, position: int, keyword_only: bool
    ) -> ParameterSlot:
        kinds = {child.type for child in walk(node)}
        if "dictionary_splat_pattern" in kinds:
            return ParameterSlot("keywords")
        if kinds.intersection(self.variadic_patterns):
            return ParameterSlot("variadic")
        if keyword_only:
            return ParameterSlot("keyword", name=name)
        return ParameterSlot("positional", position=position)
