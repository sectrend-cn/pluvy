"""Resolve Python import aliases visible at each reference site."""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from tree_sitter import Node

from pluvy.languages.python.type_syntax import _LOCAL, _text
from pluvy.parsing.treesitter import field

_SCOPES = frozenset({"function_definition", "lambda", "class_definition"})


def _within(body: Node | None, reference: Node) -> bool:
    return (
        body is not None
        and body.start_byte <= reference.start_byte
        and reference.end_byte <= body.end_byte
    )


@dataclass(frozen=True)
class _FunctionBindings:
    """Value and type parameter names declared by one Python function."""

    parameters: frozenset[str]
    type_parameters: frozenset[str]


class _LocalNames(Mapping[str, str]):
    """Expose local shadow names as a read-only view of the local marker."""

    def __init__(self, names: frozenset[str]) -> None:
        self._names = names

    def __getitem__(self, name: str) -> str:
        if name in self._names:
            return _LOCAL
        raise KeyError(name)

    def __iter__(self) -> Iterator[str]:
        return iter(self._names)

    def __len__(self) -> int:
        return len(self._names)


class _LayeredAliases(Mapping[str, str]):
    """Resolve names from read-only binding layers in priority order."""

    def __init__(self, layers: tuple[Mapping[str, str], ...]) -> None:
        self._layers = layers

    def __getitem__(self, name: str) -> str:
        for layer in self._layers:
            try:
                return layer[name]
            except KeyError:
                continue
        raise KeyError(name)

    def __iter__(self) -> Iterator[str]:
        seen: set[str] = set()
        for layer in self._layers:
            for name in layer:
                if name not in seen:
                    seen.add(name)
                    yield name

    def __len__(self) -> int:
        return len(set().union(*self._layers))


def _identifier_name(node: Node | None) -> str | None:
    if node is None:
        return None
    if node.type == "identifier":
        return _text(node)
    if node.type in {"list_splat_pattern", "dictionary_splat_pattern"}:
        identifier = next(
            (child for child in node.named_children if child.type == "identifier"),
            None,
        )
        return _text(identifier) if identifier is not None else None
    return None


def _parameter_name(parameter: Node) -> str | None:
    if parameter.type in {"default_parameter", "typed_default_parameter"}:
        return _identifier_name(field(parameter, "name"))
    if parameter.type == "typed_parameter":
        target = next(
            (
                child
                for child in parameter.named_children
                if child.type in {"identifier", "list_splat_pattern", "dictionary_splat_pattern"}
            ),
            None,
        )
        return _identifier_name(target)
    return _identifier_name(parameter)


def _type_parameter_names(holder: Node | None) -> frozenset[str]:
    if holder is None:
        return frozenset()
    names: set[str] = set()
    for declared in holder.named_children:
        node: Node | None = declared
        while node is not None and node.type in {"type", "constrained_type", "splat_type"}:
            children = node.named_children
            node = children[0] if children else None
        if node is not None and node.type == "identifier":
            names.add(_text(node))
    return frozenset(names)


def _function_bindings(node: Node) -> _FunctionBindings:
    parameters = field(node, "parameters")
    names: set[str] = set()
    if parameters is not None:
        for parameter in parameters.named_children:
            name = _parameter_name(parameter)
            if name is not None:
                names.add(name)
    return _FunctionBindings(
        parameters=frozenset(names),
        type_parameters=_type_parameter_names(field(node, "type_parameters")),
    )


def _default_value(parameters: Node, reference: Node) -> bool:
    current = reference
    while current != parameters:
        parent = current.parent
        if parent is None:
            return False
        if (
            parent.type in {"default_parameter", "typed_default_parameter"}
            and parent.parent == parameters
            and field(parent, "value") == current
        ):
            return True
        current = parent
    return False


class ImportAliases:
    """Own lexical import bindings and their visibility at main-tree references."""

    def __init__(self, nodes: tuple[Node, ...]) -> None:
        self._module: dict[str, str] = {}
        self._scopes: dict[int, dict[str, str]] = {}
        self._hidden: dict[int, Mapping[str, str]] = {}
        self._typed: dict[int, Mapping[str, str]] = {}
        for node in nodes:
            if node.type in {"import_statement", "import_from_statement"}:
                owner = self._owner(node)
                table = self._module if owner is None else self._scopes.setdefault(owner, {})
                self._record(node, table)
            elif node.type in {"function_definition", "lambda"}:
                bindings = _function_bindings(node)
                if bindings.parameters or bindings.type_parameters:
                    self._hidden[node.id] = _LocalNames(
                        bindings.parameters | bindings.type_parameters
                    )
                    self._typed[node.id] = _LocalNames(bindings.type_parameters)
        self._module_aliases: Mapping[str, str] = MappingProxyType(self._module)

    def visible(self, reference: Node) -> Mapping[str, str]:
        """Return the import aliases visible at a main-tree reference node."""
        if not self._scopes and not self._hidden:
            return self._module_aliases
        scopes = self._enclosing(reference)
        if not scopes:
            return self._module_aliases
        layers: list[Mapping[str, str]] = []
        entered_function = False
        entered_class = False
        for scope in scopes:
            in_body = _within(field(scope, "body"), reference)
            if not in_body:
                self._append_header_shadow(layers, scope, reference)
                continue
            if scope.type == "class_definition":
                if entered_function or entered_class:
                    continue
                entered_class = True
            else:
                entered_function = True
            self._append_body_layers(layers, scope, reference)
        layers.append(self._module_aliases)
        return _LayeredAliases(tuple(layers))

    def _append_header_shadow(
        self, layers: list[Mapping[str, str]], scope: Node, reference: Node
    ) -> None:
        shadow = self._hidden_bindings(scope, reference)
        if shadow is not None:
            layers.append(shadow)

    def _append_body_layers(
        self, layers: list[Mapping[str, str]], scope: Node, reference: Node
    ) -> None:
        imports = self._scopes.get(scope.id)
        if imports is not None:
            layers.append(imports)
        shadow = self._hidden_bindings(scope, reference)
        if shadow is not None:
            layers.append(shadow)

    def _hidden_bindings(self, scope: Node, reference: Node) -> Mapping[str, str] | None:
        if _within(field(scope, "body"), reference):
            return self._hidden.get(scope.id)
        if _within(field(scope, "type_parameters"), reference) or _within(
            field(scope, "return_type"), reference
        ):
            return self._typed.get(scope.id)
        parameters = field(scope, "parameters")
        if (
            parameters is not None
            and _within(parameters, reference)
            and not _default_value(parameters, reference)
        ):
            if scope.type == "lambda":
                return self._hidden.get(scope.id)
            return self._typed.get(scope.id)
        return None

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
