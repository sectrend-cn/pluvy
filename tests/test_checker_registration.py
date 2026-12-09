"""Checker owners compose strict typed schemas and diagnostic switches once."""

import warnings
from enum import Enum
from pathlib import Path
from typing import Annotated

import pytest
from pydantic import AliasChoices, ConfigDict, Field, ValidationError

from pluvy.plugins.builtins import builtin_analyzers, builtin_deletion_gate
from pluvy.policy.contracts import (
    CheckerConfiguration,
    CheckerDefinition,
    CheckerOptions,
    CheckerState,
)
from pluvy.policy.models import Checkers, Policy
from pluvy.policy.selection import CheckerSelection

_EXTENSION = CheckerDefinition("project.module_size", ("module.lines", "module.statements"))


class _ModuleOptions(CheckerOptions):
    """Configure a separate module-wide measurement policy."""

    maximum: int = Field(default=100, ge=1)


class _ModuleCheckers(CheckerConfiguration):
    """Contribute one concrete schema and its switch without editing the aggregate."""

    module_size: _ModuleOptions = Field(
        default=_ModuleOptions(),
        validation_alias=_EXTENSION.name,
        serialization_alias=_EXTENSION.name,
    )

    def checker_states(self) -> tuple[CheckerState, ...]:
        return (*super().checker_states(), _EXTENSION.configure(self.module_size.enabled))


class _ExtendedCheckers(_ModuleCheckers, Checkers):
    """Explicitly compose project configuration with built-in configuration."""


class _ExtendedPolicy(Policy):
    checkers: _ExtendedCheckers = _ExtendedCheckers()


_DEFAULT_OFF = CheckerDefinition("project.default_off")


class _DefaultOffOptions(CheckerOptions):
    """Declare an extension checker that the project leaves disabled by default."""

    enabled: bool = False


class _DefaultOffCheckers(_ExtendedCheckers):
    """Compose the default-off extension with the extended built-in configuration."""

    default_off: _DefaultOffOptions = Field(
        default=_DefaultOffOptions(),
        validation_alias=_DEFAULT_OFF.name,
        serialization_alias=_DEFAULT_OFF.name,
    )

    def checker_states(self) -> tuple[CheckerState, ...]:
        return (*super().checker_states(), _DEFAULT_OFF.configure(self.default_off.enabled))


class _DefaultOffPolicy(Policy):
    checkers: _DefaultOffCheckers = _DefaultOffCheckers()


class _AliasKind(Enum):
    """Concrete extension field that must serialize as its JSON value."""

    CORE = "core"


class _AliasedModuleOptions(_ModuleOptions):
    """Override the switch aliases and add fields Pydantic renders natively."""

    enabled: Annotated[
        bool,
        Field(
            default=True,
            validation_alias=AliasChoices("enabled", "active"),
            serialization_alias="active",
        ),
    ] = True
    directory: Path = Path("domain")
    kind: _AliasKind = _AliasKind.CORE
    limits: tuple[int, ...] = (1, 2)


class _AliasedCheckers(_ModuleCheckers, Checkers):
    """Compose the aliased switch with the built-in option schema."""

    module_size: _AliasedModuleOptions = Field(
        default=_AliasedModuleOptions(),
        validation_alias=_EXTENSION.name,
        serialization_alias=_EXTENSION.name,
    )


class _AliasedPolicy(Policy):
    checkers: _AliasedCheckers = _AliasedCheckers()


class _RegistrationProbe(CheckerConfiguration):
    """Exercise invalid registration compositions independently of rule execution."""

    definitions: tuple[CheckerDefinition, ...]

    def checker_states(self) -> tuple[CheckerState, ...]:
        return tuple(definition.configure(True) for definition in self.definitions)


def test_custom_checker_contributes_typed_options_and_grouped_switch() -> None:
    policy = _ExtendedPolicy.model_validate_json(
        '{"checkers":{"project.module_size":{"enabled":false,"maximum":12},'
        '"function_size":{"complexity":2}}}'
    )
    assert policy.checkers.module_size.maximum == 12
    assert policy.checkers.function_size.complexity == 2
    assert policy.checkers.type_broad.encoding.encoders == ()
    selection = CheckerSelection(policy)
    assert selection.disabled_checkers() == {_EXTENSION.name}
    assert selection.disabled_everywhere() == {"module.lines", "module.statements"}
    assert CheckerSelection(_ExtendedPolicy()).disabled_everywhere() == frozenset()
    assert CheckerSelection(Policy()).disabled_everywhere() == frozenset()


