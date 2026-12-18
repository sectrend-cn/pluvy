"""Policy path patterns that match no selected source file emit audit warnings."""

import logging

import pytest

from pluvy.diagnostics import PolicyWarning
from pluvy.policy.dead_paths import DeadPathAudit
from pluvy.policy.models import (
    Boundary,
    Checkers,
    ImportOptions,
    ObjectModelOptions,
    Owner,
    OwnershipOptions,
    Policy,
    SourcePlacement,
    StructureOptions,
)

_SELECTED = ("src/app.py",)


@pytest.mark.parametrize(
    ("field", "policy", "pattern"),
    [
        ("include", Policy(include=("src/*", "pkg/missing/*")), "pkg/missing/*"),
        (
            "architecture.import.boundaries[].sources",
            Policy(
                checkers=Checkers(
                    architecture_import=ImportOptions(
                        boundaries=(
                            Boundary(
                                name="runtime imports",
                                sources=("src/*", "pkg/missing/*"),
                                forbidden_imports=("vendor",),
                            ),
                        )
                    )
                )
            ),
            "pkg/missing/*",
        ),
        (
            "architecture.structure.placements[].paths",
            Policy(
                checkers=Checkers(
                    architecture_structure=StructureOptions(
                        placements=(
                            SourcePlacement(
                                name="domain modules",
                                paths=("src/*", "pkg/missing/*"),
                                allowed_paths=("src/domain/*",),
                            ),
                        )
                    )
                )
            ),
            "pkg/missing/*",
        ),
        (
            "architecture.object_model.paths",
            Policy(
                checkers=Checkers(
                    architecture_object_model=ObjectModelOptions(paths=("src/*", "pkg/missing/*"))
                )
            ),
            "pkg/missing/*",
        ),
        (
            "architecture.owner.owners[].paths",
            Policy(
                checkers=Checkers(
                    architecture_owner=OwnershipOptions(
                        owners=(
                            Owner(
                                name="application",
                                paths=("src/*", "pkg/missing/*"),
                            ),
                        )
                    )
                )
            ),
            "pkg/missing/*",
        ),
    ],
)
def test_each_field_reports_only_unmatched_declared_patterns(
    field: str, policy: Policy, pattern: str
) -> None:
    audit = DeadPathAudit(policy=policy, selected_paths=_SELECTED)
    assert audit.warnings() == (PolicyWarning(field=field, pattern=pattern),)


def test_unmonitored_path_fields_remain_silent() -> None:
    policy = Policy(
        include=("src/*",),
        exclude=("vendor/*",),
        checkers=Checkers(
            architecture_import=ImportOptions(
                boundaries=(
                    Boundary(
                        name="forbidden vendor imports",
                        sources=("src/*",),
                        forbidden_imports=("vendor.never",),
                    ),
                )
            ),
            architecture_structure=StructureOptions(
                placements=(
                    SourcePlacement(
                        name="domain modules",
                        paths=("src/*",),
                        allowed_paths=("other/location/*",),
                    ),
                )
            ),
            architecture_object_model=ObjectModelOptions(
                paths=("src/*",),
                exclude=("generated/*",),
            ),
            architecture_owner=OwnershipOptions(
                owners=(Owner(name="application", paths=("src/*",)),),
            ),
        ),
    )
    audit = DeadPathAudit(policy=policy, selected_paths=_SELECTED)
    assert audit.warnings() == ()


@pytest.mark.parametrize(
    ("policy", "suppressed_field"),
    [
        (
            Policy(
                include=("src/*", "pkg/missing/*"),
                checkers=Checkers(
                    architecture_import=ImportOptions(
                        enabled=False,
                        boundaries=(
                            Boundary(
                                name="disabled boundary",
                                sources=("pkg/missing/*",),
                                forbidden_imports=("vendor",),
                            ),
                        ),
                    )
                ),
            ),
            "architecture.import.boundaries[].sources",
        ),
        (
            Policy(
                include=("src/*", "pkg/missing/*"),
                checkers=Checkers(
                    architecture_structure=StructureOptions(
                        enabled=False,
                        placements=(
                            SourcePlacement(
                                name="disabled placement",
                                paths=("pkg/missing/*",),
                                allowed_paths=_SELECTED,
                            ),
                        ),
                    )
                ),
            ),
            "architecture.structure.placements[].paths",
        ),
        (
            Policy(
                include=("src/*", "pkg/missing/*"),
                checkers=Checkers(
                    architecture_object_model=ObjectModelOptions(
                        enabled=False,
                        paths=("pkg/missing/*",),
                    )
                ),
            ),
            "architecture.object_model.paths",
        ),
        (
            Policy(
                include=("src/*", "pkg/missing/*"),
                checkers=Checkers(
                    architecture_owner=OwnershipOptions(
                        enabled=False,
                        owners=(Owner(name="disabled owner", paths=("pkg/missing/*",)),),
                    )
                ),
            ),
            "architecture.owner.owners[].paths",
        ),
    ],
)
def test_disabled_checker_suppresses_only_its_own_warnings(
    policy: Policy, suppressed_field: str
) -> None:
    audit = DeadPathAudit(policy=policy, selected_paths=_SELECTED)
    assert audit.warnings() == (PolicyWarning(field="include", pattern="pkg/missing/*"),)
    assert PolicyWarning(field=suppressed_field, pattern="pkg/missing/*") not in audit.warnings()


