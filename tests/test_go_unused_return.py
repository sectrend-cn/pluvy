"""Go statement forms decide whether a discarded non-void result is reported."""

import pytest

from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.models import Language, Policy, Source

_DECLARATION = (
    "package demo\n"
    "\n"
    "type Client struct{}\n"
    "\n"
    "func (c *Client) Close() error { return nil }\n"
    "\n"
    "func start(c *Client) {\n"
    "    %s\n"
    "}\n"
)


def _findings(statement: str) -> tuple[Finding, ...]:
    code = _DECLARATION % statement
    return check(Source("demo.go", code.encode(), Language.GO), Policy())


def _returns(statement: str) -> list[tuple[int, int, str]]:
    return [
        (finding.line, finding.column, finding.severity)
        for finding in _findings(statement)
        if finding.rule == "unused.return"
    ]


@pytest.mark.parametrize("statement", ["defer c.Close()", "go c.Close()"])
def test_deferred_and_goroutine_calls_do_not_report_unused_return(statement: str) -> None:
    assert _returns(statement) == []


def test_standalone_call_reports_unused_return_warning() -> None:
    assert _returns("c.Close()") == [(8, 5, "warning")]


def test_underscore_assignment_reports_unused_return_warning() -> None:
    assert _returns("_ = c.Close()") == [(8, 9, "warning")]
