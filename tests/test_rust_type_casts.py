"""Rust pointer cast assertions through the public analysis seam."""

import pytest

from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.policy.models import Policy
from pluvy.source import Language, Source


def _assertions(content: str) -> tuple[Finding, ...]:
    return tuple(
        finding
        for finding in check(
            Source("Example.rs", content.encode(), Language.RUST),
            Policy(),
        )
        if finding.rule == "type.assertion"
    )


@pytest.mark.parametrize(
    ("content", "target"),
    [
        ("fn cast(n: usize) { let raw = n as (*const u8); }", "*const u8"),
        ("fn cast(n: usize) { let raw = n as ((*mut u8)); }", "*mut u8"),
        ("fn cast(n: usize) { let raw = n as (/* ptr */ *const u8); }", "*const u8"),
        ("fn cast(n: usize) { let raw = n as *const u8; }", "*const u8"),
    ],
)
def test_rust_pointer_casts_are_assertions(content: str, target: str) -> None:
    findings = _assertions(content)
    assert len(findings) == 1
    assert findings[0].message == (
        f"Preserve or validate the contract instead of casting to {target}"
    )


@pytest.mark.parametrize(
    "content",
    [
        "fn cast(n: usize) { let raw = n as (u64); }",
        "fn cast(n: usize) { let raw = n as i32; }",
        "fn cast(n: usize) { let raw = n as (u64, u64); }",
    ],
)
def test_rust_non_pointer_casts_are_not_assertions(content: str) -> None:
    assert _assertions(content) == ()
