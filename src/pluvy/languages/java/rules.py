"""Java concrete-type and suppression policy."""

from __future__ import annotations

from dataclasses import dataclass

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.analysis.requirements import RuleRequirements
from pluvy.diagnostics import Finding
from pluvy.external_semantics.selection import LanguageExternalSemantics
from pluvy.external_semantics.views import IndexedAnnotationSuppression
from pluvy.languages.comments import GrammarComments
from pluvy.languages.java.annotation_resolution import JavaAnnotationResolution
from pluvy.languages.java.type_syntax import JavaTypeChecks
from pluvy.languages.type_checks import TypeMarkers
from pluvy.parsing.treesitter import walk
from pluvy.policy.type_options import ASSERTION
from pluvy.semantics.encoding import EncodingRule
from pluvy.semantics.encoding_options import BROAD_TYPE
from pluvy.source import Language

_ANNOTATIONS = frozenset({"annotation", "marker_annotation"})


@dataclass(frozen=True)
class JavaTypeRule:
    """Reject root-object erasure, unbounded wildcards and reference assertions."""

    encoding: EncodingRule
    name: str = "builtin.types.java"
    api_version: int = 2
    requirements: RuleRequirements = RuleRequirements(semantic_evidence=True)
    rule_ids: tuple[str, ...] = (BROAD_TYPE.name, ASSERTION.name)

    def check(self, context: TreeContext) -> tuple[Finding, ...]:
        return (*TypeMarkers(context).check(JavaTypeChecks(context)), *self.encoding.check(context))


class JavaSuppressions(GrammarComments):
    """Recognize Java checker annotations and comment directives."""

    def comments(self, root: Node) -> tuple[Node, ...]:
        return tuple(node for node in walk(root) if node.type in {"line_comment", "block_comment"})

    def disabled_types(self, context: TreeContext) -> tuple[Node, ...]:
        resolver = _AnnotationSuppressionResolver.for_context(context)
        matches: dict[int, Node] = {}
        for node in context.nodes:
            if node.type in _ANNOTATIONS and resolver.suppresses(node):
                matches.setdefault(node.id, node)
        return tuple(matches.values())


@dataclass(frozen=True)
class _AnnotationSuppressionResolver:
    """Match core and declared Java annotation suppressions for one context."""

    context: TreeContext
    view: LanguageExternalSemantics | None
    resolution: JavaAnnotationResolution

    @classmethod
    def for_context(cls, context: TreeContext) -> _AnnotationSuppressionResolver:
        semantics = context.external_semantics
        view = semantics.for_language(Language.JAVA) if semantics is not None else None
        return cls(context, view, JavaAnnotationResolution.for_context(context))

    def suppresses(self, annotation: Node) -> bool:
        spelled = self.resolution.spelled(annotation)
        if not spelled:
            return False
        simple = self.resolution.simple(annotation)
        core = simple == "SuppressWarnings"
        view = self.view
        if view is None:
            return core
        declarations = self._matches(view, annotation, spelled, simple)
        for declaration in declarations:
            key = declaration.key
            if key is not None:
                self.context.record_external_semantic_match(key)
        return core or bool(declarations)

    def _matches(
        self,
        view: LanguageExternalSemantics,
        annotation: Node,
        spelled: str,
        simple: str,
    ) -> tuple[IndexedAnnotationSuppression, ...]:
        matches: list[IndexedAnnotationSuppression] = []
        named = view.annotation_suppression_names.get(simple)
        if named is not None:
            matches.append(named)
        direct = view.annotation_suppressions.get(spelled)
        if direct is not None:
            matches.append(direct)
            return tuple(matches)
        if spelled == simple:
            matches.extend(self._resolved_matches(view, annotation))
        return tuple(matches)

    def _resolved_matches(
        self,
        view: LanguageExternalSemantics,
        annotation: Node,
    ) -> tuple[IndexedAnnotationSuppression, ...]:
        return tuple(
            indexed
            for qualified, indexed in view.annotation_suppressions.items()
            if self.resolution.proves(annotation, qualified)
        )
