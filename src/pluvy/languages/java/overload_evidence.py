"""Prove which literal arguments a same-name Java method declared by an enclosing type binds."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from tree_sitter import Node

from pluvy.languages.java.test_syntax import _call_name, _unwrapped
from pluvy.parsing.treesitter import field, node_text

type ArgumentKind = Literal[
    "string",
    "character",
    "integer",
    "long",
    "double",
    "float",
    "boolean",
    "null",
]
"""A literal fact proved by syntax alone; ``None`` marks an argument syntax cannot classify."""

_KINDS: frozenset[ArgumentKind] = frozenset(
    {
        "string",
        "character",
        "integer",
        "long",
        "double",
        "float",
        "boolean",
        "null",
    }
)
_NUMERIC_KINDS: frozenset[ArgumentKind] = _KINDS - {"string", "boolean", "null"}
_PRIMITIVE_TYPES = frozenset({"integral_type", "floating_point_type"})
_PARAMETER_TYPES = frozenset({"formal_parameter", "spread_parameter"})
_SPREAD_SYNTAX = frozenset({"modifiers", "variable_declarator"})

_ACCEPTS: Mapping[str, frozenset[ArgumentKind]] = MappingProxyType(
    {
        "byte": frozenset(),
        "short": frozenset(),
        "char": frozenset({"character"}),
        "int": frozenset({"character", "integer"}),
        "long": frozenset({"character", "integer", "long"}),
        "float": frozenset({"character", "integer", "long", "float"}),
        "double": _NUMERIC_KINDS,
        "boolean": frozenset({"boolean"}),
        "array": frozenset({"null"}),
        "String": frozenset({"string", "null"}),
        "CharSequence": frozenset({"string", "null"}),
        "Boolean": frozenset({"boolean", "null"}),
        "Character": frozenset({"character", "null"}),
        "Integer": frozenset({"integer", "null"}),
        "Long": frozenset({"long", "null"}),
        "Float": frozenset({"float", "null"}),
        "Double": frozenset({"double", "null"}),
        "Short": frozenset({"null"}),
        "Byte": frozenset({"null"}),
        "Number": frozenset({"integer", "long", "double", "float", "null"}),
    }
)
"""Literal kinds each declared parameter type receives by invocation conversion.

Every other declared type (``Object``, project types, type variables, generics) receives every
literal, so it never excludes a declaration.
"""

_LITERAL_KINDS: Mapping[str, ArgumentKind] = MappingProxyType(
    {
        "string_literal": "string",
        "character_literal": "character",
        "true": "boolean",
        "false": "boolean",
        "null_literal": "null",
        "decimal_integer_literal": "integer",
        "hex_integer_literal": "integer",
        "octal_integer_literal": "integer",
        "binary_integer_literal": "integer",
        "decimal_floating_point_literal": "double",
        "hex_floating_point_literal": "double",
    }
)


def _argument_kind(argument: Node) -> ArgumentKind | None:
    """Classify one literal argument expression; non-literal syntax proves nothing."""
    current = _unwrapped(argument)
    kind = _LITERAL_KINDS.get(current.type)
    if kind == "integer":
        return "long" if node_text(current)[-1:] in ("L", "l") else "integer"
    if kind == "double":
        return "float" if node_text(current)[-1:] in ("f", "F") else "double"
    return kind


def _accepted_kinds(declared: Node) -> frozenset[ArgumentKind]:
    """List literal kinds that reach one declared type by invocation conversion."""
    if declared.type in _PRIMITIVE_TYPES:
        accepts = _ACCEPTS[node_text(declared)]
    elif declared.type == "boolean_type":
        accepts = _ACCEPTS["boolean"]
    elif declared.type == "array_type":
        accepts = _ACCEPTS["array"]
    else:
        base = declared.named_children[0] if declared.type == "generic_type" else declared
        accepts = _ACCEPTS.get(node_text(base).rsplit(".", 1)[-1], _KINDS)
    return accepts


def _parameter_rejections(parameter: Node) -> frozenset[ArgumentKind]:
    """List literal kinds that cannot bind one formal or spread parameter."""
    if parameter.type == "spread_parameter":
        element = next(
            (child for child in parameter.named_children if child.type not in _SPREAD_SYNTAX),
            None,
        )
        if element is None:
            return frozenset()
        return (_KINDS - _accepted_kinds(element)) - {"null"}
    declared = field(parameter, "type")
    return _KINDS - _accepted_kinds(declared) if declared is not None else frozenset()


def _named_methods(container: Node, name: str) -> tuple[Node, ...]:
    """List the method declarations named ``name`` directly owned by a type body."""
    return tuple(
        method
        for method in container.named_children
        if method.type == "method_declaration" and _call_name(method) == name
    )


def _parameters(method: Node) -> tuple[Node, ...]:
    parameters = field(method, "parameters")
    if parameters is None:
        return ()
    return tuple(child for child in parameters.named_children if child.type in _PARAMETER_TYPES)


@dataclass(frozen=True)
class JavaOverloadEvidence:
    """Prove whether a same-name method declared by an enclosing Java type may own a call.

    Only literal arguments exclude a declaration. Identifiers, calls and other expressions prove
    nothing, so a declaration that may still receive the call keeps owning it.
    """

    parameters: tuple[Node, ...]

    @classmethod
    def declares(cls, name: str, container: Node) -> bool:
        """Report whether a type body directly declares a method named ``name`` with any arity."""
        return bool(_named_methods(container, name))

    @classmethod
    def declared(
        cls, name: str, containers: tuple[Node, ...], arity: int
    ) -> tuple[JavaOverloadEvidence, ...]:
        """Collect ``name`` methods with ``arity`` parameters directly owned by each type body."""
        return tuple(
            cls(parameters)
            for container in containers
            for method in _named_methods(container, name)
            if len(parameters := _parameters(method)) == arity
        )

    def may_bind(self, arguments: tuple[Node, ...]) -> bool:
        """Report whether every literal argument may still reach its declared parameter."""
        kinds = (_argument_kind(argument) for argument in arguments)
        return not any(
            kind is not None and kind in _parameter_rejections(parameter)
            for kind, parameter in zip(kinds, self.parameters, strict=True)
        )
