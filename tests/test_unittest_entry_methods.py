"""Behavioral contracts for unittest TestCase entry methods."""

import pytest

from pluvy.diagnostics import Finding
from pluvy.engine import check
from pluvy.policy.models import Policy
from pluvy.source import Language, Source


def _unused_functions(code: str) -> tuple[Finding, ...]:
    source = Source("tests/test_sample.py", code.encode(), Language.PYTHON)
    return tuple(
        finding for finding in check(source, Policy()) if finding.rule == "unused.function"
    )


@pytest.mark.parametrize(
    "code",
    [
        """import unittest


class TotalsTest(unittest.TestCase):
    def test_total(self):
        self.assertEqual(1 + 1, 2)
""",
        """import unittest as ut


class TotalsTest(ut.TestCase):
    def test_total(self):
        self.assertEqual(1 + 1, 2)
""",
        """from unittest import TestCase


class TotalsTest(TestCase):
    def test_total(self):
        self.assertEqual(1 + 1, 2)
""",
        """from unittest import TestCase as Case


class TotalsTest(Case):
    def test_total(self):
        self.assertEqual(1 + 1, 2)
""",
        """import unittest
from unittest import TestCase as Case


class TotalsTest(unittest.TestCase):
    def test_total(self):
        self.assertEqual(1 + 1, 2)


class CountTest(Case):
    def test_count(self):
        self.assertEqual(len("ab"), 2)
""",
        """from unittest import TestCase as Case


class CaseBase:
    pass


class TotalsTest(Case):
    def test_total(self):
        return 1 + 1
""",
        """import unittest
import unittest.mock

class ServiceTest(unittest.TestCase):
    def test_service(self) -> None:
        service = unittest.mock.Mock(return_value=3)
        self.assertEqual(service(), 3)
""",
        """import unittest.mock
import unittest

class ServiceTest(unittest.TestCase):
    def test_service(self) -> None:
        service = unittest.mock.Mock(return_value=3)
        self.assertEqual(service(), 3)
""",
        """import unittest as ut
import unittest.mock


class TotalsTest(ut.TestCase):
    def test_total(self):
        self.assertEqual(1 + 1, 2)
""",
        """from unittest import TestCase
from unittest.mock import patch


class TotalsTest(TestCase):
    def test_total(self):
        self.assertEqual(patch("builtins.len"), 2)
""",
    ],
    ids=[
        "import-unittest",
        "import-unittest-alias",
        "from-unittest-import-testcase",
        "from-unittest-import-testcase-alias",
        "combined-imports",
        "conflict-free-alias",
        "service-module-import-after-unittest",
        "service-module-import-before-unittest",
        "module-alias-with-submodule-import",
        "testcase-import-with-submodule-import",
    ],
)
def test_unittest_test_methods_are_external_entry_points(code: str) -> None:
    assert _unused_functions(code) == ()


@pytest.mark.parametrize(
    ("code", "line", "name"),
    [
        (
            """class Arithmetic:
    def test_total(self):
        return 1 + 1
""",
            2,
            "test_total",
        ),
        (
            """import unittest


class TotalsTest(unittest.TestCase):
    def check_total(self):
        return 1 + 1
""",
            5,
            "check_total",
        ),
        (
            """import unittest


class Base(unittest.TestCase):
    pass


class TotalsTest(Base):
    def test_total(self):
        return 1 + 1
""",
            9,
            "test_total",
        ),
        (
            """from unittest.case import TestCase


class TotalsTest(TestCase):
    def test_total(self):
        self.assertEqual(1 + 1, 2)
""",
            5,
            "test_total",
        ),
        (
            """import unittest as ut


class TotalsTest(unittest.TestCase):
    def test_total(self):
        return 1 + 1
""",
            5,
            "test_total",
        ),
        (
            """import unittest


class TotalsTest(unittest.TestCase):
    def test_a(self):
        self.assertEqual(1 + 1, 2)


class PlainTest:
    def test_b(self):
        return 1 + 1
""",
            10,
            "test_b",
        ),
        (
            """from unittest import TestCase as Case


class TotalsTest(TestCase):
    def test_total(self):
        return 1 + 1
""",
            5,
            "test_total",
        ),
        (
            """from unittest import TestCase as Case

class Actual(Case):
    def testTotal(self) -> None:
        self.assertEqual(1 + 1, 2)

class Case:
    pass

class Arithmetic(Case):
    def test_total(self) -> int:
        return 1 + 1
""",
            11,
            "test_total",
        ),
        (
            """class TestCase:
    pass
class Plain(TestCase):
    def test_before_import(self) -> int:
        return 1
from unittest import TestCase
class Real(TestCase):
    def test_after_import(self) -> int:
        return 2
""",
            4,
            "test_before_import",
        ),
        (
            """import unittest
class unittest:
    class TestCase:
        pass
class T(unittest.TestCase):
    def test_total(self) -> int:
        return 1
""",
            6,
            "test_total",
        ),
        (
            """from unittest import TestCase as Case
from other import Case
class T(Case):
    def test_total(self) -> int:
        return 1
""",
            4,
            "test_total",
        ),
        (
            """from unittest import TestCase as Case
Case = object
class T(Case):
    def test_total(self) -> int:
        return 1
""",
            4,
            "test_total",
        ),
        (
            """from unittest import TestCase as Case

@decorate
class Case:
    pass

class T(Case):
    def test_total(self) -> int:
        return 1
""",
            8,
            "test_total",
        ),
        (
            """if True:
    from unittest import TestCase
class T(TestCase):
    def test_total(self) -> int:
        return 1
""",
            4,
            "test_total",
        ),
    ],
    ids=[
        "plain-class-test-method",
        "testcase-non-test-helper",
        "indirect-testcase-subclass",
        "from-unittest-case-import",
        "wrong-module-alias-base",
        "mixed-testcase-and-plain-class",
        "original-testcase-name-after-alias",
        "later-class-shadowing-alias",
        "class-before-later-import",
        "module-alias-shadowed-by-class",
        "reimport-shadowing-testcase-alias",
        "assignment-shadowing-testcase-alias",
        "decorated-class-shadowing-alias",
        "nested-import-is-not-entry-evidence",
    ],
)
def test_non_entry_methods_stay_unused(code: str, line: int, name: str) -> None:
    findings = _unused_functions(code)
    assert [(finding.line, finding.rule) for finding in findings] == [(line, "unused.function")]
    assert f"'{name}'" in findings[0].message
