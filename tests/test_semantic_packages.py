"""Package peer aggregation excludes self and preserves later-peer precedence."""

import pytest

from pluvy.languages.go.semantic_syntax import GoSemanticSyntax
from pluvy.languages.java.semantic_syntax import JavaSemanticSyntax
from pluvy.languages.typescript.semantic_syntax import TypeScriptSemanticSyntax
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex
from pluvy.semantics.model import SemanticSyntax, Symbol
from pluvy.semantics.packages import PackageSymbols
from pluvy.semantics.project import ProjectUsage
from pluvy.source import Language, Source


def _indexes(
    files: tuple[tuple[str, str], ...], language: Language, syntax: SemanticSyntax
) -> tuple[SemanticIndex, ...]:
    parser = tree_parser(language)
    policy = Policy()
    return tuple(
        SemanticIndex(
            parser.parse(Source(path, code.encode(), language), policy),
            syntax,
        )
        for path, code in files
    )


def _root_symbol(index: SemanticIndex, name: str) -> Symbol:
    return index.scopes[0].symbols[name]


def test_package_symbols_exclude_self_and_later_peers_win() -> None:
    first = (
        "package sample\n\nfunc Shared() int { return 1 }\n\nfunc OnlyFirst() int { return 1 }\n"
    )
    second = "package sample\n\nfunc Shared() int { return 2 }\n"
    third = "package sample\n\nfunc Shared() int { return 3 }\n"
    indexes = _indexes(
        (("a.go", first), ("b.go", second), ("c.go", third)),
        Language.GO,
        GoSemanticSyntax(),
    )
    a, b, c = indexes
    packages = PackageSymbols(indexes)
    assert packages.interop_group(a) == ""
    assert packages.symbol(a, "OnlyFirst") is None
    assert packages.symbol(a, "Shared") is _root_symbol(c, "Shared")
    assert packages.symbol(b, "Shared") is _root_symbol(c, "Shared")
    assert packages.symbol(c, "Shared") is _root_symbol(b, "Shared")
    assert packages.symbol(b, "OnlyFirst") is _root_symbol(a, "OnlyFirst")
    assert packages.symbol(c, "OnlyFirst") is _root_symbol(a, "OnlyFirst")


def test_package_class_scope_returns_peer_scope_object() -> None:
    package = "package sample\n\n"
    indexes = _indexes(
        (
            ("a.go", package),
            ("b.go", package + "type Thing struct{}\n"),
            ("c.go", package),
        ),
        Language.GO,
        GoSemanticSyntax(),
    )
    a, b, c = indexes
    packages = PackageSymbols(indexes)
    thing = b.scopes[b.classes["Thing"]]
    assert packages.class_scope(b, "Thing") is None
    assert packages.class_scope(a, "Thing") is thing
    assert packages.class_scope(c, "Thing") is thing


@pytest.mark.parametrize("local_class", [False, True])
def test_package_class_outranks_imported_and_local_outranks_package(local_class: bool) -> None:
    consumer = (
        "package p;\nimport q.Base;\npublic class Child extends Base {}\n"
        if not local_class
        else "package p;\nimport q.Base;\npublic class Child extends Base {}\nclass Base {}\n"
    )
    indexes = _indexes(
        (
            ("p/peer.java", "package p;\npublic class Base {}\n"),
            ("lib/Base.java", "package q;\npublic class Base {}\n"),
            ("p/consumer.java", consumer),
        ),
        Language.JAVA,
        JavaSemanticSyntax(),
    )
    peer, imported, child = indexes
    ProjectUsage(indexes).prepare()
    peer_base = peer.scopes[peer.classes["Base"]]
    imported_base = imported.scopes[imported.classes["Base"]]
    assert child.imported_classes["Base"] is imported_base
    assert child.package_class_scope("Base") is peer_base
    expected = child.scopes[child.classes["Base"]] if local_class else peer_base
    assert expected is not imported_base
    assert child.class_scope("Base") is expected


def test_packages_without_a_shared_key_have_no_peer_candidates() -> None:
    java = _indexes(
        (
            ("pkg/a.java", "public class Shared {}\n"),
            ("pkg/b.java", "public class Shared {}\n"),
        ),
        Language.JAVA,
        JavaSemanticSyntax(),
    )
    java_packages = PackageSymbols(java)
    for index in java:
        assert java_packages.symbol(index, "Shared") is None
        assert java_packages.class_scope(index, "Shared") is None
    typescript = _indexes(
        (
            ("src/a.ts", "export class Shared {}\n"),
            ("src/b.ts", "export class Shared {}\n"),
        ),
        Language.TYPESCRIPT,
        TypeScriptSemanticSyntax(),
    )
    typescript_packages = PackageSymbols(typescript)
    for index in typescript:
        assert typescript_packages.symbol(index, "Shared") is None
        assert typescript_packages.class_scope(index, "Shared") is None
