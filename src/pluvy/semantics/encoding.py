"""Language-independent serialization checks using aliases and output-flow evidence."""

from dataclasses import dataclass, replace
from typing import Literal, Protocol

from tree_sitter import Node

from pluvy.analysis.context import TreeContext
from pluvy.analysis.requirements import RuleRequirements
from pluvy.diagnostics import Finding
from pluvy.external_semantics.selection import DeclarationKey, LanguageExternalSemantics
from pluvy.semantics.aliases import NameSyntax, QualifiedNames
from pluvy.semantics.boundaries import BoundaryEvidence
from pluvy.semantics.encoding_members import InstanceOutputs
from pluvy.semantics.encoding_options import BROAD_TYPE, EncodingOptions
from pluvy.semantics.flow import Destination, ValueFlow
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import ParameterSlot


class EncodingSyntax(Protocol):
    """Keep serializer identities, call syntax and terminal APIs with their grammar."""

    @property
    def names(self) -> NameSyntax: ...
    def instance_owner(self, callee: Node, index: SemanticIndex) -> Node | None: ...
    def instance_member(self, callee: Node, index: SemanticIndex) -> Node | None: ...
    def qualified(self, callee: Node, names: QualifiedNames) -> str: ...
    def result_binding(self, node: Node, names: QualifiedNames) -> Node | None: ...
    def payload_result(self, node: Node, names: QualifiedNames) -> Node | None: ...
    def single_result(self, name: str) -> bool: ...
    def encoder(self, name: str, callee: Node) -> bool: ...
    def member_encoder(self, member: str) -> bool: ...
    def decoder(self, name: str) -> bool: ...
    def consumer(self, node: Node, index: SemanticIndex) -> Node | None: ...
    def terminal(self, callee: Node, value: Node, names: QualifiedNames) -> bool: ...
    def argument(self, callee: Node, value: Node) -> ParameterSlot | None: ...


@dataclass(frozen=True)
class EncodingDestinations:
    """Reject reconstruction before considering external or terminal output evidence."""

    names: QualifiedNames
    boundary: BoundaryEvidence
    syntax: EncodingSyntax
    options: EncodingOptions
    semantics: LanguageExternalSemantics
    context: TreeContext

    def classify(self, node: Node) -> Destination:
        callee = self.syntax.consumer(node, self.names.index)
        if callee is None:
            return self.boundary.classify(node)
        name = self.syntax.qualified(callee, self.names)
        if self._decoder(name):
            return "reject"
        if self.syntax.terminal(callee, node, self.names) or self._configured(callee, node):
            return "permit"
        return self.boundary.classify(node)

    def _decoder(self, name: str) -> bool:
        entry = self.semantics.decoder_apis.get(name)
        if entry is not None:
            if entry.key is not None:
                self.context.record_external_semantic_match(entry.key)
            return True
        return self.syntax.decoder(name) or name in self.options.decoders

    def _configured(self, callee: Node, value: Node) -> bool:
        name = self.syntax.qualified(callee, self.names)
        slot = self.syntax.argument(callee, value)
        if slot is None:
            return False
        if slot.kind == "positional" and self.options.instance_outputs:
            owner = self.syntax.instance_owner(callee, self.names.index)
            if InstanceOutputs(self.names.index, self.options.instance_outputs).permits(
                owner, self.syntax.instance_member(callee, self.names.index), slot.position
            ):
                return True
        return any(
            output.call == name
            and (
                slot.kind == "positional"
                and slot.position in output.arguments
                or slot.kind == "keyword"
                and slot.name in output.keywords
            )
            for output in self.options.outputs
        )


@dataclass(frozen=True)
class _CallIdentity:
    """Bind one invocation node to the names used for recognition and messages."""

    node: Node
    callee: Node
    name: str
    member: str


@dataclass(frozen=True)
class _EncoderHit:
    """Resolve one recognized encoder to its message identity and flow shape."""

    display: str
    member_level: bool = False
    result_shape: Literal["single", "payload_error"] = "single"
    keys: tuple[DeclarationKey, ...] = ()


