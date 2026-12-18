"""Behavioral contracts for swallowed handlers and literal coalescing chains."""

from pathlib import Path

import pytest
from pydantic import ValidationError
from tree_sitter import Node

from pluvy.architecture.options import (
    DispatchOptions,
    ObjectModelOptions,
    OwnershipOptions,
    StructureOptions,
)
from pluvy.cli import main
from pluvy.diagnostics import Finding, Report
from pluvy.engine import check
from pluvy.languages.javascript.failure import JavaScriptFailureSyntax
from pluvy.languages.typescript.plugin import TsxLanguage, TypeScriptLanguage
from pluvy.metrics.options import FunctionSizeOptions
from pluvy.parsing.treesitter import node_text
from pluvy.plugins.builtins import builtin_analyzers
from pluvy.policy.contracts import CheckerOptions
from pluvy.policy.models import Checkers, ImportOptions, Policy
from pluvy.policy.type_options import TypeContractOptions
from pluvy.semantics.encoding_options import BroadTypeOptions
from pluvy.semantics.failure import FallbackChain
from pluvy.semantics.failure_options import FailureHandlingOptions
from pluvy.semantics.projection.options import GuardedProjectionOptions
from pluvy.semantics.testing.options import (
    TestDeletionOptions as DeletionOptions,
)
from pluvy.semantics.testing.options import (
    TestIntegrityOptions as IntegrityOptions,
)
from pluvy.source import Language, Source

_FLOW_RULES = frozenset({"flow.swallow", "flow.fallback"})
_PATHS = {
    Language.PYTHON: "sample.py",
    Language.JAVASCRIPT: "sample.js",
    Language.TYPESCRIPT: "sample.ts",
    Language.TSX: "sample.tsx",
    Language.JAVA: "Sample.java",
    Language.GO: "sample.go",
}

_DOUZ = """def build_dashboard():
    try:
        try:
            config = load_config()
        except Exception as e:
            print(f"Failed to load config: {e}")
            config = {}

        try:
            users = fetch_users()
        except Exception as e:
            print(f"Failed to fetch users: {e}")
            users = []

        try:
            total = sum(user.get("score", 0) for user in users)
        except Exception as e:
            print(f"Failed to sum users: {e}")
            total = 0

        return {"total": total, "config": config}
    except Exception as e:
        print(f"Failed to build dashboard: {e}")
        return {}
"""

_FALLBACK = """export async function buildRevenuePanel() {
  const raw = await fetch("/api/revenue")
    .then((res) => res.json())
    .catch(() => null);

  const payload =
    (((raw ?? {}) as Record<string, unknown>)?.data ?? {}) as Record<string, unknown>;

  const summary =
    ((((payload ?? {}) as Record<string, unknown>).summary ?? {}) ??
      {}) as Record<string, unknown>;

  return {
    total:
      Number((((summary ?? {}) as Record<string, unknown>).total ?? 0) ?? 0) ?? 0,
    growth:
      Number((((summary ?? {}) as Record<string, unknown>).growth ?? 0) ?? 0) ?? 0,
    trend:
      ((((payload ?? {}) as Record<string, unknown>).trend ?? []) ?? []) as unknown[],
  };
}
"""


_PROPAGATING_SAMPLE = """import queue
import sys


def run_worker(q: "queue.Queue[tuple[str, str | None]]") -> None:
    failed = False
    try:
        raise RuntimeError("backend failed")
    except Exception:
        failed = True
    q.put(("error", None) if failed else ("done", "ok"))


def main() -> int:
    try:
        raise RuntimeError("startup failed")
    except Exception as exc:
        print(f"fatal: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    return 0
"""


def _source(
    code: str,
    language: Language,
    path: str | None = None,
) -> Source:
    return Source(path or _PATHS[language], code.encode(), language)


def _findings(
    code: str,
    language: Language,
    policy: Policy | None = None,
    path: str | None = None,
) -> tuple[Finding, ...]:
    return tuple(check(_source(code, language, path), policy or Policy()))


def _flow_findings(
    code: str,
    language: Language,
    policy: Policy | None = None,
    path: str | None = None,
) -> tuple[Finding, ...]:
    return tuple(
        finding
        for finding in _findings(code, language, policy, path)
        if finding.rule in _FLOW_RULES
    )


def _summary(findings: tuple[Finding, ...]) -> list[tuple[str, int, str]]:
    return [(finding.rule, finding.line, finding.severity) for finding in findings]


def _handler_source(body: str, after: str = "") -> str:
    indented_body = "\n".join(f"        {line}" if line else "" for line in body.splitlines())
    trailing = (
        "\n".join(f"    {line}" if line else "" for line in after.splitlines()) + "\n"
        if after
        else ""
    )
    return (
        f"def run():\n    try:\n        work()\n    except Exception:\n{indented_body}\n{trailing}"
    )


def _root(code: str, language: Language = Language.TYPESCRIPT) -> Node:
    parser = {
        Language.TYPESCRIPT: TypeScriptLanguage().parser,
        Language.TSX: TsxLanguage().parser,
    }[language]
    return parser.tree(_source(code, language)).root_node


