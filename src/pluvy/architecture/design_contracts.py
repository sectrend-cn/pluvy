"""Consumer-owned syntax evidence for architectural object-design checks."""

from typing import Protocol

from tree_sitter import Node

from pluvy.architecture.options import DispatchSelector
from pluvy.source import Source


class DesignSyntax(Protocol):
    """Interpret selectors and public module functions without evaluating policy."""

    def dispatch(
        self, node: Node, source: Source, selectors: tuple[DispatchSelector, ...]
    ) -> bool: ...
    def module_functions(self, root: Node) -> tuple[Node, ...]: ...
    def function_name(self, node: Node) -> Node | None: ...


class PublicFunctionSyntax(Protocol):
    """Decide whether a module-level function name is a language's public entry."""

    def public_function(self, name: Node, source: Source) -> bool: ...
