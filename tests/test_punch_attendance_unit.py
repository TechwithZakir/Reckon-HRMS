"""Check-out records a submitted Attendance (a draft counts nowhere) and links the day's punches."""

import importlib
import sys
import types
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch


class _Dict(dict):
    __getattr__ = dict.get


def _frappe():
    frappe = types.ModuleType("frappe")
    frappe._ = lambda text: text
    frappe._dict = _Dict
    frappe.whitelist = lambda *a, **k: (lambda fn: fn)
    frappe.throw = MagicMock(side_effect=Exception)
    frappe.PermissionError = PermissionError
    frappe.get_all = MagicMock()
    frappe.get_doc = MagicMock()
    frappe.db = MagicMock()
    frappe.log_error = MagicMock()
    frappe.get_traceback = MagicMock(return_value="tb")
    frappe.clear_messages = MagicMock()
    utils = types.ModuleType("frappe.utils")
    utils.flt = lambda v: float(v or 0)
    utils.getdate = lambda v=None: v
    utils.now_datetime = datetime.now
    utils.nowdate = lambda: "2026-12-01"
    frappe.utils = utils
    return frappe


def _load():
    frappe = _frappe()
    geo = types.ModuleType("reckon_hrms.geo")
    geo.within_geofence = MagicMock()
    mods = {"frappe": frappe, "frappe.utils": frappe.utils, "reckon_hrms.geo": geo}
    with patch.dict(sys.modules, mods):
        sys.modules.pop("reckon_hrms.api.attendance", None)
        module = importlib.import_module("reckon_hrms.api.attendance")
    module.frappe = frappe
    return frappe, module


EMPLOYEE = _Dict(name="HR-EMP-1", company="Acme", employee_name="Afrina")
LOGS = [
    _Dict(name="CK1", log_type="IN", time=datetime(2026, 12, 1, 9, 0)),
    _Dict(name="CK2", log_type="OUT", time=datetime(2026, 12, 1, 13, 0)),
    _Dict(name="CK3", log_type="IN", time=datetime(2026, 12, 1, 14, 0)),
    _Dict(name="CK4", log_type="OUT", time=datetime(2026, 12, 1, 18, 30)),
]


class PunchAttendanceTests(unittest.TestCase):
    def _run(self, existing, status_doc=None):
        frappe, att = _load()
        frappe.get_all.side_effect = lambda doctype, **kw: LOGS if doctype == "Employee Checkin" else existing
        doc = status_doc or MagicMock(name="doc")
        doc.name = "ATT-1"
        frappe.get_doc.return_value = doc
        doc.insert.return_value = doc
        name = att._upsert_attendance(EMPLOYEE, "2026-12-01")
        return frappe, doc, name

    def test_first_check_out_inserts_and_submits(self):
        frappe, doc, name = self._run([])
        self.assertEqual(name, "ATT-1")
        values = frappe.get_doc.call_args[0][0]
        self.assertEqual(values["status"], "Present")
        self.assertEqual(values["in_time"], LOGS[0].time)
        self.assertEqual(values["out_time"], LOGS[3].time)
        self.assertEqual(values["working_hours"], 9.5)
        doc.submit.assert_called_once()
        frappe.db.set_value.assert_called_once_with(
            "Employee Checkin", {"name": ["in", ["CK1", "CK2", "CK3", "CK4"]]}, "attendance", "ATT-1", update_modified=False
        )

    def test_an_old_draft_is_updated_and_submitted(self):
        _frappe_mod, doc, _ = self._run([_Dict(name="ATT-1", docstatus=0, status="Present")])
        doc.save.assert_called_once()
        doc.submit.assert_called_once()

    def test_a_submitted_day_gets_its_times_refreshed(self):
        _frappe_mod, doc, _ = self._run([_Dict(name="ATT-1", docstatus=1, status="Present")])
        doc.db_set.assert_called_once()
        self.assertEqual(doc.db_set.call_args[0][0]["out_time"], LOGS[3].time)
        doc.submit.assert_not_called()

    def test_leave_marked_by_hr_is_not_overruled(self):
        frappe, doc, name = self._run([_Dict(name="ATT-9", docstatus=1, status="On Leave")])
        self.assertEqual(name, "ATT-9")
        doc.db_set.assert_not_called()
        frappe.db.set_value.assert_not_called()

    def test_attendance_failure_keeps_the_check_out(self):
        frappe, att = _load()
        with patch.object(att, "_upsert_attendance", side_effect=Exception("Employee is on leave")):
            name, error = att._record_attendance(EMPLOYEE, "2026-12-01")
        self.assertIsNone(name)
        self.assertEqual(error, "Employee is on leave")
        frappe.db.rollback.assert_called_once_with(save_point="reckon_punch_attendance")
        frappe.log_error.assert_called_once()



class AutoCheckoutTests(unittest.TestCase):
    def test_open_check_ins_are_closed_at_midnight_with_attendance(self):
        from datetime import date

        frappe, att = _load()
        frappe.db.sql.return_value = [_Dict(employee="HR-EMP-1", time=datetime(2026, 12, 1, 9, 5))]
        frappe.db.get_value.return_value = EMPLOYEE
        checkin = MagicMock()
        frappe.get_doc.return_value = checkin
        with patch.object(att, "_record_attendance", return_value=("ATT-1", None)) as record:
            result = att.auto_checkout(date(2026, 12, 2))
        values = frappe.get_doc.call_args[0][0]
        self.assertEqual(values["log_type"], "OUT")
        self.assertEqual(values["time"], datetime(2026, 12, 1, 23, 59, 59))
        self.assertEqual(values["device_id"], att.AUTO_CHECKOUT_DEVICE)
        checkin.insert.assert_called_once()
        record.assert_called_once()
        frappe.db.commit.assert_called_once()
        self.assertEqual(result["checked_out"][0]["attendance"], "ATT-1")
        params = frappe.db.sql.call_args[0][1]
        self.assertEqual(params["today"], "2026-12-02 00:00:00")
        self.assertEqual(params["start"], "2026-11-25 00:00:00")

    def test_one_failure_does_not_stop_the_others(self):
        from datetime import date

        frappe, att = _load()
        frappe.db.sql.return_value = [_Dict(employee="A", time=datetime(2026, 12, 1, 9)),
                                      _Dict(employee="B", time=datetime(2026, 12, 1, 9))]
        frappe.db.get_value.side_effect = lambda dt, name, *a, **k: _Dict(name=name, company="Acme", employee_name=name)
        bad = MagicMock()
        bad.insert.side_effect = Exception("boom")
        frappe.get_doc.side_effect = [bad, MagicMock()]
        with patch.object(att, "_record_attendance", return_value=("ATT-B", None)):
            result = att.auto_checkout(date(2026, 12, 2))
        self.assertEqual(result["failed"], ["A"])
        self.assertEqual([r["employee"] for r in result["checked_out"]], ["B"])
        frappe.db.rollback.assert_called_once()

    def test_job_is_scheduled_after_midnight(self):
        import pathlib

        hooks = (pathlib.Path(__file__).resolve().parents[1] / "reckon_hrms" / "hooks.py").read_text(encoding="utf-8")
        self.assertIn('"1 0 * * *": ["reckon_hrms.api.attendance.auto_checkout"]', hooks)


if __name__ == "__main__":
    unittest.main()
