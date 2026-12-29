"""Shared diagnostic suppression and prohibition of unsupported directives."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.analysis.requirements import RuleRequirements
from pluvy.diagnostics import Finding
from pluvy.external_semantics.declarations import CommentSuppression
from pluvy.external_semantics.selection import (
    ExternalSemantics,
    ExternalSemanticUsage,
    IndexedDeclaration,
    LanguageExternalSemantics,
)
from pluvy.parsing.treesitter import spelling
from pluvy.policy.type_options import SUPPRESSION

_LANGUAGE_SUPPRESSION = re.compile(
    r"(?<!\w)(?:type:\s*ignore|@ts-ignore|@ts-nocheck|@ts-expect-error)\b"
)

_DIRECTIVE = re.compile(r"pluvy:\s+ignore-next-line\s+(\S+)\s+--\s+(\S[^\r\n]*)")

_IGNORE_CASE_TRANSLATION = str.maketrans(
    {
        **{chr(code): chr(code + 32) for code in range(ord("A"), ord("Z") + 1)},
        "\u0130": "i",
        "\u0131": "i",
        "\u017f": "s",
        "\u212a": "k",
    }
)


@dataclass(frozen=True)
class _CommentMarker:
    """Match one declaration-owned literal comment marker without dynamic regexes."""

    segments: tuple[str, ...]
    suffixes: tuple[str, ...]
    case_sensitive: bool

    @classmethod
    def from_declaration(cls, declaration: CommentSuppression) -> _CommentMarker:
        """Precompute literal segments, case folding and longest-first suffixes."""
        marker = declaration.marker
        segments: tuple[str, ...] = (
            tuple(part.strip() for part in marker.split(":"))
            if declaration.whitespace == "around_colon"
            else (marker,)
        )
        suffixes = tuple(sorted(declaration.suffixes, key=len, reverse=True))
        if not declaration.case_sensitive:
            segments = tuple(segment.translate(_IGNORE_CASE_TRANSLATION) for segment in segments)
            suffixes = tuple(suffix.translate(_IGNORE_CASE_TRANSLATION) for suffix in suffixes)
        return cls(segments, suffixes, declaration.case_sensitive)

    def matches(self, text: str) -> bool:
        """Report whether any boundary-delimited occurrence appears in text."""
        haystack = text if self.case_sensitive else text.translate(_IGNORE_CASE_TRANSLATION)
        first = self.segments[0]
        start = haystack.find(first)
        while start >= 0:
            if self._boundary_before(haystack, start):
                end = self._match_segments(haystack, start)
                if end is not None and self._ends_marker(haystack, end):
                    return True
            start = haystack.find(first, start + 1)
        return False

    def _match_segments(self, text: str, start: int) -> int | None:
        position = start + len(self.segments[0])
        for segment in self.segments[1:]:
            position = self._skip_whitespace(text, position)
            if position >= len(text) or text[position] != ":":
                return None
            position = self._skip_whitespace(text, position + 1)
            if not text.startswith(segment, position):
                return None
            position += len(segment)
        return position

    def _skip_whitespace(self, text: str, position: int) -> int:
        while position < len(text) and text[position].isspace():
            position += 1
        return position

    def _ends_marker(self, text: str, position: int) -> bool:
        for suffix in self.suffixes:
            suffix_end = position + len(suffix)
            if text.startswith(suffix, position) and self._boundary_after(text, suffix_end):
                return True
        return self._boundary_after(text, position)

    def _boundary_before(self, text: str, start: int) -> bool:
        return start == 0 or not self._is_word(text[start - 1])

    def _boundary_after(self, text: str, position: int) -> bool:
        left = self._is_word(text[position - 1])
        right = position < len(text) and self._is_word(text[position])
        return left != right

    @staticmethod
    def _is_word(character: str) -> bool:
        return character.isalnum() or character == "_"


type _IndexedCommentMarker = tuple[IndexedDeclaration[CommentSuppression], _CommentMarker]


class DirectiveSyntax(Protocol):
    """Expose candidate comment nodes and standalone line-comment contents."""

    def candidates(self, context: TreeContext) -> tuple[Node, ...]: ...
    def directive_text(self, node: Node, context: TreeContext) -> str | None: ...


@dataclass(frozen=True)
class SuppressionEvidence:
    """Bind candidate directive nodes to one syntax and source context snapshot."""

    syntax: DirectiveSyntax
    candidates: tuple[Node, ...]

    @classmethod
    def prepare(cls, syntax: DirectiveSyntax, context: TreeContext) -> SuppressionEvidence:
        return cls(syntax, syntax.candidates(context))


def _directive_candidates(syntax: DirectiveSyntax, context: TreeContext) -> tuple[Node, ...]:
    """Reuse prepared candidates only when they belong to this exact syntax instance."""
    evidence = context.suppression_evidence
    if evidence is not None and evidence.syntax is syntax:
        return evidence.candidates
    return syntax.candidates(context)


@dataclass(frozen=True)
class LineSuppression:
    """Retain the exact diagnostic selector and its human approval record."""

    path: str
    line: int
    column: int
    rule: str
    reason: str

    @property
    def target_line(self) -> int:
        return self.line + 1

    def matches(self, finding: Finding) -> bool:
        return (finding.path, finding.line, finding.rule) == (
            self.path,
            self.target_line,
            self.rule,
        )

    def unused(self) -> Finding:
        return Finding(
            path=self.path,
            line=self.line,
            column=self.column,
            rule=SUPPRESSION.name,
            message=f"Unused pluvy directive: no {self.rule} finding on the next line "
            f"for reason {self.reason!r}",
        )


@dataclass(frozen=True)
class ParsedSuppressions:
    """Filter exact diagnostics and validate usage within the selected audit scope."""

    directives: tuple[LineSuppression, ...] = ()
    errors: tuple[Finding, ...] = ()

    def target_lines(self, touched: frozenset[int]) -> frozenset[int]:
        return frozenset(
            directive.target_line for directive in self.directives if directive.line in touched
        ) | frozenset(error.line + 1 for error in self.errors if error.line in touched)

    def apply(
        self, findings: tuple[Finding, ...], lines: frozenset[int] | None
    ) -> tuple[Finding, ...]:
        active = tuple(
            directive
            for directive in self.directives
            if lines is None or directive.target_line in lines
        )
        unused = tuple(
            directive.unused()
            for directive in active
            if not any(directive.matches(finding) for finding in findings)
        )
        remaining = tuple(
            finding
            for finding in findings
            if not any(directive.matches(finding) for directive in active)
        )
        return remaining + self._selected_errors(lines) + unused

    def _selected_errors(self, lines: frozenset[int] | None) -> tuple[Finding, ...]:
        return tuple(
            error
            for error in self.errors
            if lines is None or error.line in lines or error.line + 1 in lines
        )


@dataclass(frozen=True)
class CommentSuppressions:
    """Validate parser-owned directives against composed diagnostic identities."""

    syntax: DirectiveSyntax
    rule_ids: tuple[str, ...]

    def parse(self, context: TreeContext) -> ParsedSuppressions:
        directives: list[LineSuppression] = []
        errors: list[Finding] = []
        for node in _directive_candidates(self.syntax, context):
            text = self.syntax.directive_text(node, context)
            match = _DIRECTIVE.fullmatch(text) if text is not None else None
            if match is None or match[1] not in self.rule_ids or match[1] == SUPPRESSION.name:
                errors.append(self._invalid(node, context))
            else:
                directives.append(
                    LineSuppression(
                        context.source.path,
                        node.start_point.row + 1,
                        node.start_point.column + 1,
                        match[1],
                        match[2].strip(),
                    )
                )
        return ParsedSuppressions(tuple(directives), tuple(errors))

    def _invalid(self, node: Node, context: TreeContext) -> Finding:
        return Finding(
            path=context.source.path,
            line=node.start_point.row + 1,
            column=node.start_point.column + 1,
            rule=SUPPRESSION.name,
            message="Invalid pluvy directive: require a standalone ignore-next-line "
            "comment, one registered rule other than type.suppression, and -- reason",
        )


class SuppressionSyntax(Protocol):
    """Supply comment tokens and exceptional type-check-disabling syntax."""

    @property
    def requirements(self) -> RuleRequirements: ...

    def comments(self, root: Node) -> tuple[Node, ...]: ...
    def disabled_types(self, context: TreeContext) -> tuple[Node, ...]: ...


@dataclass(frozen=True)
class SuppressionRule:
    """Own comment suppression detection across tree-backed languages."""

    syntax: SuppressionSyntax
    name: str = "builtin.suppressions"
    api_version: int = 2
    rule_ids: tuple[str, ...] = (SUPPRESSION.name,)
    directives: DirectiveSyntax | None = None

    @property
    def requirements(self) -> RuleRequirements:
        return self.syntax.requirements

    def check(self, context: TreeContext) -> tuple[Finding, ...]:
        view = self._prepare_semantics(context)
        comments = self.syntax.comments(context.root)
        candidates = (
            _directive_candidates(self.directives, context) if self.directives is not None else ()
        )
        return self._comment_findings(context, comments, candidates, view) + (
            self._disabled_type_findings(context, comments, view)
        )

    def _prepare_semantics(self, context: TreeContext) -> LanguageExternalSemantics:
        semantics = context.external_semantics
        if semantics is None:
            semantics = ExternalSemantics.from_policy(context.policy)
            context.external_semantics = semantics
        if context.external_semantic_usage is None:
            context.external_semantic_usage = ExternalSemanticUsage()
        return semantics.for_language(context.source.language)

    def _comment_findings(
        self,
        context: TreeContext,
        comments: tuple[Node, ...],
        candidates: tuple[Node, ...],
        view: LanguageExternalSemantics,
    ) -> tuple[Finding, ...]:
        markers = self._markers(view.comment_suppressions)
        findings: list[Finding] = []
        for node in comments:
            if node in candidates:
                continue
            text = spelling(node, context.source)
            external = self._match_markers(context, text, markers)
            if external or _LANGUAGE_SUPPRESSION.search(text) is not None:
                findings.append(
                    self._finding(
                        context,
                        node,
                        "Fix the contract; do not suppress a checker diagnostic",
                    )
                )
        return tuple(findings)

    def _disabled_type_findings(
        self,
        context: TreeContext,
        comments: tuple[Node, ...],
        view: LanguageExternalSemantics,
    ) -> tuple[Finding, ...]:
        markers = self._markers(view.disabled_type_comment_suppressions)
        matched_comments = tuple(
            node
            for node in comments
            if self._match_markers(context, spelling(node, context.source), markers)
        )
        nodes: dict[int, Node] = {}
        for node in (*self.syntax.disabled_types(context), *matched_comments):
            nodes.setdefault(node.id, node)
        return tuple(
            self._finding(context, node, "Do not disable type checking")
            for node in nodes.values()
            if not self.requirements.semantic_evidence
            or not context.require_boundary().contains(node)
        )

    @staticmethod
    def _markers(
        declarations: tuple[IndexedDeclaration[CommentSuppression], ...],
    ) -> tuple[_IndexedCommentMarker, ...]:
        return tuple(
            (indexed, _CommentMarker.from_declaration(indexed.declaration))
            for indexed in declarations
        )

    def _match_markers(
        self,
        context: TreeContext,
        text: str,
        markers: tuple[_IndexedCommentMarker, ...],
    ) -> bool:
        matched = False
        for indexed, marker in markers:
            if not marker.matches(text):
                continue
            matched = True
            if indexed.key is not None:
                context.record_external_semantic_match(indexed.key)
        return matched

    def _finding(self, context: TreeContext, node: Node, message: str) -> Finding:
        return Finding(
            path=context.source.path,
            line=node.start_point.row + 1,
            column=node.start_point.column + 1,
            rule=SUPPRESSION.name,
            message=message,
        )