def _flow_only_policy() -> Policy:
    """Enable only flow.handling so semantic preparation stays out of a flow check."""
    disabled = CheckerOptions(enabled=False)
    return Policy(
        checkers=Checkers(
            flow_handling=FailureHandlingOptions(),
            test_integrity=IntegrityOptions(enabled=False),
            test_deletion=DeletionOptions(enabled=False),
            guarded_projection=GuardedProjectionOptions(enabled=False),
            type_annotation=disabled,
            type_signature=disabled,
            type_assertion=disabled,
            type_suppression=disabled,
            imports_wildcard=disabled,
            type_contract=TypeContractOptions(enabled=False),
            type_boundary=disabled,
            unused_parameter=disabled,
            unused_function=disabled,
            unused_field=disabled,
            unused_return=disabled,
            type_broad=BroadTypeOptions(enabled=False),
            architecture_owner=OwnershipOptions(enabled=False),
            architecture_structure=StructureOptions(enabled=False),
            architecture_import=ImportOptions(enabled=False),
            architecture_dispatch=DispatchOptions(enabled=False),
            architecture_object_model=ObjectModelOptions(enabled=False),
            function_size=FunctionSizeOptions(enabled=False),
        )
    )


def _chains(code: str, language: Language = Language.TYPESCRIPT) -> tuple[FallbackChain, ...]:
    return JavaScriptFailureSyntax().fallback_chains(_root(code, language))


def test_douz_sample_reports_every_wide_handler() -> None:
    findings = _flow_findings(_DOUZ, Language.PYTHON)
    assert _summary(findings) == [
        ("flow.swallow", 5, "error"),
        ("flow.swallow", 11, "error"),
        ("flow.swallow", 17, "error"),
        ("flow.swallow", 22, "error"),
    ]
    assert all(finding.message.startswith("The except Exception handler") for finding in findings)


@pytest.mark.parametrize("language", [Language.TYPESCRIPT, Language.TSX])
def test_fallback_sample_reports_two_literal_chains_and_one_swallowed_handler(
    language: Language,
) -> None:
    findings = _flow_findings(_FALLBACK, language)
    assert _summary(findings) == [
        ("flow.swallow", 2, "error"),
        ("flow.fallback", 15, "error"),
        ("flow.fallback", 17, "error"),
    ]
    swallows = tuple(finding for finding in findings if finding.rule == "flow.swallow")
    assert swallows[0].message.startswith("The .catch handler")
    fallbacks = tuple(finding for finding in findings if finding.rule == "flow.fallback")
    assert all(
        finding.message.startswith("The coalescing chain has 4 operators") for finding in fallbacks
    )


def test_total_expression_snapshot_locks_the_chain_definition() -> None:
    code = (
        "const total = Number((((summary ?? {}) as Record<string, unknown>).total "
        "?? 0) ?? 0) ?? 0;\n"
    )
    (chain,) = _chains(code)
    assert chain.operators == 4
    assert node_text(chain.node) == "summary ?? {}"
    assert [default.literal for default in chain.defaults] == [True, True, True, True]
    assert {node_text(default.node) for default in chain.defaults} == {"{}", "0"}


@pytest.mark.parametrize(
    ("expression", "operators"),
    [
        ("((a ?? b)) ?? c", 2),
        ("(a ?? b) as R", 1),
        ("((a ?? b) as R).x ?? c", 2),
        ("(a ?? b)?.x ?? c", 2),
        ("Number((a ?? b)) ?? c", 2),
        ("Number(((a ?? b) ?? c)) ?? d", 3),
        ("(a ?? b).map(f) ?? c", 2),
    ],
)
def test_coalescing_traversal_collects_parenthesized_as_member_and_call_operands(
    expression: str, operators: int
) -> None:
    (chain,) = _chains(f"const value = {expression};\n")
    assert chain.operators == operators


@pytest.mark.parametrize(
    ("expression", "operators"),
    [
        ("x ? (a ?? b) : (c ?? d)", (1, 1)),
        ("x ?? (y = z ?? w)", (1, 1)),
        ("fn(a ?? b) ?? (() => c ?? d)", (2, 1)),
        ("a ?? (b || c)", (1,)),
        ("a + (b ?? c)", (1,)),
    ],
)
def test_other_operators_and_function_bodies_break_the_chain(
    expression: str, operators: tuple[int, ...]
) -> None:
    chains = _chains(f"const value = {expression};\n")
    assert tuple(chain.operators for chain in chains) == operators


def test_arrow_function_body_owns_an_independent_chain() -> None:
    chains = _chains("const value = fn() ?? (() => a ?? b ?? c);\n")
    assert tuple(chain.operators for chain in chains) == (1, 2)
    assert node_text(chains[1].node) == "a ?? b"


