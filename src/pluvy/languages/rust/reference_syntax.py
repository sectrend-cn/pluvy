"""Rust value paths, member expressions, macro member tokens and call targets."""

from typing import TYPE_CHECKING

from tree_sitter import Node

from pluvy.languages.rust.bindings import _visible_binding
from pluvy.languages.rust.captures import _argument_name_token
from pluvy.languages.rust.imports import (
    COMMENTS as _COMMENTS,
)
from pluvy.languages.rust.imports import (
    MODULES as _MODULES,
)
from pluvy.languages.rust.imports import (
    PATHS as _PATHS,
)
from pluvy.languages.rust.imports import (
    ImportEvidence,
    _module_root,
)
from pluvy.languages.rust.modules import (
    RustModuleItems,
    _module_rooted,
    _names_a_macro,
    _path_target,
    _target,
)
from pluvy.languages.rust.session_evidence import _tree_root
from pluvy.languages.semantic_nodes import SemanticNodes
from pluvy.parsing.treesitter import field, node_text

if TYPE_CHECKING:
    from collections.abc import Callable

    from pluvy.languages.rust.bindings import RustScopeNames

_ACCESS = frozenset({".", "::"})


class RustReferenceSyntax(SemanticNodes):
    """Resolve Rust values, member expressions, macro tokens and call targets."""

    if TYPE_CHECKING:
        _imports: dict[int, ImportEvidence]
        scope_names: Callable[[Node], RustScopeNames]
        module_items: Callable[[Node], RustModuleItems]

    def wrapped_value(self, node: Node) -> Node | None:
        """Reduce transparent wrappers and in-file module paths to the value they name."""
        value = field(node, "value")
        if node.type in self.wrappers and value is not None:
            return value
        if node.type in self.subscripts:
            children = [n for n in node.named_children if n.type not in self.nonvalue_children]
            return children[0] if children else None
        return self._named_value(node)

    def _named_value(self, node: Node) -> Node | None:
        """Reduce turbofish calls and module paths to the declared name they reach."""
        if node.type == "generic_function":
            return field(node, "function")
        if node.type in _PATHS and _module_rooted(node):
            return _path_target(node, self.module_items(_tree_root(node)))
        if node.type in _PATHS and _absolute_path(node):
            return field(node, "name")
        return super().wrapped_value(node)

    def constructor(self, node: Node) -> Node | None:
        return (
            field(node, "name") if node.type == "struct_expression" else super().constructor(node)
        )

    def member_expression(self, node: Node) -> bool:
        """Keyword-rooted, absolute and macro-named paths name no member lookup."""
        if node.type in _PATHS and (
            _module_rooted(node) or _absolute_path(node) or _names_a_macro(node)
        ):
            return False
        return super().member_expression(node) or _member_token(node)

    def member_parts(self, node: Node) -> tuple[Node | None, Node | None]:
        if node.type in _PATHS:
            return field(node, "path"), field(node, "name")
        if node.type == "field_expression":
            return field(node, "value"), field(node, "field")
        if node.type == "generic_function":
            inner = field(node, "function")
            return self.member_parts(inner) if inner is not None else (None, None)
        return _token_parts(node) or super().member_parts(node)

    def call(self, node: Node) -> Node | None:
        """Resolve a call target through turbofish and the alias bound at the call site.

        A macro invocation names a macro, which no value binding answers, so it is not a
        call target.
        """
        callee = super().call(node)
        if callee is None:
            return None
        name = _call_name(callee)
        if name is None or name.type != "identifier":
            return callee
        return self._aliased_name(name) or callee

    def _aliased_name(self, name: Node) -> Node | None:
        """Resolve an identifier that a keyword-rooted use alias binds at this point."""
        evidence = self._evidence_for(name)
        if evidence is None:
            return None
        names = self.scope_names(_tree_root(name))
        declaration = _visible_binding(name, node_text(name), evidence.values, names)
        if declaration is None or declaration.type != "use_declaration":
            return None
        items = self.module_items(_tree_root(name))
        return _declared_alias(declaration, node_text(name), evidence, items)

    def _evidence_for(self, node: Node) -> ImportEvidence | None:
        """Reuse the expanded use evidence of the snapshot that owns one node."""
        return self._imports.get(_tree_root(node).id)

    def read(self, node: Node) -> bool:
        """Attribute a keyword-rooted path to its target declaration, not to a local name."""
        if _argument_name_token(node) or _names_a_nonvalue(node):
            return False
        parent = node.parent
        if parent is not None and parent.type == "compound_assignment_expr":
            return True
        return super().read(node)


def _absolute_path(node: Node) -> bool:
    """Report an absolute path whose leading :: leaves the root segment unnamed."""
    return node.type in _PATHS and field(node, "path") is None


def _call_name(callee: Node | None) -> Node | None:
    """Read a turbofish specialization down to the name it calls."""
    while callee is not None and callee.type == "generic_function":
        callee = field(callee, "function")
    return callee


def _declared_alias(
    declaration: Node, name: str, evidence: ImportEvidence, items: RustModuleItems
) -> Node | None:
    for alias, module in evidence.aliases.get(declaration.id, ()):
        if alias != name or _module_root(module) not in _MODULES:
            continue
        target = _target(declaration, tuple(module.split("::")), items)
        if target is not None:
            return target
    return None


def _member_token(node: Node) -> bool:
    """Report macro tokens that name a member, since macro bodies stay untyped token trees."""
    parent = node.parent
    previous = _previous(node)
    return (
        node.type == "identifier"
        and parent is not None
        and parent.type == "token_tree"
        and previous is not None
        and previous.type in _ACCESS
    )


def _token_parts(node: Node) -> tuple[Node, Node] | None:
    """Pair a macro member token with the receiver token written ahead of it."""
    receiver = _previous_named(node)
    if not _member_token(node) or receiver is None:
        return None
    return receiver, node


def _previous(node: Node) -> Node | None:
    sibling = node.prev_sibling
    while sibling is not None and sibling.type in _COMMENTS:
        sibling = sibling.prev_sibling
    return sibling


def _previous_named(node: Node) -> Node | None:
    sibling = node.prev_named_sibling
    while sibling is not None and sibling.type in _COMMENTS:
        sibling = sibling.prev_named_sibling
    return sibling


def _names_a_nonvalue(node: Node) -> bool:
    """Report a name that spells a macro, a loop label or a keyword path's own root.

    Every segment of a macro name is in the macro namespace, so no part of a macro name is a
    value read, whatever spelling and however many segments the name has.
    """
    if _names_a_macro(node):
        return True
    parent = node.parent
    if parent is None:
        return False
    if parent.type == "label":
        return True
    if parent.type == "macro_invocation":
        return field(parent, "macro") == node
    return (
        parent.type in _PATHS
        and field(parent, "name") == node
        and (_module_rooted(parent) or _absolute_path(parent) or _names_a_macro(parent))
    )
