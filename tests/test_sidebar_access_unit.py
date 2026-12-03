"""The left menu hides Frappe's auto items, and a menu report is kept only for roles that can run it."""

import sys
import types
import unittest

stub = types.ModuleType("frappe")
stub.db = types.SimpleNamespace(exists=lambda *a, **k: True)
sys.modules.setdefault("frappe", stub)

from reckon_hrms import report_access  # noqa: E402
from reckon_hrms.patches import desk_menu_arrangement as arrange  # noqa: E402


def key_of(item):
    if item.get("link_to") or item.get("url"):
        return "|".join(item.get(f) or "" for f in ("type", "link_type", "link_to", "url", "filters"))
    return item.get("key") or f"{item.get('type')}|{item.get('label')}"


class HiddenBaseRowsTests(unittest.TestCase):
    def setUp(self):
        self.items = arrange._sidebar_items()
        self.base = [
            {"type": "Link", "label": "Home", "link_type": "Workspace", "link_to": "Reckon HRMS"},
            {"type": "Link", "label": "HRMS Attendance Settings", "link_type": "DocType", "link_to": "HRMS Attendance Settings"},
            {"type": "Section Break", "label": "Reports"},
            {"type": "Link", "label": "Check-in and Attendance", "link_type": "Report", "link_to": "Check-in and Attendance", "child": 1},
            {"type": "Section Break", "label": "Pages"},
            {"type": "Link", "label": "Monthly payroll payout", "link_type": "Page", "link_to": "reckon-hrms-payout", "child": 1},
        ]
        self.hidden = arrange.hidden_base_rows(self.items, self.base, key_of)

    def test_auto_home_and_headings_are_hidden(self):
        labels = [row["label"] for row in self.hidden]
        self.assertEqual(labels, ["Home", "Reports", "Pages", "Monthly payroll payout"])
        self.assertTrue(all(row["hidden"] == 1 and row["added"] == 0 for row in self.hidden))

    def test_menu_rows_are_not_hidden(self):
        hidden_keys = {row["key"] for row in self.hidden}
        self.assertNotIn(key_of(self.base[1]), hidden_keys)  # Attendance Settings is in the menu
        self.assertNotIn(key_of(self.base[3]), hidden_keys)  # so is the check-in report, under Time & Attendance

    def test_report_sits_under_time_and_attendance(self):
        order = [(i["type"], i["label"]) for i in self.items]
        start = order.index(("Section Break", "Time & Attendance"))
        end = next(n for n in range(start + 1, len(order)) if order[n][0] == "Section Break")
        self.assertIn(("Link", "Check-in and Attendance"), order[start:end])

    def test_heading_rows_keep_their_key(self):
        reports = next(row for row in self.hidden if row["label"] == "Reports")
        self.assertEqual(reports["key"], "Section Break|Reports")
        self.assertNotIn("link_to", reports)


class ReportAccessTests(unittest.TestCase):
    def test_only_level_zero_report_rows_count(self):
        perms = [{"role": "HR Manager", "report": 1, "permlevel": 0}, {"role": "Employee", "report": 0, "permlevel": 0},
                 {"role": "HR User", "report": 1, "permlevel": 1}]
        self.assertEqual(report_access.reporting_roles(perms), {"HR Manager"})

    def test_roles_that_cannot_report_are_dropped_in_order(self):
        keep = report_access.roles_to_keep(["HR Manager", "Employee", "Payroll Manager"], {"Payroll Manager", "HR Manager"})
        self.assertEqual(keep, ["HR Manager", "Payroll Manager"])

    def test_a_listed_role_is_never_added_to(self):
        self.assertEqual(report_access.roles_to_keep(["Employee"], {"HR Manager"}), [])

    def test_a_report_with_no_roles_is_limited_to_the_roles_that_can_report(self):
        self.assertEqual(report_access.roles_to_keep([], {"HR User", "HR Manager"}), ["HR Manager", "HR User"])


if __name__ == "__main__":
    unittest.main()
