"""Single authoritative checker switch resolution for one policy."""

from dataclasses import dataclass

from pluvy.policy.models import Policy
from pluvy.policy.paths import matches
from pluvy.source import Language, Source

_MINIMAL_CHECKERS = frozenset(
    {
        "architecture.import",
        "architecture.object_model",
        "architecture.owner",
        "architecture.structure",
        "imports.wildcard",
    }
)


@dataclass(frozen=True)
class _Layer:
    """One ordered switch block and the scopes it applies to."""

    enabled: tuple[tuple[str, bool], ...]
    languages: frozenset[str] = frozenset()
    paths: tuple[str, ...] = ()

    def applies(self, path: str | None, language: str | None) -> bool:
        """Report whether this block matches a known scope; unknown scopes never match."""
        if self.paths and (path is None or not matches(path, self.paths)):
            return False
        if self.languages and (language is None or language not in self.languages):
            return False
        return True

    def reachable(self, language: str | None) -> tuple[tuple[str, bool], ...]:
        """Report the switches trusted when this block's path scope cannot be evaluated.

        A block whose language filter excludes the known language never applies.
        Otherwise an unevaluated path filter may match any file, so only the
        block's enabling switches count and its disables are ignored.
        """
        if self.languages and language is not None and language not in self.languages:
            return ()
        if self.paths or (self.languages and language is None):
            return tuple((name, switched_on) for name, switched_on in self.enabled if switched_on)
        return self.enabled


class CheckerSelection:
    """Resolve enabled rules once from preset, explicit switches and overrides.

    Lower to higher precedence: the ``preset`` baseline, an explicit
    ``enabled`` switch on a checker, then every override in written order.
    Overrides only flip switches; they never carry thresholds. The selection
    keeps its ``policy`` so the owning run-level checks read the same contract
    the switches were resolved from.
    """

    def __init__(self, policy: Policy) -> None:
        self.policy = policy
        self._rules = {
            state.definition.name: state.definition.rule_ids
            for state in policy.checkers.checker_states()
        }
        self._layers = self._resolve_layers(policy)

    def disabled_for(self, source: Source) -> frozenset[str]:
        """Report rules disabled for the full path and language of one source."""
        return self._resolve(source.path, str(source.language))

    def disabled_for_path(self, path: str) -> frozenset[str]:
        """Report rules disabled for a path whose language is unknown."""
        return self._resolve(path, None)

    def disabled_for_language(self, language: Language) -> frozenset[str]:
        """Report rules disabled for a language whose paths are unknown."""
        return self._resolve(None, str(language))

    def disabled_everywhere(self) -> frozenset[str]:
        """Report rules disabled without relying on any path or language."""
        return self._resolve(None, None)

    def optimistic_disabled(self) -> frozenset[str]:
        """Report rules no scope could enable when neither path nor language is known."""
        return self._reachable(None)

    def optimistic_disabled_for_language(self, language: Language) -> frozenset[str]:
        """Report rules disabled for a language whose paths cannot be evaluated yet."""
        return self._reachable(str(language))

    def disabled_checkers(
        self,
        sources: tuple[Source, ...] = (),
        reported: frozenset[str] = frozenset(),
    ) -> frozenset[str]:
        """Report checkers disabled everywhere, on every audited source, and silent.

        A checker that produced any of the ``reported`` rule ids in this run is
        enabled in the scope that actually ran, so disclosing it as disabled
        would contradict the report's own findings.
        """
        scopes = (self.disabled_everywhere(), *(self.disabled_for(source) for source in sources))
        return frozenset(
            name
            for name, rules in self._rules.items()
            if not reported.intersection(rules)
            and all(all(rule in scope for rule in rules) for scope in scopes)
        )

    def _resolve(self, path: str | None, language: str | None) -> frozenset[str]:
        enabled = dict(self._layers[0].enabled)
        for layer in self._layers[1:]:
            if layer.applies(path, language):
                enabled.update(layer.enabled)
        return self._disabled_rules(enabled)

    def _reachable(self, language: str | None) -> frozenset[str]:
        enabled = dict(self._layers[0].enabled)
        for layer in self._layers[1:]:
            enabled.update(layer.reachable(language))
        return self._disabled_rules(enabled)

    def _disabled_rules(self, enabled: dict[str, bool]) -> frozenset[str]:
        return frozenset(
            rule
            for name, switched_on in enabled.items()
            if not switched_on
            for rule in self._rules[name]
        )

    @staticmethod
    def _resolve_layers(policy: Policy) -> tuple[_Layer, ...]:
        preset = _Layer(
            tuple(
                (
                    state.definition.name,
                    state.enabled
                    if policy.preset == "all"
                    else state.definition.name in _MINIMAL_CHECKERS,
                )
                for state in policy.checkers.checker_states()
            )
        )
        explicit = _Layer(
            tuple(
                (state.definition.name, state.enabled)
                for state in policy.checkers.explicit_states()
            )
        )
        overrides = tuple(
            _Layer(
                (
                    *((name, True) for name in override.enable),
                    *((name, False) for name in override.disable),
                ),
                frozenset(override.languages),
                override.paths,
            )
            for override in policy.overrides
        )
        return (preset, explicit, *overrides)