def test_include_patterns_use_paths_remaining_after_exclusion() -> None:
    policy = Policy(
        include=("src/*", "vendor/*"),
        exclude=("vendor/*",),
    )
    audit = DeadPathAudit(policy=policy, selected_paths=_SELECTED)
    assert audit.warnings() == (PolicyWarning(field="include", pattern="vendor/*"),)


def test_policy_warning_emits_one_log_record(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="pluvy.diagnostics")
    warning = PolicyWarning(field="include", pattern="pkg/nonexistent/*")
    warning.emit()
    assert len(caplog.records) == 1
    record = caplog.records[0]
    assert record.levelno == logging.WARNING
    assert record.name == "pluvy.diagnostics"
    assert record.getMessage() == (
        "policy warning: include pattern 'pkg/nonexistent/*' matches 0 selected source files"
    )
    assert "syntax warning:" not in caplog.text


def test_policy_warning_escapes_pattern_control_characters(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="pluvy.diagnostics")
    warning = PolicyWarning(field="include", pattern="pkg/a\nb/*")
    warning.emit()
    assert len(caplog.records) == 1
    message = caplog.records[0].getMessage()
    assert "\n" not in message
    assert "pkg/a\\nb/*" in message


def test_dead_patterns_report_all_in_declaration_order() -> None:
    policy = Policy(
        include=(
            "pkg/dead-one/*",
            "src/*",
            "pkg/dead-two/*",
            "tests/*",
            "pkg/dead-three/*",
            "pkg/dead-four/*",
            "src/nested/*",
            "pkg/dead-five/*",
            "pkg/dead-two/*",
        )
    )
    audit = DeadPathAudit(
        policy=policy,
        selected_paths=("src/app.py", "src/nested/module.py", "tests/test_app.py"),
    )
    assert audit.warnings() == (
        PolicyWarning(field="include", pattern="pkg/dead-one/*"),
        PolicyWarning(field="include", pattern="pkg/dead-two/*"),
        PolicyWarning(field="include", pattern="pkg/dead-three/*"),
        PolicyWarning(field="include", pattern="pkg/dead-four/*"),
        PolicyWarning(field="include", pattern="pkg/dead-five/*"),
        PolicyWarning(field="include", pattern="pkg/dead-two/*"),
    )


def test_warnings_follow_fixed_field_order() -> None:
    policy = Policy(
        include=("pkg/dead-include/*",),
        checkers=Checkers(
            architecture_import=ImportOptions(
                boundaries=(
                    Boundary(
                        name="runtime imports",
                        sources=("pkg/dead-sources/*",),
                        forbidden_imports=("vendor",),
                    ),
                )
            ),
            architecture_structure=StructureOptions(
                placements=(
                    SourcePlacement(
                        name="domain modules",
                        paths=("pkg/dead-placements/*",),
                        allowed_paths=("src/*",),
                    ),
                )
            ),
            architecture_object_model=ObjectModelOptions(paths=("pkg/dead-objects/*",)),
            architecture_owner=OwnershipOptions(
                owners=(Owner(name="application", paths=("pkg/dead-owners/*",)),),
            ),
        ),
    )
    audit = DeadPathAudit(policy=policy, selected_paths=_SELECTED)
    assert audit.warnings() == (
        PolicyWarning(field="include", pattern="pkg/dead-include/*"),
        PolicyWarning(
            field="architecture.import.boundaries[].sources",
            pattern="pkg/dead-sources/*",
        ),
        PolicyWarning(
            field="architecture.structure.placements[].paths",
            pattern="pkg/dead-placements/*",
        ),
        PolicyWarning(field="architecture.object_model.paths", pattern="pkg/dead-objects/*"),
        PolicyWarning(field="architecture.owner.owners[].paths", pattern="pkg/dead-owners/*"),
    )
