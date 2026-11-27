"""Rust identity, discovery and tree-sitter grammar."""

from dataclasses import dataclass, field

import tree_sitter_rust
from tree_sitter import Language as Grammar

from pluvy.parsing.treesitter import TreeParser
from pluvy.source import Language, LanguageDefinition


@dataclass(frozen=True)
class RustLanguage:
    """Own Rust parsing independently of application rule composition."""

    definition: LanguageDefinition = LanguageDefinition(Language.RUST, (".rs",))
    parser: TreeParser = field(
        default_factory=lambda: TreeParser(Grammar(tree_sitter_rust.language()))
    )