@pytest.mark.parametrize(
    "options",
    ['{"maximum":0}', '{"maximum":true}', '{"maximum":"12"}', '{"unknown":1}', "null"],
)
def test_custom_schema_rejects_invalid_options_even_when_disabled(options: str) -> None:
    with pytest.raises(ValidationError):
        _ExtendedPolicy.model_validate_json('{"checkers":{"project.module_size":' + options + "}}")
    if options != "null":
        with pytest.raises(ValidationError):
            _ExtendedPolicy.model_validate_json(
                '{"checkers":{"project.module_size":{"enabled":false,' + options[1:] + "}}"
            )


def test_custom_checker_requires_explicit_composition() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        Policy.model_validate_json('{"checkers":{"project.module_size":{}}}')


def test_python_construction_preserves_concrete_options_and_existing_aliases(
    tmp_path: Path,
) -> None:
    options = _ModuleOptions(enabled=False, maximum=24)
    checkers = _ExtendedCheckers(module_size=options)
    policy = _ExtendedPolicy(checkers=checkers)
    assert policy.checkers.module_size is options
    assert CheckerSelection(policy).disabled_everywhere() == frozenset(_EXTENSION.rule_ids)
    assert (
        CheckerSelection(_ExtendedPolicy(checkers=checkers)).disabled_everywhere()
        == CheckerSelection(policy).disabled_everywhere()
    )
    dumped = Path(tmp_path / "policy.json")
    dumped.write_text(policy.model_dump_json(by_alias=True))
    text = dumped.read_text()
    assert '"project.module_size"' in text
    assert '"module_size"' not in text


def test_registered_diagnostics_match_all_builtin_analyzer_coverage() -> None:
    configured = {
        rule for state in Checkers().checker_states() for rule in state.definition.rule_ids
    }
    executed = {rule for analyzer in builtin_analyzers() for rule in analyzer.rule_ids}
    assert configured == executed | set(builtin_deletion_gate().rule_ids)
    assert len(Checkers().checker_states()) == 22
    assert {state.definition.name for state in Checkers().checker_states()} == {
        field.serialization_alias or name for name, field in Checkers.model_fields.items()
    }


@pytest.mark.parametrize("definition", [state.definition for state in Checkers().checker_states()])
def test_every_registered_switch_expands_its_declared_rules(definition: CheckerDefinition) -> None:
    policy = Policy.model_validate_json(
        '{"checkers":{"' + definition.name + '":{"enabled":false}}}'
    )
    selection = CheckerSelection(policy)
    assert selection.disabled_checkers() == {definition.name}
    assert selection.disabled_everywhere() == frozenset(definition.rule_ids)


