"""Rust annotations, Self types, confirmations, aliases and erased-type evidence."""

from typing import TYPE_CHECKING

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.languages.rust.imports import (
    COMMENTS as _COMMENTS,
)
from pluvy.languages.rust.imports import (
    PATHS as _PATHS,
)
from pluvy.languages.rust.modules import RustModuleItems, _container, _segments
from pluvy.languages.rust.paths import _path_root
from pluvy.languages.rust.session_evidence import _tree_root
from pluvy.languages.rust.type_syntax import _erased_type
from pluvy.languages.semantic_nodes import SemanticNodes
from pluvy.parsing.treesitter import field, node_text, walk

if TYPE_CHECKING:
    from collections.abc import Callable

    from pluvy.languages.rust.imports import ImportEvidence

_ELEMENTS = frozenset(
    {b"Vec", b"VecDeque", b"LinkedList", b"HashSet", b"BTreeSet", b"BinaryHeap", b"Box", b"Cow"}
)
_TYPE_DECLARATIONS = frozenset(
    {"struct_item", "enum_item", "trait_item", "union_item", "type_item"}
)
_TYPE_NODES = frozenset(
    {
        "type_arguments",
        "type_parameters",
        "type_parameter",
        "where_clause",
        "trait_bounds",
        "generic_type",
        "scoped_type_identifier",
        "reference_type",
        "tuple_type",
        "array_type",
        "pointer_type",
        "function_type",
        "dynamic_type",
        "bounded_type",
        "abstract_type",
        "qualified_type",
        "bracketed_type",
        "use_declaration",
        "attribute_item",
        "inner_attribute_item",
        "macro_definition",
    }
)


class RustTypeEvidence(SemanticNodes):
    """Resolve Rust annotations, aliases and erased-value type evidence."""

    if TYPE_CHECKING:
        _renamed: dict[int, frozenset[str]]
        import_evidence: Callable[[TreeContext], ImportEvidence]
        module_items: Callable[[Node], RustModuleItems]

    def result_annotation(self, node: Node) -> Node | None:
        """Spell a bare Self result as the type of the impl that declares it."""
        return _self_type(node, super().result_annotation(node))

    def result_type(self, node: Node, declared: Node) -> Node | None:
        """Withhold type evidence for a result whose outer type this file cannot confirm.

        The function still declares a value, but such an outer type names no type the
        analysis can follow, so the shared index leaves the result untyped instead of
        binding it to a same-named in-file type.
        """
        return None if self._unconfirmed(declared) else declared

    def parameter_annotation(self, node: Node, stop: Node) -> Node | None:
        """Spell a bare Self parameter as the impl type, or withhold its type evidence.

        A written type whose outer name this file cannot confirm is no evidence for the
        parameter, so the shared index records its member reads as unresolved instead of
        binding them to a same-named in-file type.
        """
        written = _self_type(node, super().parameter_annotation(node, stop))
        return None if written is not None and self._unconfirmed(written) else written

    def _unconfirmed(self, annotation: Node) -> bool:
        """Report an annotation whose outer type this file cannot confirm.

        An inline-module path confirms a container only when its terminal names a
        declaration that is not a type alias, and a plain outer name is no evidence when
        this file declares it as a type alias or renames an import to it.
        """
        outer = _outer_type(annotation)
        if outer is None:
            return False
        renamed = self._renamed_names(_tree_root(annotation))
        for child in walk(outer):
            if child.type == "scoped_type_identifier":
                if _alias_path(child, self.module_items(_tree_root(annotation))):
                    return True
            elif child.type == "type_identifier" and node_text(child) in renamed:
                return True
        return False

    def _renamed_names(self, root: Node) -> frozenset[str]:
        """Reuse one snapshot's type-alias and use-rename names for every annotation."""
        names = self._renamed.get(root.id)
        if names is None:
            names = _declared_type_names(root)
            self._renamed[root.id] = names
        return names

    def value_type_node(self, node: Node) -> Node | None:
        if node.type == "struct_expression":
            return field(node, "name")
        if node.type == "identifier" and node_text(node) == "Self":
            return _self_annotation(node)
        return None

    def element_type(self, node: Node) -> Node | None:
        """Reduce owned and borrowed single-element containers to their element type."""
        if node.type == "reference_type":
            inner = field(node, "type")
            return self.element_type(inner) if inner is not None else None
        if node.type != "generic_type":
            return None
        base, arguments = field(node, "type"), field(node, "type_arguments")
        if base is None or arguments is None or len(arguments.named_children) != 1:
            return None
        return (
            arguments.named_children[0]
            if node_text(base).rsplit("::", 1)[-1].encode() in (_ELEMENTS)
            else None
        )

    def in_annotation(self, node: Node) -> bool:
        """Report a type position, including a keyword path root that names a module."""
        if node.type == "identifier" and _path_root(node):
            return True
        current = node
        while current is not None:
            parent = current.parent
            if parent is None:
                return False
            if parent.type in _TYPE_NODES:
                return True
            if self.function(parent) or parent.type in self.blocks:
                return False
            if field(parent, "type") == current or field(parent, "return_type") == current:
                return True
            current = parent
        return False

    def dictionary(self, node: Node, context: TreeContext) -> bool:
        """Judge erased value types on the binding identity, never on the written text."""
        return _erased_type(node, context, self._imported_module(node, context)) is not None

    def _imported_module(self, node: Node, context: TreeContext) -> str:
        """Read one binding's canonical module from the snapshot's expanded use tree."""
        symbol = context.require_index().resolve(node)
        if symbol is None or symbol.kind != "import":
            return ""
        return self.import_evidence(context).modules.get(symbol.node.id, "")

    def specialized(self, node: Node, context: TreeContext) -> bool:
        return node.type == "generic_function" and not self._broad(node, context)

    def _broad(self, node: Node, context: TreeContext) -> bool:
        return any(self._erased(child, context) for child in walk(node))

    def _erased(self, child: Node, context: TreeContext) -> bool:
        if child.type == "dynamic_type":
            trait = field(child, "trait")
            return trait is not None and node_text(trait).rsplit("::", 1)[-1] == "Any"
        return child.type in _PATHS | {"type_identifier"} and self.dictionary(child, context)


