"""Resolve Python import aliases visible at each reference site."""

from collections.abc import Mapping
from types import MappingProxyType

from tree_sitter import Node

from pluvy.languages.python.type_syntax import _text
from pluvy.parsing.treesitter import field

_SCOPES = frozenset({"function_definition", "class_definition"})


def _within(body: Node | None, reference: Node) -> bool:
    return (
        body is not None
        and body.start_byte <= reference.start_byte
        and reference.end_byte <= body.end_byte
    )


class ImportAliases:
    """Own lexical import bindings and their visibility at main-tree references."""

    def __init__(self, nodes: tuple[Node, ...]) -> None:
        self._module: dict[str, str] = {}
        self._scopes: dict[int, dict[str, str]] = {}
        for node in nodes:
            if node.type in {"import_statement", "import_from_statement"}:
                owner = self._owner(node)
                table = self._module if owner is None else self._scopes.setdefault(owner, {})
                self._record(node, table)

    def visible(self, reference: Node) -> Mapping[str, str]:
        """Return the import aliases visible at a main-tree reference node."""
        aliases: dict[str, str] = {}
        entered_function = False
        entered_class = False
        for scope in self._enclosing(reference):
            if not _within(field(scope, "body"), reference):
                continue
            if scope.type == "function_definition":
                entered_function = True
            elif entered_function or entered_class:
                continue
            else:
                entered_class = True
            for name, qualified in self._scopes.get(scope.id, {}).items():
                aliases.setdefault(name, qualified)
        for name, qualified in self._module.items():
            aliases.setdefault(name, qualified)
        return MappingProxyType(aliases)

    def _enclosing(self, reference: Node) -> tuple[Node, ...]:
        scopes: list[Node] = []
        current = reference.parent
        while current is not None:
            if current.type in _SCOPES:
                scopes.append(current)
            current = current.parent
        return tuple(scopes)

    def _owner(self, node: Node) -> int | None:
        current = node.parent
        while current is not None:
            if current.type in _SCOPES:
                return current.id
            current = current.parent
        return None

    def _record(self, node: Node, table: dict[str, str]) -> None:
        module = field(node, "module_name")
        for entry in node.children_by_field_name("name"):
            target, alias = field(entry, "name") or entry, field(entry, "alias")
            name = _text(target)
            table[_text(alias) if alias is not None else name] = (
                f"{_text(module)}.{name}" if module is not None else name
            )