@pytest.mark.parametrize(
    ("definitions", "message"),
    [
        ((CheckerDefinition(""),), "empty checker identity"),
        ((CheckerDefinition("one"), CheckerDefinition("one")), "Duplicate"),
        ((CheckerDefinition("one", ("",)),), "Invalid checker diagnostics"),
        ((CheckerDefinition("one", ("rule", "rule")),), "Invalid checker diagnostics"),
        (
            (CheckerDefinition("one", ("rule",)), CheckerDefinition("two", ("rule",))),
            "Conflicting checker diagnostics",
        ),
    ],
)
def test_invalid_registration_fails_closed(
    definitions: tuple[CheckerDefinition, ...], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        _RegistrationProbe(definitions=definitions)


class _UnregisteredCheckers(Checkers):
    """Demonstrate that adding a schema field alone cannot silently bypass reporting."""

    orphan: CheckerOptions = CheckerOptions()


def test_unregistered_options_fail_closed() -> None:
    with pytest.raises(ValidationError, match="Checker fields and registrations differ"):
        _UnregisteredCheckers()


def test_package_rule_exports_remain_available() -> None:
    from pluvy.architecture import ArchitectureRule
    from pluvy.architecture.rules import ArchitectureRule as CanonicalArchitectureRule
    from pluvy.metrics import MetricRule
    from pluvy.metrics.rules import MetricRule as CanonicalMetricRule

    assert ArchitectureRule is CanonicalArchitectureRule
    assert MetricRule is CanonicalMetricRule


def test_lazy_package_exports_reject_unknown_names() -> None:
    from pluvy.architecture import __getattr__ as architecture_export
    from pluvy.metrics import __getattr__ as metrics_export

    with pytest.raises(AttributeError, match="has no attribute 'missing'"):
        assert architecture_export("missing").__name__ == "missing"
    with pytest.raises(AttributeError, match="has no attribute 'missing'"):
        assert metrics_export("missing").__name__ == "missing"


def test_full_preset_keeps_a_registered_default_switch() -> None:
    policy = _DefaultOffPolicy()
    assert "project.default_off" in CheckerSelection(policy).disabled_everywhere()
    enabled = _DefaultOffPolicy.model_validate_json(
        '{"checkers":{"project.default_off":{"enabled":true}}}'
    )
    assert "project.default_off" not in CheckerSelection(enabled).disabled_everywhere()
    assert (
        "project.default_off"
        in CheckerSelection(_DefaultOffPolicy(preset="minimal")).disabled_everywhere()
    )
    assert CheckerSelection(Policy()).disabled_everywhere() == frozenset()


def test_extended_policy_round_trip_preserves_effective_switches(tmp_path: Path) -> None:
    path = Path(tmp_path / "policy.json")
    policy = _ExtendedPolicy(preset="minimal")
    path.write_text(policy.model_dump_json(by_alias=True))
    text = path.read_text()
    restored = _ExtendedPolicy.model_validate_json(text)
    assert (
        CheckerSelection(restored).disabled_everywhere()
        == CheckerSelection(policy).disabled_everywhere()
    )
    path.write_text(restored.model_dump_json(by_alias=True))
    assert path.read_text() == text
    assert '"enabled"' not in text
    assert '"project.module_size"' in text
    assert '"module_size"' not in text
    explicit = _ExtendedPolicy.model_validate_json(
        '{"preset":"minimal","checkers":{"project.module_size":{"enabled":true}}}'
    )
    path.write_text(explicit.model_dump_json(by_alias=True))
    explicit_text = path.read_text()
    assert '"enabled":true' in explicit_text.replace(" ", "")
    explicit_restored = _ExtendedPolicy.model_validate_json(explicit_text)
    assert "enabled" in explicit_restored.checkers.module_size.model_fields_set
    assert "project.module_size" not in CheckerSelection(explicit_restored).disabled_everywhere()


_BROKEN = CheckerDefinition("project.broken")


class _BrokenOptionCheckers(CheckerConfiguration):
    """Hold a non-checker field under a registered checker name."""

    broken: str = Field(default="", serialization_alias=_BROKEN.name)

    def checker_states(self) -> tuple[CheckerState, ...]:
        return (_BROKEN.configure(True),)


def test_option_fields_must_inherit_checker_options() -> None:
    with pytest.raises(TypeError, match="project.broken"):
        assert _BrokenOptionCheckers().explicit_states() == ()


def test_alias_extension_omits_its_implicit_switch_in_json(tmp_path: Path) -> None:
    path = Path(tmp_path / "policy.json")
    policy = _AliasedPolicy(preset="minimal")
    path.write_text(policy.model_dump_json(by_alias=True))
    aliased = path.read_text()
    assert '"active"' not in aliased
    assert '"enabled"' not in aliased
    restored = _AliasedPolicy.model_validate_json(aliased)
    assert (
        CheckerSelection(restored).disabled_everywhere()
        == CheckerSelection(policy).disabled_everywhere()
    )
    assert {"module.lines", "module.statements"} <= CheckerSelection(restored).disabled_everywhere()
    path.write_text(restored.model_dump_json(by_alias=True))
    assert path.read_text() == aliased
    path.write_text(policy.model_dump_json(by_alias=False))
    by_name = path.read_text()
    assert '"active"' not in by_name
    assert '"enabled"' not in by_name
    assert CheckerSelection(_AliasedPolicy.model_validate_json(by_name)).disabled_everywhere() == (
        CheckerSelection(policy).disabled_everywhere()
    )


def test_alias_extension_keeps_explicit_switches(tmp_path: Path) -> None:
    path = Path(tmp_path / "policy.json")
    for document in (
        '{"preset":"minimal","checkers":{"project.module_size":{"active":true}}}',
        '{"preset":"minimal","checkers":{"project.module_size":{"enabled":true}}}',
    ):
        policy = _AliasedPolicy.model_validate_json(document)
        path.write_text(policy.model_dump_json(by_alias=True))
        text = path.read_text()
        assert '"active":true' in text.replace(" ", "")
        path.write_text(policy.model_dump_json(by_alias=False))
        assert '"enabled":true' in path.read_text().replace(" ", "")
        restored = _AliasedPolicy.model_validate_json(text)
        assert "enabled" in restored.checkers.module_size.model_fields_set
        assert "project.module_size" not in CheckerSelection(restored).disabled_everywhere()
    disabled = _AliasedPolicy.model_validate_json(
        '{"preset":"minimal","checkers":{"project.module_size":{"active":false}}}'
    )
    path.write_text(disabled.model_dump_json(by_alias=True))
    assert '"active":false' in path.read_text().replace(" ", "")
    assert "module.lines" in CheckerSelection(disabled).disabled_everywhere()


def test_alias_extension_output_modes_stay_native(tmp_path: Path) -> None:
    path = Path(tmp_path / "policy.json")
    policy = _AliasedPolicy(preset="minimal")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        python = policy.model_dump(by_alias=True)
        assert policy.model_dump(by_alias=True, warnings="error") == python
        json_mode = policy.model_dump(mode="json", by_alias=True, warnings="error")
        path.write_text(policy.model_dump_json(by_alias=True, warnings="error"))
    python_entry = python["checkers"]["project.module_size"]
    assert python_entry["directory"] == Path("domain")
    assert python_entry["kind"] is _AliasKind.CORE
    assert python_entry["limits"] == (1, 2)
    assert python_entry["active"] is True
    json_entry = json_mode["checkers"]["project.module_size"]
    assert json_entry["directory"] == "domain"
    assert json_entry["kind"] == "core"
    assert json_entry["limits"] == [1, 2]
    assert "active" not in json_entry
    assert "enabled" not in json_entry
    text = path.read_text()
    assert '"active"' not in text
    assert '"enabled"' not in text
    restored = _AliasedPolicy.model_validate_json(text)
    assert restored.model_dump(mode="json", by_alias=True) == json_mode


class _ConfigAliasedModuleOptions(_ModuleOptions):
    """Serialize aliases from the model configuration instead of a call argument."""

    model_config = ConfigDict(serialize_by_alias=True)

    enabled: Annotated[
        bool,
        Field(
            default=True,
            validation_alias=AliasChoices("enabled", "active"),
            serialization_alias="active",
        ),
    ] = True
    directory: Path = Path("domain")


class _ConfigAliasedCheckers(_ModuleCheckers, Checkers):
    """Compose the configuration-aliased switch with the built-in schema."""

    module_size: _ConfigAliasedModuleOptions = Field(
        default=_ConfigAliasedModuleOptions(),
        validation_alias=_EXTENSION.name,
        serialization_alias=_EXTENSION.name,
    )


class _ConfigAliasedPolicy(Policy):
    checkers: _ConfigAliasedCheckers = _ConfigAliasedCheckers()


class _ConfigNeighbourOptions(CheckerOptions):
    """Serialize by configuration while a field name matches the switch alias."""

    model_config = ConfigDict(serialize_by_alias=True)

    enabled: Annotated[bool, Field(default=True, serialization_alias="active")] = True
    active: Annotated[int, Field(default=10, serialization_alias="active_limit")] = 10


class _NeighbourOptions(CheckerOptions):
    """Declare an adjacent field whose name matches the switch's output alias."""

    enabled: Annotated[bool, Field(default=True, serialization_alias="active")] = True
    active: Annotated[int, Field(default=10, serialization_alias="active_limit")] = 10


def test_implicit_switch_removal_keeps_an_adjacent_non_default_field(tmp_path: Path) -> None:
    path = Path(tmp_path / "options.json")
    options = _NeighbourOptions(active=25)
    path.write_text(options.model_dump_json(by_alias=False))
    by_name = path.read_text()
    assert '"active":25' in by_name.replace(" ", "")
    assert '"enabled"' not in by_name
    restored = _NeighbourOptions.model_validate_json(by_name)
    assert restored.active == 25
    assert restored.enabled is True
    path.write_text(options.model_dump_json(by_alias=True))
    by_alias = path.read_text()
    assert '"active_limit":25' in by_alias.replace(" ", "")
    assert '"active"' not in by_alias
    assert '"enabled"' not in by_alias


def test_configured_alias_output_still_omits_the_implicit_switch(tmp_path: Path) -> None:
    path = Path(tmp_path / "policy.json")
    options = _ConfigAliasedModuleOptions(maximum=12)
    policy = _ConfigAliasedPolicy(
        preset="minimal", checkers=_ConfigAliasedCheckers(module_size=options)
    )
    path.write_text(policy.model_dump_json())
    text = path.read_text()
    assert '"active"' not in text
    assert '"enabled"' not in text
    assert '"maximum":12' in text.replace(" ", "")
    restored = _ConfigAliasedPolicy.model_validate_json(text)
    assert (
        CheckerSelection(restored).disabled_everywhere()
        == CheckerSelection(policy).disabled_everywhere()
    )
    assert {"module.lines", "module.statements"} <= CheckerSelection(restored).disabled_everywhere()
    path.write_text(policy.model_dump_json(by_alias=False))
    by_name = path.read_text()
    assert '"active"' not in by_name
    assert '"enabled"' not in by_name
    assert '"maximum":12' in by_name.replace(" ", "")
    assert CheckerSelection(
        _ConfigAliasedPolicy.model_validate_json(by_name)
    ).disabled_everywhere() == (CheckerSelection(policy).disabled_everywhere())


def test_configured_alias_output_keeps_explicit_switches(tmp_path: Path) -> None:
    path = Path(tmp_path / "policy.json")
    for document, enabled in (
        ('{"preset":"minimal","checkers":{"project.module_size":{"active":true}}}', True),
        ('{"preset":"minimal","checkers":{"project.module_size":{"active":false}}}', False),
    ):
        policy = _ConfigAliasedPolicy.model_validate_json(document)
        expected = f'"active":{str(enabled).lower()}'
        path.write_text(policy.model_dump_json())
        configured = path.read_text()
        assert expected in configured.replace(" ", "")
        path.write_text(policy.model_dump_json(by_alias=False))
        assert f'"enabled":{str(enabled).lower()}' in path.read_text().replace(" ", "")
        restored = _ConfigAliasedPolicy.model_validate_json(configured)
        assert "enabled" in restored.checkers.module_size.model_fields_set
        assert (
            CheckerSelection(restored).disabled_everywhere()
            == CheckerSelection(policy).disabled_everywhere()
        )


def test_configured_alias_output_keeps_the_neighbouring_field(tmp_path: Path) -> None:
    path = Path(tmp_path / "options.json")
    options = _ConfigNeighbourOptions(active=25)
    path.write_text(options.model_dump_json())
    configured = path.read_text()
    assert '"active_limit":25' in configured.replace(" ", "")
    assert '"active"' not in configured
    assert '"enabled"' not in configured
    path.write_text(options.model_dump_json(by_alias=False))
    by_name = path.read_text()
    assert '"active":25' in by_name.replace(" ", "")
    assert '"enabled"' not in by_name


def test_default_alias_configuration_without_by_alias_uses_field_names(tmp_path: Path) -> None:
    path = Path(tmp_path / "policy.json")
    policy = _AliasedPolicy(preset="minimal")
    path.write_text(policy.model_dump_json())
    implicit = path.read_text()
    assert '"enabled"' not in implicit
    assert '"active"' not in implicit
    path.write_text(policy.model_dump_json(by_alias=False))
    assert path.read_text() == implicit