@pytest.mark.parametrize(
    ("code", "reported"),
    [
        ("const value = a ?? 0 ?? 0 ?? 0;\n", False),
        ("const value = a ?? 0 ?? 0 ?? 0 ?? 0;\n", True),
        ("const value = a ?? 0 ?? 0 ?? 0 ?? value;\n", False),
        ("const value = a ?? (0 as any) ?? 0 ?? 0 ?? 0;\n", False),
        ("const value = a ?? (0) ?? 0 ?? 0 ?? 0;\n", False),
        ("const value = a ?? null ?? undefined ?? null ?? undefined;\n", False),
        ("const value = a ?? b || c;\n", False),
        ("const value = a || b || c || d;\n", False),
        ("const value = a ? b : c;\n", False),
    ],
)
def test_fallback_requires_a_long_chain_of_bare_literal_defaults(code: str, reported: bool) -> None:
    assert bool(_flow_findings(code, Language.TYPESCRIPT)) is reported


def test_python_or_is_not_a_fallback_chain() -> None:
    assert _flow_findings("value = a or b or c or d\n", Language.PYTHON) == ()


@pytest.mark.parametrize(
    ("code", "reported"),
    [
        ("try:\n    work()\nexcept:\n    pass\n", True),
        ("try:\n    work()\nexcept ValueError:\n    pass\n", False),
        ("try:\n    work()\nexcept Exception:\n    raise\n", False),
        ("try:\n    work()\nexcept Exception as error:\n    raise error\n", False),
        ("try:\n    work()\nexcept Exception as error:\n    raise Other() from error\n", False),
        ("try:\n    work()\nexcept BaseException as error:\n    pass\n", True),
        ("try:\n    work()\nexcept (ValueError, Exception) as error:\n    pass\n", True),
        ("try:\n    work()\nexcept (ValueError, TypeError):\n    pass\n", False),
        (
            "try:\n    work()\nexcept Exception as error:\n"
            "    def retry():\n        raise error\n    retry()\n",
            False,
        ),
    ],
)
def test_python_wide_capture_requires_no_rethrow(code: str, reported: bool) -> None:
    assert bool(_flow_findings(code, Language.PYTHON)) is reported


@pytest.mark.parametrize(
    "capture",
    [
        "decimal.InvalidOperation",
        "decimal.InvalidOperation as error",
        "(ValueError)",
        "errors[0]",
        "module.Exception as error",
    ],
)
def test_python_unrecognized_capture_types_are_not_bare_handlers(capture: str) -> None:
    code = f"try:\n    work()\nexcept {capture}:\n    pass\n"
    assert _flow_findings(code, Language.PYTHON) == ()


def test_python_wide_tuple_alternative_still_reports_beside_unrecognized_members() -> None:
    code = "try:\n    work()\nexcept (Exception, module.X):\n    pass\n"
    assert _summary(_flow_findings(code, Language.PYTHON)) == [("flow.swallow", 3, "error")]


def test_python_worker_and_cli_sample_has_no_swallow_findings() -> None:
    assert _flow_findings(_PROPAGATING_SAMPLE, Language.PYTHON) == ()


def test_python_cli_handler_returning_nonzero_is_propagating() -> None:
    code = (
        "import sys\n"
        "def main() -> int:\n"
        "    try:\n"
        "        raise RuntimeError('startup failed')\n"
        "    except Exception:\n"
        "        print('fatal', file=sys.stderr)\n"
        "        return 2\n"
        "    return 0\n"
    )
    assert _flow_findings(code, Language.PYTHON) == ()


@pytest.mark.parametrize("exit_call", ["sys.exit(2)", 'sys.exit("fatal")'])
def test_python_handler_exiting_nonzero_is_propagating(exit_call: str) -> None:
    assert _flow_findings(_handler_source(exit_call), Language.PYTHON) == ()


def test_python_worker_flag_read_after_try_is_propagating() -> None:
    code = (
        "import queue\n"
        "def run_worker(q):\n"
        "    failed = False\n"
        "    try:\n"
        "        raise RuntimeError('backend failed')\n"
        "    except Exception:\n"
        "        failed = True\n"
        "    q.put(('error', None) if failed else ('done', 'ok'))\n"
    )
    assert _flow_findings(code, Language.PYTHON) == ()


@pytest.mark.parametrize(
    "code",
    [
        "try:\n    work()\nexcept Exception:\n    pass\n",
        "try:\n    work()\nexcept:\n    pass\n",
    ],
)
def test_python_passing_wide_handler_is_reported(code: str) -> None:
    assert bool(_flow_findings(code, Language.PYTHON)) is True


@pytest.mark.parametrize("statement", ["return", "return None", "return 0"])
def test_python_handler_returning_without_nonzero_integer_is_reported(
    statement: str,
) -> None:
    assert bool(_flow_findings(_handler_source(statement), Language.PYTHON)) is True


@pytest.mark.parametrize("statement", ["log.error('failed')", "print('failed')"])
def test_python_handler_only_logging_is_reported(statement: str) -> None:
    assert bool(_flow_findings(_handler_source(statement), Language.PYTHON)) is True


