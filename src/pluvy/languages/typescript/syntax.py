"""TypeScript import-equals declarations extend JavaScript module syntax."""

from pluvy.languages.javascript.syntax import JavaScriptImports


class TypeScriptImports(JavaScriptImports):
    """Recognize TypeScript import-require clauses alongside ES modules."""
