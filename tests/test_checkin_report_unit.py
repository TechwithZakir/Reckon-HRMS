"""Check-in and Attendance report: who sees what, the date range, and the day rows."""

import importlib
import sys
import types
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import MagicMock, patch


class _Dict(dict):
    __getattr__ = dict.get


def _load():
    frappe = types.ModuleType("frappe")
    frappe._ = lambda text: text
    frappe._dict = _Dict
    frappe.whitelist = lambda *a, **k: (lambda fn: fn)
    frappe.throw = MagicMock(side_effect=ValueError)
    frappe.PermissionError = PermissionError
    utils = types.ModuleType("frappe.utils")
    utils.getdate = lambda v=None: v if isinstance(v, date) else date.fromisoformat(str(v)[:10])
    utils.add_days = lambda v, n: utils.getdate(v) + timedelta(days=n)
    utils.flt = lambda v: float(v or 0)
    utils.get_first_day = lambda v: utils.getdate(v).replace(day=1)
    utils.nowdate = lambda: "2026-12-02"
    frappe.utils = utils
    name = "reckon_hrms.reckon_hrms.report.check_in_and_attendance.check_in_and_attendance"
    with patch.dict(sys.modules, {"frappe": frappe, "frappe.utils": utils}):
        sys.modules.pop(name, None)
        module = importlib.import_module(name)
    module.frappe = frappe
    return frappe, module


EMP = _Dict(name="HR-EMP-1", employee_name="Afrina", department="Sales")
SHIFT = _Dict(name="General Shift")


def marks(shift, day, first_in, last_out):
    return {"late_minutes": 15 if first_in and first_in.hour >= 10 else 0,
            "early_minutes": 30 if last_out and last_out.hour < 19 else 0}


class ReportScopeTests(unittest.TestCase):
    def test_only_hr_and_company_admins_see_everyone(self):
        _f, rep = _load()
        self.assertTrue(rep.is_report_admin(["HR Manager"]))
        self.assertTrue(rep.is_report_admin(["Reckon HRMS Admin - Acme Ltd"]))
        self.assertTrue(rep.is_report_admin(["System Manager"]))
        self.assertFalse(rep.is_report_admin(["Employee", "Employee Self Service", "Reckon HRMS Employee"]))
        self.assertFalse(rep.is_report_admin(["Reckon HRMS User - Acme Ltd", "Employee"]))

    def test_an_employee_gets_only_their_own_record(self):
        frappe, rep = _load()
        frappe.session = _Dict(user="afrina@acme.test")
        frappe.db = MagicMock()
        frappe.db.get_value.return_value = EMP
        frappe.get_list = MagicMock()
        self.assertEqual(rep._employees(_Dict(employee="HR-EMP-OTHER"), admin=False), [EMP])
        frappe.get_list.assert_not_called()  # the employee filter of an employee is ignored
        self.assertEqual(frappe.db.get_value.call_args[0][1], {"user_id": "afrina@acme.test"})

    def test_an_admin_lists_through_the_tenant_rules(self):
        frappe, rep = _load()
        frappe.get_list = MagicMock(return_value=[EMP])
        rep._employees(_Dict(department="Sales", employee="HR-EMP-1"), admin=True)
        self.assertEqual(frappe.get_list.call_args.kwargs["filters"], {"department": "Sales", "name": "HR-EMP-1"})

    def test_admins_see_employee_columns_employees_do_not(self):
        _f, rep = _load()
        self.assertIn("employee_name", [c["fieldname"] for c in rep.columns(True)])
        self.assertNotIn("employee_name", [c["fieldname"] for c in rep.columns(False)])


class ReportRowTests(unittest.TestCase):
    def test_date_range_is_checked(self):
        _f, rep = _load()
        self.assertEqual(len(rep.date_range("2026-12-01", "2026-12-02")), 2)
        with self.assertRaises(ValueError):
            rep.date_range("2026-12-02", "2026-12-01")
        with self.assertRaises(ValueError):
            rep.date_range("2026-01-01", "2026-12-31")

    def test_first_in_last_out_marks_and_status(self):
        _f, rep = _load()
        d1, d2, d3 = date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)
        checkins = {
            (EMP.name, d1): [_Dict(log_type="IN", time=datetime(2026, 12, 1, 10, 15)),
                             _Dict(log_type="OUT", time=datetime(2026, 12, 1, 13, 0)),
                             _Dict(log_type="IN", time=datetime(2026, 12, 1, 14, 0)),
                             _Dict(log_type="OUT", time=datetime(2026, 12, 1, 18, 0))],
            (EMP.name, d2): [_Dict(log_type="IN", time=datetime(2026, 12, 2, 9, 30))],
        }
        attendance = {(EMP.name, d1): _Dict(name="ATT-1", status="Present", docstatus=1)}
        rows = rep.build_rows([EMP], [d1, d2, d3], checkins, attendance, lambda e, d: SHIFT, marks)
        self.assertEqual(len(rows), 2)  # the empty day is left out
        first = rows[0]
        self.assertEqual((first["first_in"], first["last_out"], first["working_hours"]), ("10:15", "18:00", 7.75))
        self.assertEqual((first["late_minutes"], first["early_minutes"], first["punches"]), (15, 30, 4))
        self.assertEqual((first["status"], first["attendance"]), ("Present", "ATT-1"))
        self.assertEqual(rows[1]["status"], "Checked in")
        with_empty = rep.build_rows([EMP], [d1, d2, d3], checkins, attendance, lambda e, d: SHIFT, marks, include_empty=True)
        self.assertEqual(with_empty[2]["status"], "No check-in")

    def test_summary_counts(self):
        _f, rep = _load()
        rows = [{"first_in": "10:15", "late_minutes": 15, "early_minutes": 0, "working_hours": 7.75},
                {"first_in": "09:00", "late_minutes": 0, "early_minutes": 30, "working_hours": 8},
                {"first_in": None, "late_minutes": 0, "early_minutes": 0, "working_hours": 0}]
        values = {s["label"]: s["value"] for s in rep.summary(rows)}
        self.assertEqual(values, {"Days checked in": 2, "Late entries": 1, "Early exits": 1, "Hours worked": 15.75})


if __name__ == "__main__":
    unittest.main()