def test_python_failure_flag_without_later_read_is_reported() -> None:
    assert bool(_flow_findings(_handler_source("failed = True"), Language.PYTHON)) is True


def test_python_failure_flag_rewritten_without_read_is_reported() -> None:
    code = _handler_source("failed = True", after="failed = False")
    assert bool(_flow_findings(code, Language.PYTHON)) is True


@pytest.mark.parametrize(
    "after",
    [
        "for failed in items:\n    pass",
        "with open(path) as failed:\n    pass",
        "values = [0 for failed in items]",
        "value = (failed := compute())",
    ],
)
def test_python_failure_flag_used_only_as_write_target_is_reported(after: str) -> None:
    code = _handler_source("failed = True", after=after)
    assert bool(_flow_findings(code, Language.PYTHON)) is True


def test_python_failure_return_in_nested_function_is_not_evidence() -> None:
    code = _handler_source("def retry():\n    return 2\nretry()")
    assert bool(_flow_findings(code, Language.PYTHON)) is True


def test_python_process_exit_in_lambda_is_not_evidence() -> None:
    code = _handler_source("retry = lambda: sys.exit(1)\nretry()")
    assert bool(_flow_findings(code, Language.PYTHON)) is True


def test_python_failure_flag_assigned_in_class_body_is_not_evidence() -> None:
    code = _handler_source("class State:\n    failed = True", after="print(failed)")
    assert bool(_flow_findings(code, Language.PYTHON)) is True


@pytest.mark.parametrize(
    "after",
    [
        "def report():\n    return failed\nreport()",
        "report = lambda: failed\nreport()",
        "class Report:\n    value = failed",
    ],
)
def test_python_failure_flag_read_only_in_nested_scope_is_reported(after: str) -> None:
    code = _handler_source("failed = True", after=after)
    assert bool(_flow_findings(code, Language.PYTHON)) is True


def test_python_substitute_dictionary_assignment_is_reported() -> None:
    code = _handler_source("config = {}", after='return {"config": config}')
    assert bool(_flow_findings(code, Language.PYTHON)) is True


def test_python_substitute_list_assignment_read_in_later_try_is_reported() -> None:
    code = (
        "def run():\n"
        "    try:\n"
        "        work()\n"
        "    except Exception:\n"
        "        users = []\n"
        "    try:\n"
        "        total = sum(user for user in users)\n"
        "    except ValueError:\n"
        "        total = 0\n"
        "    return total\n"
    )
    assert _summary(_flow_findings(code, Language.PYTHON)) == [("flow.swallow", 4, "error")]


def test_python_zero_integer_assignment_read_later_is_reported() -> None:
    code = _handler_source("total = 0", after="return total")
    assert bool(_flow_findings(code, Language.PYTHON)) is True


def test_python_false_failure_flag_read_later_is_reported() -> None:
    code = _handler_source(
        "ok = False",
        after="if not ok:\n    raise RuntimeError('failed')",
    )
    assert bool(_flow_findings(code, Language.PYTHON)) is True


@pytest.mark.parametrize(
    ("statement", "reported"),
    [
        ("return 2", False),
        ("return -1", False),
        ("return +1", False),
        ("return -0", True),
        ("return 1 if failed else 0", True),
        ("return code", True),
        ("return EXIT_FAILURE", True),
        ("return (1)", True),
    ],
)
def test_python_return_propagation_recognition(statement: str, reported: bool) -> None:
    assert bool(_flow_findings(_handler_source(statement), Language.PYTHON)) is reported


@pytest.mark.parametrize(
    ("statement", "reported"),
    [
        ("sys.exit(1)", False),
        ("sys.exit(-1)", False),
        ('sys.exit("message")', False),
        ("sys.exit()", True),
        ("sys.exit(None)", True),
        ("sys.exit(0)", True),
        ("sys.exit(code)", True),
        ("sys.exit(code=1)", True),
        ("exit(1)", True),
        ("os._exit(1)", True),
    ],
)
def test_python_sys_exit_propagation_recognition(statement: str, reported: bool) -> None:
    assert bool(_flow_findings(_handler_source(statement), Language.PYTHON)) is reported


def test_python_failure_flag_read_after_module_try_is_propagating() -> None:
    code = "try:\n    work()\nexcept Exception:\n    failed = True\nprint(failed)\n"
    assert _flow_findings(code, Language.PYTHON) == ()


def test_python_failure_flag_read_in_later_if_is_propagating() -> None:
    code = (
        "try:\n    work()\nexcept Exception:\n    failed = True\nif failed:\n    print('failed')\n"
    )
    assert _flow_findings(code, Language.PYTHON) == ()


def test_python_failure_flag_read_only_in_else_is_reported() -> None:
    code = "try:\n    work()\nexcept Exception:\n    failed = True\nelse:\n    print(failed)\n"
    assert bool(_flow_findings(code, Language.PYTHON)) is True


def test_python_failure_flag_read_in_finally_is_propagating() -> None:
    code = "try:\n    work()\nexcept Exception:\n    failed = True\nfinally:\n    print(failed)\n"
    assert _flow_findings(code, Language.PYTHON) == ()


