"""Java serializer identities and exact invocation output slots."""

from tree_sitter import Node

from pluvy.languages.alias_syntax import GrammarNames
from pluvy.languages.encoding_syntax import GrammarEncoding
from pluvy.languages.java.encoding_members import JavaInstanceOutputs
from pluvy.languages.java.encoding_types import JavaEncodingTypes
from pluvy.semantics.aliases import QualifiedNames
from pluvy.semantics.index import SemanticIndex


class JavaEncodingSyntax(GrammarEncoding):
    """Resolve imported serializer receivers and standard stream output slots."""

    names = GrammarNames(frozenset({"System"}))

    def qualified(self, callee: Node, names: QualifiedNames) -> str:
        qualified = names.qualified(callee)
        if qualified:
            return qualified
        receiver, member = names.index.syntax.member_parts(callee)
        if receiver is None or member is None:
            return ""
        owner = JavaEncodingTypes(names).receiver(receiver)
        return f"{owner}.{names.index.text(member)}" if owner else ""

    def instance_owner(self, callee: Node, index: SemanticIndex) -> Node | None:
        return JavaInstanceOutputs(index).owner(callee)

    def instance_member(self, callee: Node, index: SemanticIndex) -> Node | None:
        return JavaInstanceOutputs(index).member(callee)

    def invocation(self, callee: Node) -> Node | None:
        return callee if callee.type == "method_invocation" else callee.parent

    def terminal(self, callee: Node, value: Node, names: QualifiedNames) -> bool:
        name = self.qualified(callee, names).removeprefix("java.lang.")
        slot = self.argument(callee, value)
        if slot is None or slot.kind != "positional" or slot.position != 0:
            return False
        return name in {
            "System.out.print",
            "System.out.println",
            "System.err.print",
            "System.err.println",
        }
