"""TypeScript contract rule traverses once while preserving diagnostic order."""

from dataclasses import dataclass

import pytest
from tree_sitter import Node

from pluvy.analysis import context as analysis_context
from pluvy.analysis.context import TreeContext
from pluvy.languages.typescript import contract
from pluvy.languages.typescript.contract import TypeScriptContractRule
from pluvy.parsing.treesitter import field, walk
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Checkers, Policy
from pluvy.policy.type_options import NULLABLE, UNION, TypeContractOptions
from pluvy.source import Language, Source

_DECLARATIONS = frozenset({"interface_declaration", "object_type"})
_FUNCTIONS = frozenset(
    {
        "arrow_function",
        "function_declaration",
        "function_expression",
        "generator_function",
        "generator_function_declaration",
        "method_definition",
    }
)

_TS_SOURCE = (
    "interface Shape {\n"
    "  first?: string;\n"
    "  second: number | null;\n"
    "  nested: {\n"
    "    a?: string;\n"
    "    b?: number;\n"
    "    c: string;\n"
    "  };\n"
    "}\n"
    "\n"
    "const inline: { left?: string; right: number | null; other: string } = "
    '{ left: "a", right: 1, other: "b" };\n'
    "\n"
    "function outer(input: string | null): string {\n"
    "  const first = input ?? null;\n"
    "  function inner(): string {\n"
    "    const second = input ?? null;\n"
    "    const third = input ?? undefined;\n"
    "    return second + third;\n"
    "  }\n"
    "  return first + inner();\n"
    "}\n"
    "\n"
    "type Large = (Alpha | Beta) | Gamma | Delta | null | undefined;\n"
    "type Nested = Alpha | Beta | Gamma | Delta | null;\n"
    "type Paren = Alpha | (Beta | Gamma) | Delta | null;\n"
    "type Small = Alpha | Beta | null;\n"
)

_TSX_SOURCE = (
    "interface Props {\n"
    "  first?: string;\n"
    "  second?: number;\n"
    "  third: string;\n"
    "}\n"
    "\n"
    "export function View(props: Props) {\n"
    "  const first = props.first ?? null;\n"
    "  const second = props.second ?? undefined;\n"
    "  return <div>{first}{second}</div>;\n"
    "}\n"
)

_FALLBACK_MESSAGE = "2 bare nullish fallbacks exceed the null_defaults limit of 1"


@dataclass(frozen=True)
class _Fixture:
    path: str
    language: Language
    content: str
    expected_rules: frozenset[str]
    fallback_message: str | None = None


_TS_FIXTURE = _Fixture(
    "sample.ts",
    Language.TYPESCRIPT,
    _TS_SOURCE,
    frozenset({"type.nullable", "type.union"}),
    _FALLBACK_MESSAGE,
)
_TSX_FIXTURE = _Fixture(
    "sample.tsx",
    Language.TSX,
    _TSX_SOURCE,
    frozenset({"type.nullable"}),
    _FALLBACK_MESSAGE,
)
_FIXTURES = (
    pytest.param(_TS_FIXTURE, id="typescript"),
    pytest.param(_TSX_FIXTURE, id="tsx"),
)

_CONTRACT_POLICY = Policy(
    checkers=Checkers(
        type_contract=TypeContractOptions(optional_fields=1, null_defaults=1, max_members=2)
    )
)


@dataclass
class _WalkCalls:
    count: int = 0


def _context(fixture: _Fixture) -> TreeContext:
    source = Source(fixture.path, fixture.content.encode(), fixture.language)
    return tree_parser(fixture.language).parse(source, _CONTRACT_POLICY)


def _reference_field(node: Node, rule: str, message: str) -> tuple[str, int, int, str]:
    return (rule, node.start_point.row + 1, node.start_point.column + 1, message)