def test_python_failure_flag_exception_check_in_finally_is_propagating() -> None:
    code = (
        "try:\n"
        "    work()\n"
        "except Exception:\n"
        "    failed = True\n"
        "finally:\n"
        "    if failed:\n"
        "        raise\n"
    )
    assert _flow_findings(code, Language.PYTHON) == ()


def test_python_failure_flag_conditional_return_in_finally_is_propagating() -> None:
    code = (
        "def run():\n"
        "    try:\n"
        "        work()\n"
        "    except Exception:\n"
        "        failed = True\n"
        "    finally:\n"
        "        return 1 if failed else 0\n"
    )
    assert _flow_findings(code, Language.PYTHON) == ()


def test_python_failure_flag_read_outside_nearest_block_is_reported() -> None:
    code = (
        "def run():\n"
        "    if ready:\n"
        "        try:\n"
        "            work()\n"
        "        except Exception:\n"
        "            failed = True\n"
        "    print(failed)\n"
    )
    assert bool(_flow_findings(code, Language.PYTHON)) is True


def test_python_annotated_true_flag_is_observed_after_try() -> None:
    code = "try:\n    work()\nexcept Exception:\n    failed: bool = True\nprint(failed)\n"
    assert _flow_findings(code, Language.PYTHON) == ()


@pytest.mark.parametrize("name", ["failed", "other"])
def test_python_chained_true_assignment_is_observed(name: str) -> None:
    code = f"try:\n    work()\nexcept Exception:\n    failed = other = True\nprint({name})\n"
    assert _flow_findings(code, Language.PYTHON) == ()


def test_python_attribute_true_assignment_is_reported() -> None:
    code = (
        "class Worker:\n"
        "    def run(self):\n"
        "        try:\n"
        "            work()\n"
        "        except Exception:\n"
        "            self.failed = True\n"
        "        print(self.failed)\n"
    )
    assert bool(_flow_findings(code, Language.PYTHON)) is True


def test_python_augmented_failure_assignment_is_reported() -> None:
    code = _handler_source("failed += 1", after="print(failed)")
    assert bool(_flow_findings(code, Language.PYTHON)) is True


def test_python_walrus_true_assignment_is_reported() -> None:
    code = _handler_source("(failed := True)", after="print(failed)")
    assert bool(_flow_findings(code, Language.PYTHON)) is True


@pytest.mark.parametrize(
    "statement",
    [
        "failed, other = True, True",
        "[failed] = [True]",
        "failed[0] = True",
    ],
)
def test_python_unpacked_or_subscript_true_assignment_is_reported(statement: str) -> None:
    code = _handler_source(statement, after="print(failed)")
    assert bool(_flow_findings(code, Language.PYTHON)) is True


def test_python_rewritten_failure_flag_still_counts_as_read_after_try() -> None:
    code = _handler_source("failed = True", after="failed = False\nprint(failed)")
    assert _flow_findings(code, Language.PYTHON) == ()


@pytest.mark.parametrize(
    ("assignment", "observation"),
    [
        ("ok = False", "if not ok:\n    print('failed')"),
        ("failed = 1", "print(failed)"),
        ("failed = bool(value)", "print(failed)"),
    ],
)
def test_python_non_true_assignment_is_not_a_failure_flag(
    assignment: str, observation: str
) -> None:
    code = _handler_source(assignment, after=observation)
    assert bool(_flow_findings(code, Language.PYTHON)) is True


def test_python_nested_handler_reports_only_the_inner_swallow() -> None:
    code = (
        "def run():\n"
        "    try:\n"
        "        work()\n"
        "    except Exception:\n"
        "        try:\n"
        "            retry()\n"
        "        except Exception:\n"
        "            pass\n"
        "        raise\n"
    )
    assert _summary(_flow_findings(code, Language.PYTHON)) == [("flow.swallow", 7, "error")]


@pytest.mark.parametrize(
    ("body", "after"),
    [
        ("if should_stop():\n    return 2", ""),
        ("if should_stop():\n    sys.exit(1)", ""),
        ("if should_stop():\n    failed = True", "return failed"),
    ],
)
def test_python_nested_control_flow_propagation_is_recognized(body: str, after: str) -> None:
    code = _handler_source(body, after=after)
    assert _flow_findings(code, Language.PYTHON) == ()


def test_python_sibling_handler_without_failure_flag_is_reported() -> None:
    code = (
        "def run():\n"
        "    try:\n"
        "        work()\n"
        "    except Exception:\n"
        "        failed = True\n"
        "    except BaseException:\n"
        "        log(error)\n"
        "    print(failed)\n"
    )
    assert _summary(_flow_findings(code, Language.PYTHON)) == [("flow.swallow", 6, "error")]


def test_python_sibling_handlers_with_same_failure_flag_are_both_propagating() -> None:
    code = (
        "def run():\n"
        "    try:\n"
        "        work()\n"
        "    except Exception:\n"
        "        failed = True\n"
        "    except BaseException:\n"
        "        failed = True\n"
        "    print(failed)\n"
    )
    assert _flow_findings(code, Language.PYTHON) == ()


