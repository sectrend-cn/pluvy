"""Symbol read recording keeps each read node once in first-seen order."""

import tree_sitter_python
from tree_sitter import Language, Parser

from pluvy.parsing.treesitter import walk
from pluvy.semantics.model import Symbol


def test_record_read_deduplicates_repeated_resolution_in_order() -> None:
    tree = Parser(Language(tree_sitter_python.language())).parse(b"value = 1\nuse(value, value)\n")
    names = [node for node in walk(tree.root_node) if node.type == "identifier"]
    declaration, _, first, second = names
    symbol = Symbol("value", declaration, "variable", 0)

    for node in (first, second, first, second):
        symbol.record_read(node)

    assert [node.start_point for node in symbol.reads] == [(1, 4), (1, 11)]