def _reference_declarations(
    rule: TypeScriptContractRule, domains: tuple[Node, ...], maximum: int
) -> list[tuple[str, int, int, str]]:
    findings: list[tuple[str, int, int, str]] = []
    for domain in domains:
        members = rule._nullable_members(domain)
        if len(members) > maximum:
            findings.append(
                _reference_field(
                    members[0],
                    NULLABLE,
                    f"{len(members)} optional or nullable properties exceed the "
                    f"optional_fields limit of {maximum}; keep required fields required "
                    "or split the shape into distinct contracts",
                )
            )
    return findings


def _reference_defaults(
    rule: TypeScriptContractRule, functions: tuple[Node, ...], maximum: int
) -> list[tuple[str, int, int, str]]:
    findings: list[tuple[str, int, int, str]] = []
    for function in functions:
        body = field(function, "body")
        if body is None:
            continue
        fallbacks = rule._nullish_fallbacks(body)
        if len(fallbacks) > maximum:
            findings.append(
                _reference_field(
                    fallbacks[0],
                    NULLABLE,
                    f"{len(fallbacks)} bare nullish fallbacks exceed the null_defaults "
                    f"limit of {maximum}; return a concrete value or represent absence "
                    "once at the owning boundary",
                )
            )
    return findings


def _reference_unions(
    rule: TypeScriptContractRule, unions: tuple[Node, ...], maximum: int
) -> list[tuple[str, int, int, str]]:
    findings: list[tuple[str, int, int, str]] = []
    for union in unions:
        members = tuple(
            member for member in rule._union_members(union) if not rule._is_nullish(member)
        )
        if len(members) > maximum:
            findings.append(
                _reference_field(
                    union,
                    UNION,
                    f"Union has {len(members)} non-nullish members; maximum is "
                    f"{maximum}. Model distinct shapes as discriminated alternatives",
                )
            )
    return findings


def _reference_findings(
    context: TreeContext, rule: TypeScriptContractRule
) -> tuple[tuple[str, int, int, str], ...]:
    options = context.policy.checkers.type_contract
    declarations = tuple(node for node in walk(context.root) if node.type in _DECLARATIONS)
    functions = tuple(node for node in walk(context.root) if node.type in _FUNCTIONS)
    unions = tuple(
        node
        for node in walk(context.root)
        if node.type == "union_type" and not rule._is_union_prefix(node)
    )
    findings = (
        *_reference_declarations(rule, declarations, options.optional_fields),
        *_reference_defaults(rule, functions, options.null_defaults),
        *_reference_unions(rule, unions, options.max_members),
    )
    return tuple(findings)


@pytest.mark.parametrize("fixture", _FIXTURES)
def test_contract_check_walks_tree_once(monkeypatch: pytest.MonkeyPatch, fixture: _Fixture) -> None:
    calls = _WalkCalls()

    def counted(root: Node) -> tuple[Node, ...]:
        calls.count += 1
        return tuple(walk(root))

    assert not hasattr(contract, "walk")
    monkeypatch.setattr(analysis_context, "walk", counted)
    findings = TypeScriptContractRule().check(_context(fixture))
    assert calls.count == 1
    assert findings
    assert {finding.rule for finding in findings} == fixture.expected_rules


@pytest.mark.parametrize("fixture", _FIXTURES)
def test_contract_findings_match_head_three_pass_reference(fixture: _Fixture) -> None:
    rule = TypeScriptContractRule()
    context = _context(fixture)
    actual = tuple(
        (finding.rule, finding.line, finding.column, finding.message)
        for finding in rule.check(context)
    )
    assert actual == _reference_findings(context, rule)
    assert {finding[0] for finding in actual} == fixture.expected_rules
    if fixture.fallback_message is not None:
        fallback_findings = [
            finding
            for finding in actual
            if finding[0] == NULLABLE and "bare nullish fallbacks" in finding[3]
        ]
        assert len(fallback_findings) == 1
        assert fixture.fallback_message in fallback_findings[0][3]