@pytest.mark.parametrize("statement", ["raise SystemExit(0)", "raise SystemExit"])
def test_python_system_exit_raise_remains_unreported(statement: str) -> None:
    assert _flow_findings(_handler_source(statement), Language.PYTHON) == ()


def test_python_malformed_integer_return_is_reported_without_crashing() -> None:
    code = _handler_source("return 09")
    assert bool(_flow_findings(code, Language.PYTHON)) is True


@pytest.mark.parametrize(
    "after",
    [
        "outcomes[failed] = result",
        "counters[failed] += 1",
        "outcomes[encode(failed)] = result",
        "for queue[failed] in items:\n    pass",
        "values = [1 for results[failed] in items]",
        "with open(path) as results[failed]:\n    pass",
        "del pending[failed]",
    ],
)
def test_python_failure_flag_read_in_subscript_or_target_base_is_propagating(
    after: str,
) -> None:
    code = _handler_source("failed = True", after=after)
    assert _flow_findings(code, Language.PYTHON) == ()


@pytest.mark.parametrize(
    "after",
    [
        "failed = compute()",
        "failed, other = compute(), 1",
        "[failed] = [compute()]",
        "del failed",
    ],
)
def test_python_failure_flag_in_binding_target_is_not_read(after: str) -> None:
    code = _handler_source("failed = True", after=after)
    assert bool(_flow_findings(code, Language.PYTHON)) is True


def _failure_flag_handler() -> str:
    return (
        "from contextlib import nullcontext\n"
        "failed = False\n"
        "other = 0\n"
        "cache = {True: 1}\n"
        "try:\n"
        '    int("bad")\n'
        "except Exception:\n"
        "    failed = True\n"
    )


@pytest.mark.parametrize(
    "statement",
    [
        "del failed, other",
        "del (failed)",
        "del (failed, other)",
        "del [failed, other]",
    ],
)
def test_python_failure_flag_in_delete_target_is_not_read(statement: str) -> None:
    code = _failure_flag_handler() + f"{statement}\n"
    assert _summary(_flow_findings(code, Language.PYTHON)) == [("flow.swallow", 7, "error")]


def test_python_failure_flag_read_in_deleted_subscript_is_propagating() -> None:
    code = _failure_flag_handler() + "del cache[failed], other\n"
    assert _flow_findings(code, Language.PYTHON) == ()


@pytest.mark.parametrize(
    "statement",
    [
        "with nullcontext((1, 2)) as (other, *failed):\n    pass",
        "with nullcontext((1, 2)) as [other, *failed]:\n    pass",
        "for other, *failed in items:\n    pass",
        "other, *failed = items",
    ],
)
def test_python_failure_flag_in_star_unpack_target_is_not_read(statement: str) -> None:
    code = _failure_flag_handler() + f"{statement}\n"
    assert _summary(_flow_findings(code, Language.PYTHON)) == [("flow.swallow", 7, "error")]


def test_python_failure_flag_read_in_star_unpack_subscript_is_propagating() -> None:
    code = (
        _failure_flag_handler() + "with nullcontext((1, 2)) as (other, *cache[failed]):\n    pass\n"
    )
    assert _flow_findings(code, Language.PYTHON) == ()


@pytest.mark.parametrize(
    ("after", "reported"),
    [
        ("match x:\n    case failed:\n        pass", True),
        ('match x:\n    case {"failure": failed}:\n        pass', True),
        ("match x:\n    case [*failed]:\n        pass", True),
        ("match x:\n    case _ as failed:\n        pass", True),
        ("match x:\n    case State.failed:\n        pass", True),
        ("match x:\n    case State(failed=True):\n        pass", True),
        ("match failed:\n    case _:\n        pass", False),
        ("match x:\n    case _ if failed:\n        pass", False),
    ],
)
def test_python_failure_flag_match_pattern_bindings_are_not_reads(
    after: str, reported: bool
) -> None:
    code = _handler_source("failed = True", after=after)
    assert bool(_flow_findings(code, Language.PYTHON)) is reported


@pytest.mark.parametrize(
    ("statement", "reported"),
    [
        ("return \\\n        2", False),
        ("sys.exit(\\\n        2)", False),
        ("return (2)", True),
    ],
)
def test_python_line_continuations_preserve_failure_propagation_evidence(
    statement: str, reported: bool
) -> None:
    code = _handler_source(statement)
    assert bool(_flow_findings(code, Language.PYTHON)) is reported


@pytest.mark.parametrize(
    "code",
    [
        "try:\n    work()\nexcept \\\n    Exception:\n    pass\n",
        "try:\n    work()\nexcept Exception \\\n    as error:\n    pass\n",
    ],
)
def test_python_line_continuations_in_handler_headers_preserve_wide_capture(
    code: str,
) -> None:
    assert _summary(_flow_findings(code, Language.PYTHON)) == [("flow.swallow", 3, "error")]


