"""Aggregate configured third-party module declarations satisfied by session imports."""

from dataclasses import replace

from pluvy.policy.models import Policy
from pluvy.semantics.index import SemanticIndex


class ConfiguredModuleUsage:
    """Record configured module declarations satisfied by a session's indexed imports."""

    def __init__(self, policy: Policy) -> None:
        self._policy = policy
        self._matched: set[str] = set()

    def collect(self, indexes: list[SemanticIndex]) -> None:
        """Record each declared module that a language classifies as configured."""
        for module in self._policy.third_party_modules:
            if module in self._matched:
                continue
            narrowed = self._narrowed_policy(module)
            if any(self._index_matches(narrowed, index) for index in indexes):
                self._matched.add(module)

    def matched_modules(self) -> frozenset[str]:
        """Return the declared module specifiers satisfied by session imports."""
        return frozenset(self._matched)

    def _narrowed_policy(self, module: str) -> Policy:
        """Isolate one declared module so each language classifies its own imports."""
        return Policy(
            version=self._policy.version,
            include=self._policy.include,
            exclude=self._policy.exclude,
            third_party_modules=(module,),
            checkers=self._policy.checkers,
        )

    def _index_matches(self, narrowed: Policy, index: SemanticIndex) -> bool:
        context = replace(index.context, policy=narrowed)
        return any(
            index.syntax.configured_import(entry, context) for entry in index.import_entries()
        )
