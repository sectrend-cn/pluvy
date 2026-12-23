"""Rust concrete-type and suppression policy."""

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.analysis.requirements import RuleRequirements
from pluvy.diagnostics import Finding
from pluvy.languages.comments import GrammarComments
from pluvy.languages.rust.attributes import (
    _attribute_items,
    _attribute_path,
    _conditional_attributes,
)
from pluvy.languages.rust.imports import COMMENTS
from pluvy.languages.rust.paths import RustPathNames
from pluvy.languages.rust.type_syntax import RustTypeChecks
from pluvy.languages.type_checks import TypeMarkers
from pluvy.parsing.treesitter import walk
from pluvy.policy.type_options import ASSERTION
from pluvy.semantics.aliases import QualifiedNames
from pluvy.semantics.encoding import EncodingRule
from pluvy.semantics.encoding_options import BROAD_TYPE

_SUPPRESSING = frozenset({"allow", "expect"})


@dataclass(frozen=True)
class RustTypeRule:
    """Reject type erasure, pointer casts and transmutation."""

    encoding: EncodingRule
    name: str = "builtin.types.rust"
    api_version: int = 2
    requirements: RuleRequirements = RuleRequirements(semantic_evidence=True)
    rule_ids: tuple[str, ...] = (BROAD_TYPE.name, ASSERTION.name)

    def check(self, context: TreeContext) -> tuple[Finding, ...]:
        names = QualifiedNames(context.require_index(), RustPathNames())
        return (
            *TypeMarkers(context).check(RustTypeChecks(context, names)),
            *self.encoding.check(context),
        )


class RustSuppressions(GrammarComments):
    """Recognize Rust lint suppression attributes and foreign comment directives."""

    def comments(self, root: Node) -> tuple[Node, ...]:
        return tuple(node for node in walk(root) if node.type in COMMENTS)

    def disabled_types(self, context: TreeContext) -> tuple[Node, ...]:
        return tuple(item for item in _attribute_items(context.nodes) if _suppresses(item))


def _suppresses(item: Node) -> bool:
    path = _attribute_path(item)
    if path in _SUPPRESSING:
        return True
    return path == "cfg_attr" and bool(_SUPPRESSING.intersection(_conditional_attributes(item)))