@dataclass(frozen=True)
class EncodingRule:
    """Own serialization erasure policy for any supplied grammar capability."""

    syntax: EncodingSyntax
    name: str = "builtin.encoding"
    api_version: int = 2
    requirements: RuleRequirements = RuleRequirements(semantic_evidence=True)
    rule_ids: tuple[str, ...] = BROAD_TYPE.rule_ids

    def check(self, context: TreeContext) -> tuple[Finding, ...]:
        boundary = context.require_boundary()
        index = boundary.index
        names = QualifiedNames(index, self.syntax.names)
        options = context.policy.checkers.type_broad.encoding
        semantics = context.require_external_semantics().for_language(context.source.language)
        destinations = EncodingDestinations(
            names, boundary, self.syntax, options, semantics, context
        )
        outputs = ValueFlow(index, destinations)
        findings: list[Finding] = []
        for node in context.nodes:
            callee = index.syntax.call(node)
            if callee is None:
                continue
            identity = _CallIdentity(
                node=node,
                callee=callee,
                name=self.syntax.qualified(callee, names),
                member=self._member(callee, index),
            )
            hit = self._hit(identity, index, options, semantics)
            if hit is None:
                continue
            for key in hit.keys:
                context.record_external_semantic_match(key)
            if self._permitted(node, identity.name, hit, names, outputs):
                continue
            findings.append(
                Finding(
                    path=context.source.path,
                    line=node.start_point.row + 1,
                    column=node.start_point.column + 1,
                    rule=BROAD_TYPE.name,
                    message=(
                        f"Preserve concrete values internally; {hit.display} erases their contract"
                    ),
                )
            )
        return tuple(findings)

    def _hit(
        self,
        identity: _CallIdentity,
        index: SemanticIndex,
        options: EncodingOptions,
        semantics: LanguageExternalSemantics,
    ) -> _EncoderHit | None:
        named = self._named_hit(identity, index, options, semantics)
        member = self._member_hit(identity, options, semantics)
        if named is not None:
            keys = (*named.keys, *(member.keys if member is not None else ()))
            return replace(named, keys=keys)
        return member

    def _named_hit(
        self,
        identity: _CallIdentity,
        index: SemanticIndex,
        options: EncodingOptions,
        semantics: LanguageExternalSemantics,
    ) -> _EncoderHit | None:
        entry = semantics.encoder_apis.get(identity.name)
        if entry is not None and self._argument_count_matches(
            entry.declaration.argument_count, identity.node, index
        ):
            keys = (entry.key,) if entry.key is not None else ()
            return _EncoderHit(
                display=identity.name,
                result_shape=entry.declaration.result_shape,
                keys=keys,
            )
        if self.syntax.encoder(identity.name, identity.callee):
            return _EncoderHit(display=identity.name)
        if options.encodes(identity.name, ""):
            return _EncoderHit(display=identity.name)
        return None

    def _member_hit(
        self,
        identity: _CallIdentity,
        options: EncodingOptions,
        semantics: LanguageExternalSemantics,
    ) -> _EncoderHit | None:
        entry = semantics.member_encoders.get(identity.member)
        display = identity.name or identity.member
        if entry is not None:
            keys = (entry.key,) if entry.key is not None else ()
            return _EncoderHit(display=display, member_level=True, keys=keys)
        if not identity.member:
            return None
        if options.encodes("", identity.member):
            return _EncoderHit(display=display, member_level=True)
        if self.syntax.member_encoder(identity.member):
            return _EncoderHit(display=display, member_level=True)
        return None

    def _argument_count_matches(
        self, expected: int | None, node: Node, index: SemanticIndex
    ) -> bool:
        if expected is None:
            return True
        arguments = index.syntax.arguments(node)
        return sum(1 for argument in arguments if not argument.is_extra) == expected

    def _member(self, callee: Node, index: SemanticIndex) -> str:
        member = index.syntax.member_parts(callee)[1]
        return index.text(member) if member is not None else ""

    def _permitted(
        self,
        node: Node,
        name: str,
        hit: _EncoderHit,
        names: QualifiedNames,
        outputs: ValueFlow,
    ) -> bool:
        if hit.member_level:
            return outputs.permitted(node)
        if hit.result_shape == "payload_error":
            target = self.syntax.payload_result(node, names)
            if target is None:
                return False
            return outputs.binding_permitted(target, node)
        target = self.syntax.result_binding(node, names)
        if target is not None:
            return outputs.binding_permitted(target, node)
        return self.syntax.single_result(name) and outputs.permitted(node)