@pytest.mark.parametrize(
    "statement",
    ["return " + "-" * 1100 + "1", "sys.exit(" + "-" * 1100 + "1)"],
)
def test_python_long_unary_chain_completes_analysis_without_reporting_the_handler(
    statement: str,
) -> None:
    code = (
        "def run():\n"
        "    try:\n"
        "        work()\n"
        "    except Exception:\n"
        f"        {statement}\n"
        "try:\n"
        "    work()\n"
        "except Exception:\n"
        "    pass\n"
    )
    findings = _flow_findings(code, Language.PYTHON, _flow_only_policy())
    assert _summary(findings) == [("flow.swallow", 8, "error")]


@pytest.mark.parametrize(
    "after",
    [
        "print(obj.failed)",
        "print(failed=1)",
        "import failed",
        "global failed",
        "value: failed = 0",
    ],
)
def test_python_failure_flag_in_non_value_name_position_is_not_read(after: str) -> None:
    code = _handler_source("failed = True", after=after)
    assert bool(_flow_findings(code, Language.PYTHON)) is True


@pytest.mark.parametrize(
    ("code", "reported"),
    [
        (
            "class A { void run() { try { work(); } catch (Exception e) { log(e); } } }",
            True,
        ),
        (
            "class A { void run() { try { work(); } catch (Throwable e) { log(e); } } }",
            True,
        ),
        (
            "class A { void run() { try { work(); } "
            "catch (RuntimeException | Exception e) { log(e); } } }",
            True,
        ),
        (
            "class A { void run() { try { work(); } "
            "catch (IOException | SQLException e) { log(e); } } }",
            False,
        ),
        (
            "class A { void run() { try { work(); } catch (Exception e) { throw e; } } }",
            False,
        ),
        (
            "class A { void run() { try { work(); } "
            "catch (Exception e) { throw new RuntimeException(e); } } }",
            False,
        ),
    ],
)
def test_java_wide_capture_requires_no_rethrow(code: str, reported: bool) -> None:
    assert bool(_flow_findings(code, Language.JAVA)) is reported


@pytest.mark.parametrize(
    ("code", "reported"),
    [
        ("try { work() } catch (e) { log(e) }", True),
        ("try { work() } catch { log(1) }", True),
        ("try { work() } catch (e) { throw e }", False),
        ("promise.catch(() => null);", True),
        ("promise.catch(e => { log(e) });", True),
        ("promise.catch(unwrap);", False),
        ("promise.catch(e => { throw e });", False),
    ],
)
def test_javascript_capture_requires_no_rethrow(code: str, reported: bool) -> None:
    assert bool(_flow_findings(code, Language.JAVASCRIPT)) is reported


@pytest.mark.parametrize(
    "code",
    [
        "promise.catch(rethrow, () => null);",
        "promise.catch(null, () => null);",
        "promise.catch(e => { throw e; }, () => null);",
    ],
)
def test_javascript_catch_ignores_arguments_after_the_first(code: str) -> None:
    assert _flow_findings(code, Language.JAVASCRIPT) == ()


def test_javascript_catch_reports_first_inline_handler_with_extra_arguments() -> None:
    findings = _flow_findings("promise.catch(() => null, extra);", Language.JAVASCRIPT)
    assert _summary(findings) == [("flow.swallow", 1, "error")]


def test_javascript_catch_skips_a_comment_before_the_first_argument() -> None:
    findings = _flow_findings(
        "promise.catch(/* rejection handler */ () => null, extra);",
        Language.JAVASCRIPT,
    )
    assert _summary(findings) == [("flow.swallow", 1, "error")]


def test_go_registers_no_failure_flow_rules() -> None:
    code = "package sample\n\nfunc run() {\n\tif err := work(); err != nil {\n\t\treturn\n\t}\n}\n"
    assert _flow_findings(code, Language.GO) == ()


def test_each_analyzer_registers_only_the_flow_diagnostics_it_emits() -> None:
    registered = {
        analyzer.name: frozenset(rule for rule in analyzer.rule_ids if rule in _FLOW_RULES)
        for analyzer in builtin_analyzers()
    }
    assert registered == {
        "builtin.python": frozenset({"flow.swallow"}),
        "builtin.go": frozenset(),
        "builtin.javascript": _FLOW_RULES,
        "builtin.typescript": _FLOW_RULES,
        "builtin.tsx": _FLOW_RULES,
        "builtin.java": frozenset({"flow.swallow"}),
        "builtin.rust": frozenset(),
    }


def test_call_arguments_connect_coalescing_operators_into_one_chain() -> None:
    findings = _flow_findings("f(a ?? 0, b ?? 0, c ?? 0, d ?? 0);\n", Language.JAVASCRIPT)
    assert _summary(findings) == [("flow.fallback", 1, "error")]
    assert findings[0].message.startswith("The coalescing chain has 4 operators")


def test_object_literal_defaults_stay_out_of_the_surrounding_chain() -> None:
    findings = _flow_findings(
        "f(a ?? 0, { x: b ?? 0, y: c ?? 0, z: d ?? 0 });\n", Language.JAVASCRIPT
    )
    assert findings == ()


