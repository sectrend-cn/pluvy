"""Wide-capture syntax recognition for Python except lists and wrapped `.catch` callbacks."""

from dataclasses import dataclass

import pytest
from tree_sitter import Node

from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.languages.python import failure as python_failure
from pluvy.languages.python.failure import PythonFailureSyntax
from pluvy.plugins.builtins import tree_parser
from pluvy.policy.models import Policy
from pluvy.source import Language, Source

_PATHS = {
    Language.PYTHON: "handler.py",
    Language.JAVASCRIPT: "handler.js",
    Language.TYPESCRIPT: "handler.ts",
    Language.TSX: "handler.tsx",
}
_JS_FAMILY = [Language.JAVASCRIPT, Language.TYPESCRIPT, Language.TSX]


def _swallow_findings(code: str, language: Language = Language.PYTHON) -> tuple[Finding, ...]:
    source = Source(_PATHS[language], code.encode(), language)
    findings = check(source, Policy())
    return tuple(finding for finding in findings if finding.rule == "flow.swallow")


def _python_capture_source(capture: str, body: str = "    pass\n", trailer: str = "") -> str:
    header = "except:" if capture == "" else f"except {capture}:"
    return f"try:\n    work()\n{header}\n{body}{trailer}"


@pytest.mark.parametrize(
    ("capture", "count", "handler"),
    [
        ("ValueError, Exception", 1, "except ValueError, Exception"),
        ("Exception, ValueError", 1, "except Exception, ValueError"),
        ("ValueError, BaseException", 1, "except ValueError, BaseException"),
        ("ValueError, (Exception)", 1, "except ValueError, (Exception)"),
        ("ValueError, KeyError, Exception", 1, "except ValueError, KeyError, Exception"),
        ("ValueError, Exception as err", 1, "except ValueError, Exception"),
        ("Exception, BaseException", 1, "except Exception, BaseException"),
        ("ValueError, KeyError", 0, None),
        ("ValueError, module.Error", 0, None),
        ("", 1, "except"),
        ("(Exception)", 1, "except Exception"),
        ("(BaseException) as exc", 1, "except BaseException"),
        ("(ValueError, Exception)", 1, "except (ValueError, Exception)"),
        ("(Exception,)", 1, "except (Exception,)"),
        ("((ValueError, Exception))", 1, "except (ValueError, Exception)"),
        ("(ValueError)", 0, None),
    ],
)
def test_python_capture_spelling_determines_wide_handler_reporting(
    capture: str, count: int, handler: str | None
) -> None:
    findings = _swallow_findings(_python_capture_source(capture))
    assert len(findings) == count
    if handler is not None:
        finding = findings[0]
        assert (finding.line, finding.column, finding.severity) == (3, 1, "error")
        assert finding.message.startswith(
            f"The {handler} handler swallows failures without re-throwing."
        )


def test_python_line_continuation_preserves_parenthesized_wide_capture() -> None:
    code = "try:\n    work()\nexcept \\\n    (ValueError, Exception):\n    pass\n"
    findings = _swallow_findings(code)
    assert len(findings) == 1
    assert (findings[0].line, findings[0].column) == (3, 1)
    assert findings[0].message.startswith("The except (ValueError, Exception) handler")


@pytest.mark.parametrize(
    ("body", "trailer", "count"),
    [
        ("    raise\n", "", 0),
        ("    return 2\n", "", 0),
        ("    sys.exit(2)\n", "", 0),
        ("    failed = True\n", "print(failed)\n", 0),
        ("    return 0\n", "", 1),
    ],
)
def test_python_list_capture_respects_propagation_exemptions(
    body: str, trailer: str, count: int
) -> None:
    findings = _swallow_findings(_python_capture_source("ValueError, Exception", body, trailer))
    assert len(findings) == count


def test_python_mixed_handlers_report_only_each_wide_handler() -> None:
    code = (
        "try:\n    a()\nexcept ValueError, KeyError:\n    pass\n"
        "try:\n    b()\nexcept ValueError, Exception:\n    pass\n"
        "try:\n    c()\nexcept:\n    pass\n"
    )
    findings = _swallow_findings(code)
    assert [(finding.line, finding.column, finding.severity) for finding in findings] == [
        (7, 1, "error"),
        (11, 1, "error"),
    ]
    assert findings[0].message.startswith("The except ValueError, Exception handler")
    assert findings[1].message.startswith("The except handler")


@pytest.mark.parametrize(
    ("header", "count", "prefix"),
    [
        ("except as Exception:\n    pass\n", 0, None),
        ("except Exception, :\n    pass\n", 1, "The except Exception handler"),
        (
            "except Exception Exception:\n    pass\n",
            1,
            "The except Exception handler",
        ),
        (
            "except Exception:\n    logging.error(\n",
            1,
            "The except Exception handler",
        ),
        ("except ValueError, Exception as :\n    pass\n", 0, None),
        ("except ValueError, Exception as:\n    pass\n", 0, None),
        ("except ValueError, (Exception:\n    pass\n", 0, None),
        ("except ValueError, Exception,:\n    pass\n", 0, None),
        (
            "except (ValueError, Exception:\n    pass\n",
            1,
            "The except (ValueError, Exception handler",
        ),
        ("except ValueError, (Exception, KeyError:\n    pass\n", 0, None),
        ("except ValueError, ((Exception):\n    pass\n", 0, None),
        ("except ValueError, Exception as @err:\n    pass\n", 0, None),
        (
            "except Exception, (ValueError, KeyError:\n    pass\n",
            1,
            "The except Exception handler",
        ),
        ("except* ValueError, (Exception, KeyError:\n    pass\n", 0, None),
        ("except ValueError, Exception:\n    logging.error(\n    pass\n", 0, None),
    ],
)
def test_python_recovered_except_clauses_keep_baseline_findings_and_messages(
    header: str, count: int, prefix: str | None
) -> None:
    code = f"try:\n    work()\n{header}"
    findings = _swallow_findings(code)
    assert len(findings) == count
    if prefix is not None:
        finding = findings[0]
        assert (finding.line, finding.column, finding.severity) == (3, 1, "error")
        assert finding.message.startswith(prefix)


