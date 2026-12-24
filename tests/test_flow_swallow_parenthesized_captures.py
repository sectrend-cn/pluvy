"""Parenthesized Python exception captures keep flow.swallow recognition."""

import pytest

from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.policy.models import Policy
from pluvy.source import Language, Source


def _swallow_findings(code: str) -> tuple[Finding, ...]:
    findings = check(Source("handler.py", code.encode(), Language.PYTHON), Policy())
    return tuple(finding for finding in findings if finding.rule == "flow.swallow")


@pytest.mark.parametrize(
    ("capture", "count", "handler"),
    [
        ("(Exception)", 1, "except Exception"),
        ("(BaseException) as exc", 1, "except BaseException"),
        ("((ValueError, Exception))", 1, "except (ValueError, Exception)"),
        ("(ValueError, (Exception))", 1, "except (ValueError, (Exception))"),
        ("(Exception,)", 1, "except (Exception,)"),
        ("(ValueError)", 0, None),
        ("((ValueError))", 0, None),
        ("(((Exception)))", 1, "except Exception"),
    ],
)
def test_parenthesized_capture_spelling_does_not_hide_wide_handlers(
    capture: str, count: int, handler: str | None
) -> None:
    code = f"try:\n    work()\nexcept {capture}:\n    pass\n"
    findings = _swallow_findings(code)
    assert len(findings) == count
    if handler is not None:
        assert (findings[0].line, findings[0].column) == (3, 1)
        assert findings[0].message.startswith(f"The {handler} handler")


def test_parenthesized_rethrow_stays_quiet() -> None:
    code = "try:\n    work()\nexcept (Exception):\n    raise\n"
    assert _swallow_findings(code) == ()


def test_parenthesized_base_capture_binding_still_reports() -> None:
    code = "try:\n    work()\nexcept (Exception) as exc:\n    print(exc)\n"
    findings = _swallow_findings(code)
    assert len(findings) == 1
    assert findings[0].message.startswith("The except Exception handler")
