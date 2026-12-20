"""A month filter nobody has filled in yet.

Left to itself ``getdate("-01")`` fills the missing parts from today, so a blank filter used to
return the current month's figures as though they had been asked for. Opening a screen should say
nothing; acting on a month should say the field is empty.
"""

import ast
import types
import unittest
from datetime import date, timedelta
from pathlib import Path

API = Path(__file__).resolve().parents[1] / "reckon_hrms" / "api"


class Thrown(Exception):
    """Stands in for what frappe.throw raises, keeping the message and the dialog title."""

    def __init__(self, message, title=None):
        super().__init__(message)
        self.message, self.title = message, title


def _add_months(value: date, count: int) -> date:
    month = value.month - 1 + count
    return date(value.year + month // 12, month % 12 + 1, 1)


def load(filename: str, name: str = "_month_bounds"):
    """Run one helper on its own: real date arithmetic, and a frappe whose throw raises."""

    def throw(message, title=None, exc=None):
        raise Thrown(message, title)

    def getdate(text):
        return date.fromisoformat(text)  # raises ValueError exactly where frappe's would throw

    namespace = {
        "frappe": types.SimpleNamespace(throw=throw, ValidationError=Thrown),
        "_": lambda text: text,
        "getdate": getdate,
        "get_first_day": lambda d: d.replace(day=1),
        "get_last_day": lambda d: _add_months(d, 1) - timedelta(days=1),
        "add_months": _add_months,
    }
    source = (API / filename).read_text(encoding="utf-8")
    node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module([node], []), filename, "exec"), namespace)  # noqa: S102
    return namespace[name]


class BlankMonthTests(unittest.TestCase):
    def test_the_payout_sheet_gets_nothing_to_show_rather_than_an_error(self):
        bounds = load("payout.py")
        for blank in ("", "   ", None):
            self.assertEqual(bounds(blank, required=False), (None, None), repr(blank))

    def test_acting_on_a_blank_month_names_the_missing_field(self):
        for filename, call in (("payout.py", {}), ("payroll_run.py", {})):
            bounds = load(filename)
            with self.assertRaises(Thrown) as caught:
                bounds("", **call)
            self.assertEqual(caught.exception.message, "Choose a month.", filename)
            self.assertEqual(caught.exception.title, "Month is required", filename)

    def test_a_month_that_is_filled_in_but_wrong_still_says_so(self):
        for filename in ("payout.py", "payroll_run.py"):
            with self.assertRaises(Thrown) as caught:
                load(filename)("not-a-month")
            self.assertEqual(caught.exception.message, "Choose a month as YYYY-MM.", filename)

    def test_a_real_month_is_unchanged(self):
        self.assertEqual(load("payout.py")("2026-12"), (date(2026, 12, 1), date(2027, 1, 1)))
        self.assertEqual(load("payroll_run.py")("2026-12"), (date(2026, 12, 1), date(2026, 12, 31)))


class WhichCallersAskForItTests(unittest.TestCase):
    """The split is the point: it has to stay wired to the right endpoints."""

    def test_the_screen_that_opens_is_the_only_one_that_tolerates_a_blank(self):
        source = (API / "payout.py").read_text(encoding="utf-8")
        tolerant = [line.strip() for line in source.splitlines() if "_month_bounds(" in line and "def " not in line]
        self.assertEqual(len(tolerant), 2, tolerant)
        self.assertEqual(sum("required=False" in line for line in tolerant), 1, tolerant)

    def test_starting_a_run_never_tolerates_a_blank(self):
        source = (API / "payroll_run.py").read_text(encoding="utf-8")
        self.assertNotIn("required=False", source)