@pytest.mark.parametrize(
    ("header", "prefix"),
    [
        (
            "except ValueError,\n    Exception:\n    pass\n",
            "The except ValueError, Exception handler",
        ),
        (
            "except ValueError, \\\n    Exception:\n    pass\n",
            "The except ValueError, Exception handler",
        ),
        (
            "except* ValueError, Exception:\n    pass\n",
            "The except ValueError, Exception handler",
        ),
        (
            "except ValueError, (Exception,):\n    pass\n",
            "The except ValueError, (Exception,) handler",
        ),
        (
            "except ValueError, (Exception) as err:\n    pass\n",
            "The except ValueError, (Exception) handler",
        ),
    ],
)
def test_python_unparenthesized_list_without_syntax_errors_still_reports(
    header: str, prefix: str
) -> None:
    code = f"try:\n    work()\n{header}"
    findings = _swallow_findings(code)
    assert len(findings) == 1
    assert (findings[0].line, findings[0].column, findings[0].severity) == (3, 1, "error")
    assert findings[0].message.startswith(f"{prefix} swallows failures without re-throwing.")


@pytest.mark.parametrize("language", _JS_FAMILY, ids=lambda language: language.value)
@pytest.mark.parametrize(
    ("code", "count"),
    [
        ("operation().catch((() => 0));", 1),
        ("operation().catch((((err) => 0)));", 1),
        ("operation().catch((function () { return 0; }));", 1),
        ("operation().catch(/* c */ (() => 0));", 1),
        ("operation().catch((/* c */ () => 0));", 1),
        ("operation().catch((() => 0), extra);", 1),
        ("operation().catch((() => { throw err; }));", 0),
        ("operation().catch((handleError));", 0),
        ("operation().catch((a, () => 0));", 0),
        ("operation().catch(((() => 0), extra));", 0),
        ("operation().catch(handleError, (() => 0));", 0),
        ("promise.catch(() => null)", 1),
        ("promise.catch(e => { throw e })", 0),
        ("promise.catch(unwrap)", 0),
    ],
)
def test_javascript_family_parenthesized_catch_callback(
    language: Language, code: str, count: int
) -> None:
    findings = _swallow_findings(code, language)
    assert len(findings) == count
    if count:
        finding = findings[0]
        assert (finding.line, finding.column, finding.severity) == (1, 1, "error")
        assert finding.message.startswith(
            "The .catch handler swallows failures without re-throwing."
        )


@pytest.mark.parametrize("language", _JS_FAMILY, ids=lambda language: language.value)
def test_javascript_family_try_catch_clause_stays_reported(language: Language) -> None:
    findings = _swallow_findings("try { work() } catch { log(1) }", language)
    assert len(findings) == 1
    assert (findings[0].line, findings[0].column) == (1, 16)
    assert findings[0].message.startswith("The catch handler swallows failures")


@dataclass
class _CallCounts:
    has_raise: int = 0
    has_propagation: int = 0


def _python_root(code: str) -> Node:
    source = Source("dense.py", code.encode(), Language.PYTHON)
    return tree_parser(Language.PYTHON).tree(source).root_node


def _narrow_clause_source(clauses: int, statements: int) -> str:
    parts: list[str] = []
    for clause in range(clauses):
        body = "".join(f"        value_{clause}_{line} = {line}\n" for line in range(statements))
        parts.append(f"try:\n    work()\nexcept ValueError, KeyError:\n{body}")
    return "".join(parts)


def _wide_clause_source(clauses: int) -> str:
    return "".join(
        "try:\n    work()\nexcept ValueError, Exception:\n    pass\n" for _ in range(clauses)
    )


def test_python_failure_short_circuits_narrow_clauses_before_propagation_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    counts = _CallCounts()
    original_has_raise = python_failure._has_raise
    original_has_propagation = python_failure._has_propagation

    def counted_has_raise(block: Node) -> bool:
        counts.has_raise += 1
        return original_has_raise(block)

    def counted_has_propagation(clause: Node, block: Node) -> bool:
        counts.has_propagation += 1
        return original_has_propagation(clause, block)

    monkeypatch.setattr(python_failure, "_has_raise", counted_has_raise)
    monkeypatch.setattr(python_failure, "_has_propagation", counted_has_propagation)

    narrow_root = _python_root(_narrow_clause_source(4, 60))
    assert PythonFailureSyntax().swallowed_handlers(narrow_root) == ()
    assert (counts.has_raise, counts.has_propagation) == (0, 0)

    counts.has_raise = 0
    counts.has_propagation = 0
    wide_root = _python_root(_wide_clause_source(3))
    assert len(PythonFailureSyntax().swallowed_handlers(wide_root)) == 3
    assert counts.has_propagation == 3