def test_tsx_reuses_the_javascript_capture_and_fallback_interpretation() -> None:
    code = "try { work(); } catch { log(1); }\nconst value = a ?? 0 ?? 0 ?? 0 ?? 0;\n"
    assert _summary(_flow_findings(code, Language.TSX)) == [
        ("flow.swallow", 1, "error"),
        ("flow.fallback", 2, "error"),
    ]


def test_python_and_java_have_no_fallback_diagnostic() -> None:
    python = _flow_findings("value = a or b or c or d\n", Language.PYTHON)
    java = _flow_findings("class A { Object value = a == null ? b : c; }", Language.JAVA)
    assert python == ()
    assert java == ()


def test_next_line_suppression_applies_to_swallow() -> None:
    code = (
        "try:\n"
        "    work()\n"
        "# pluvy: ignore-next-line flow.swallow -- Reviewed exception boundary.\n"
        "except Exception as error:\n"
        "    log(error)\n"
    )
    assert _flow_findings(code, Language.PYTHON) == ()


def test_next_line_suppression_applies_to_fallback() -> None:
    code = (
        "// pluvy: ignore-next-line flow.fallback -- Reviewed default chain.\n"
        "const value = a ?? 0 ?? 0 ?? 0 ?? 0;\n"
    )
    assert _flow_findings(code, Language.TYPESCRIPT) == ()


def test_each_diagnostic_has_its_own_suppression_target() -> None:
    code = (
        "// pluvy: ignore-next-line flow.swallow -- Reviewed exception boundary.\n"
        "try { work(); } catch { log(1); }\n"
        "const value = a ?? 0 ?? 0 ?? 0 ?? 0;\n"
    )
    assert _summary(_flow_findings(code, Language.TYPESCRIPT)) == [("flow.fallback", 3, "error")]


def test_configured_max_chain_is_inclusive() -> None:
    policy = Policy.model_validate_json('{"checkers":{"flow.handling":{"max_chain":2}}}')
    assert _flow_findings("const value = a ?? 0 ?? 0;\n", Language.TYPESCRIPT, policy) == ()
    reported = _flow_findings("const value = a ?? 0 ?? 0 ?? 0;\n", Language.TYPESCRIPT, policy)
    assert _summary(reported) == [("flow.fallback", 1, "error")]
    assert reported[0].message.startswith("The coalescing chain has 3 operators")


@pytest.mark.parametrize(
    "options",
    ['{"max_chain":0}', '{"max_chain":-1}', '{"max_chain":true}', '{"unknown":1}'],
)
def test_flow_handling_options_reject_invalid_values(options: str) -> None:
    with pytest.raises(ValidationError):
        Policy.model_validate_json('{"checkers":{"flow.handling":' + options + "}}")


def test_options_constructor_requires_a_positive_bound() -> None:
    with pytest.raises(ValidationError):
        FailureHandlingOptions(max_chain=0)


@pytest.mark.parametrize(
    ("code", "language"),
    [
        (
            "def run():\n    try:\n        work()\n    except Exception as error:\n        pass\n",
            Language.PYTHON,
        ),
        (
            "function run() {\n  try { work(); } catch (error) { log(1); }\n}\n",
            Language.JAVASCRIPT,
        ),
        (
            "class Sample {\n  void run() {\n"
            "    try { work(); } catch (Exception error) { }\n  }\n}\n",
            Language.JAVA,
        ),
    ],
)
def test_capture_bindings_are_not_parameters(code: str, language: Language) -> None:
    findings = tuple(
        finding for finding in _findings(code, language) if finding.rule == "unused.parameter"
    )
    assert findings == ()


def _write_project(root: Path, policy: str, source: str) -> None:
    (root / ".pluvy").mkdir()
    (root / ".pluvy/pluvy.json").write_text(policy)
    (root / "app.ts").write_text(source)


def test_cli_reports_error_severity_and_exit_status_for_a_swallowed_handler(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_project(
        tmp_path,
        "{}\n",
        "try { work(); } catch { log(1); }\n",
    )
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 1
    report = Report.model_validate_json(capsys.readouterr().out)
    findings = tuple(finding for finding in report.findings if finding.rule == "flow.swallow")
    assert len(findings) == 1
    assert findings[0].severity == "error"
    assert (findings[0].path, findings[0].line) == ("app.ts", 1)


def test_disabling_flow_handling_removes_both_diagnostics_and_reports_the_switch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_project(
        tmp_path,
        '{"checkers":{"flow.handling":{"enabled":false}}}\n',
        "try { work(); } catch { log(1); }\nconst value = a ?? 0 ?? 0 ?? 0 ?? 0;\n",
    )
    assert main(["--root", str(tmp_path), "--all", "--format", "json"]) == 0
    report = Report.model_validate_json(capsys.readouterr().out)
    assert report.findings == ()
    assert report.disabled_checkers == ("flow.handling",)
