"""JavaScript function and module grammar interpretation."""

import posixpath

from tree_sitter import Node

from pluvy.architecture.imports import ImportResolver
from pluvy.architecture.models import Import
from pluvy.languages.import_syntax import TreeImports
from pluvy.languages.metric_syntax import GrammarMetrics
from pluvy.source import Source


class JavaScriptMetrics(GrammarMetrics):
    """Identify JS-family executable functions using their shared grammar nodes."""

    def is_function(self, node: Node) -> bool:
        return node.type in {
            "function_declaration",
            "function_expression",
            "generator_function_declaration",
            "generator_function",
            "arrow_function",
            "method_definition",
        }


class JavaScriptImports(TreeImports):
    """Interpret ES modules and literal require/import call dependencies."""


class RelativeImportResolver(ImportResolver):
    """Resolve JS-family relative specifiers with and without source extensions."""

    def names(self, dependency: Import, source: Source) -> tuple[str, ...]:
        module = dependency.module
        if not module.startswith("."):
            return (module,)
        normalized = posixpath.normpath(posixpath.join(posixpath.dirname(source.path), module))
        stem, extension = posixpath.splitext(normalized)
        if extension in {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}:
            return module, normalized, stem
        return module, normalized