def _unit_annotation(annotation: Node | None) -> bool:
    """Report a unit or never return type, ignoring wrapping parentheses and comments.

    A type node with its own anonymous comma is a tuple, so ``((),)`` and ``(i32,)`` carry a
    value even though their only named child is the empty type.
    """
    current = annotation
    while current is not None and current.type in {"tuple_type", "parenthesized_type"}:
        if _tuple_comma(current):
            return False
        children = [child for child in current.named_children if child.type not in _COMMENTS]
        current = children[0] if len(children) == 1 else None
    return current is not None and current.type in {"unit_type", "never_type"}


def _tuple_comma(node: Node) -> bool:
    """Report a type node whose own anonymous comma makes it a one-element tuple."""
    return any(child.type == "," for child in node.children)


def _enclosing_impl(node: Node) -> Node | None:
    current = node.parent
    while current is not None and current.type != "impl_item":
        current = current.parent
    return current


def _self_annotation(node: Node) -> Node | None:
    impl = _enclosing_impl(node)
    return field(impl, "type") if impl is not None else None


def _self_type(node: Node, annotation: Node | None) -> Node | None:
    """Replace a bare ``Self`` annotation with the impl type that declares it.

    Only a ``Self`` written as the whole type or behind references is a declared type's own
    name; a ``Self`` nested inside another generic type keeps the annotation as written,
    because that outer type is not resolved.
    """
    outer = annotation
    while outer is not None and outer.type == "reference_type":
        outer = field(outer, "type")
    if outer is None or outer.type != "type_identifier" or node_text(outer) != "Self":
        return annotation
    return _self_annotation(node) or annotation


def _outer_type(annotation: Node) -> Node | None:
    """Return the outer type an annotation spells, looking through references and generics."""
    outer: Node | None = annotation
    while outer is not None and outer.type == "reference_type":
        outer = field(outer, "type")
    if outer is not None and outer.type == "generic_type":
        return field(outer, "type")
    return outer


def _alias_path(path: Node, items: RustModuleItems) -> bool:
    """Report a qualified type path this file cannot confirm or confirms as a type alias.

    Only a terminal that names a type declaration of the reached inline module confirms the
    type. A same-named function, constant or static lives in the value namespace, so it is no
    type evidence; a terminal this file reaches only through a ``use`` re-export or a glob
    stays unconfirmed, because the declaration it names lives outside the spelled module.
    """
    segments = _segments(path)
    container = _container(path, segments, items) if segments else None
    if container is None:
        return True
    types = tuple(
        item for item in items.named(container, segments[-1]) if item.type in _TYPE_DECLARATIONS
    )
    return not types or any(item.type == "type_item" for item in types)


def _declared_type_names(root: Node) -> frozenset[str]:
    """Collect the names this file declares as type aliases or binds through a use rename."""
    names: set[str] = set()
    for node in walk(root):
        if node.type == "type_item":
            name = field(node, "name")
            if name is not None:
                names.add(node_text(name))
        elif node.type == "use_declaration":
            names.update(_renamed_aliases(node))
    return frozenset(names)


def _renamed_aliases(declaration: Node) -> set[str]:
    """Collect the names one use declaration renames its imported items to."""
    return {
        node_text(name)
        for alias in walk(declaration)
        if alias.type == "use_as_clause"
        for name in (field(alias, "alias"),)
        if name is not None
    }
