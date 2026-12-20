"""Check-out records a submitted Attendance (a draft counts nowhere) and links the day's punches."""

import importlib
import sys
import types
import unittest
from datetime import date, datetime, timedelta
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
    utils.getdate = lambda v=None: (v.date() if isinstance(v, datetime) else v if isinstance(v, date)
                                    else date.fromisoformat(str(v)[:10]))
    utils.add_days = lambda v, n: utils.getdate(v) + timedelta(days=n)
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
    def _run(self, existing, status_doc=None, logs=LOGS, later=()):
        frappe, att = _load()

        def get_all(doctype, **kw):
            if doctype != "Employee Checkin":
                return existing
            return list(logs) if kw["filters"]["time"][1][0].startswith("2026-12-01") else list(later)

        frappe.get_all.side_effect = get_all
        doc = status_doc or MagicMock(name="doc")
        doc.name = "ATT-1"
        frappe.get_doc.return_value = doc
        doc.insert.return_value = doc
        with patch.object(att, "shift_for", return_value=None):
            name = att._upsert_attendance(EMPLOYEE, "2026-12-01")
        return frappe, doc, name

    def test_first_check_out_inserts_and_submits(self):
        frappe, doc, name = self._run([])
        self.assertEqual(name, "ATT-1")
        values = frappe.get_doc.call_args[0][0]
        self.assertEqual(values["status"], "Present")
        self.assertEqual(values["in_time"], LOGS[0].time)
        self.assertEqual(values["out_time"], LOGS[3].time)
        self.assertEqual(values["working_hours"], 8.5)  # 9:00-13:00 and 14:00-18:30: the break is not worked
        doc.submit.assert_called_once()
        frappe.db.set_value.assert_called_once_with(
            "Employee Checkin", {"name": ["in", ["CK1", "CK2", "CK3", "CK4"]]}, "attendance", "ATT-1", update_modified=False
        )

    def test_hours_are_paired_with_auto_checkout(self):
        """HR-EMP-00029 on 19-12-2026: 15:50-17:08 and 23:44-23:50 (auto check-out) is 1.40 h, not 8.00."""
        logs = [_Dict(name="A", log_type="IN", time=datetime(2026, 12, 1, 15, 50, 2)),
                _Dict(name="B", log_type="OUT", time=datetime(2026, 12, 1, 17, 8, 14)),
                _Dict(name="C", log_type="IN", time=datetime(2026, 12, 1, 23, 44, 14)),
                _Dict(name="D", log_type="OUT", time=datetime(2026, 12, 1, 23, 50))]
        frappe, _doc, _ = self._run([], logs=logs)
        values = frappe.get_doc.call_args[0][0]
        self.assertEqual((values["in_time"], values["out_time"], values["working_hours"]),
                         (logs[0].time, logs[3].time, 1.40))

    def test_a_session_past_midnight_is_closed_by_the_next_days_out(self):
        logs = [_Dict(name="A", log_type="IN", time=datetime(2026, 12, 1, 22, 0))]
        later = [_Dict(name="B", log_type="OUT", time=datetime(2026, 12, 2, 6, 30))]
        frappe, _doc, _ = self._run([], logs=logs, later=later)
        values = frappe.get_doc.call_args[0][0]
        self.assertEqual((values["out_time"], values["working_hours"]), (None, 8.5))
        # only the day's own punches are linked to its attendance
        self.assertEqual(frappe.db.set_value.call_args[0][1], {"name": ["in", ["A"]]})

    def test_an_unclosed_check_in_counts_nothing(self):
        frappe, _doc, _ = self._run([], logs=[_Dict(name="A", log_type="IN", time=datetime(2026, 12, 1, 9, 0))])
        self.assertEqual(frappe.get_doc.call_args[0][0]["working_hours"], 0)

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
    def test_open_check_ins_are_closed_at_2350_the_same_day(self):
        from datetime import date

        frappe, att = _load()
        frappe.db.sql.return_value = [_Dict(employee="HR-EMP-1", time=datetime(2026, 12, 2, 9, 5))]
        frappe.db.get_value.return_value = EMPLOYEE
        checkin = MagicMock()
        frappe.get_doc.return_value = checkin
        with (
            patch.object(att, "_record_attendance", return_value=("ATT-1", None)) as record,
            patch.object(att, "day_close_alerts", return_value={}) as alerts,
        ):
            result = att.auto_checkout(date(2026, 12, 2))
        alerts.assert_called_once()
        values = frappe.get_doc.call_args[0][0]
        self.assertEqual(values["log_type"], "OUT")
        self.assertEqual(values["time"], datetime(2026, 12, 2, 23, 50))
        self.assertEqual(values["device_id"], att.AUTO_CHECKOUT_DEVICE)
        checkin.insert.assert_called_once()
        record.assert_called_once()
        self.assertEqual(frappe.db.commit.call_count, 2)  # the employee, then the day's alerts
        self.assertEqual(result["checked_out"][0]["attendance"], "ATT-1")
        params = frappe.db.sql.call_args[0][1]
        self.assertEqual(params["end"], "2026-12-03 00:00:00")  # today's check-ins are included
        self.assertEqual(params["start"], "2026-11-25 00:00:00")

    def test_a_late_check_in_on_a_missed_day_closes_after_it(self):
        from datetime import date

        frappe, att = _load()
        frappe.db.sql.return_value = [_Dict(employee="HR-EMP-1", time=datetime(2026, 11, 30, 23, 55))]
        frappe.db.get_value.return_value = EMPLOYEE
        frappe.get_doc.return_value = MagicMock()
        with patch.object(att, "_record_attendance", return_value=("ATT-1", None)):
            att.auto_checkout(date(2026, 12, 2))
        self.assertEqual(frappe.get_doc.call_args[0][0]["time"], datetime(2026, 11, 30, 23, 55, 1))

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
        self.assertIn('"50 23 * * *": ["reckon_hrms.api.attendance.auto_checkout"]', hooks)



class LongDayAlertTests(unittest.TestCase):
    def test_alert_fires_once_when_the_limit_is_first_crossed(self):
        _f, att = _load()
        self.assertTrue(att.crosses_limit(0, 10.5, 10))
        self.assertTrue(att.crosses_limit(9.9, 10.01, 10))
        self.assertFalse(att.crosses_limit(10.5, 11, 10))  # already alerted earlier that day
        self.assertFalse(att.crosses_limit(0, 10, 10))  # exactly the limit is not over it
        self.assertFalse(att.crosses_limit(0, 14, 0))  # 0 turns the alert off

    def test_defaults_without_settings(self):
        frappe, att = _load()
        frappe.db.exists.return_value = None
        self.assertEqual(att.overtime_settings("Acme"), {"hours": 10.0, "employee": True, "manager": True, "extra": [],
                                                         "late_entry": True, "early_exit": True, "absent": True})

    def test_employee_manager_and_extra_addresses_are_emailed(self):
        frappe, att = _load()
        frappe.sendmail = MagicMock()
        settings = {"hours": 10.0, "employee": True, "manager": True, "extra": ["hr@acme.test"]}
        emails = {"HR-EMP-1": "afrina@acme.test", "HR-EMP-BOSS": "boss@acme.test"}
        frappe.db.get_value.side_effect = lambda dt, name, field, *a, **k: (
            "HR-EMP-BOSS" if field == "reports_to" else _Dict(user_id=emails.get(name)))
        with patch.object(att, "overtime_settings", return_value=settings):
            att._alert_long_day(EMPLOYEE, "2026-12-01", 0, 10.5)
        kwargs = frappe.sendmail.call_args.kwargs
        self.assertEqual(kwargs["recipients"], ["afrina@acme.test", "boss@acme.test", "hr@acme.test"])
        self.assertIn("10.50", kwargs["subject"])

    def test_manager_can_be_left_out_and_no_mail_below_limit(self):
        frappe, att = _load()
        frappe.sendmail = MagicMock()
        frappe.db.get_value.side_effect = lambda dt, name, field, *a, **k: (
            "HR-EMP-BOSS" if field == "reports_to" else _Dict(user_id=f"{name}@acme.test"))
        with patch.object(att, "overtime_settings", return_value={"hours": 10.0, "employee": True, "manager": False, "extra": []}):
            att._alert_long_day(EMPLOYEE, "2026-12-01", 0, 11)
            self.assertEqual(frappe.sendmail.call_args.kwargs["recipients"], ["HR-EMP-1@acme.test"])
            frappe.sendmail.reset_mock()
            att._alert_long_day(EMPLOYEE, "2026-12-01", 0, 8)
            frappe.sendmail.assert_not_called()

    def test_a_mail_failure_never_blocks_the_check_out(self):
        frappe, att = _load()
        with patch.object(att, "overtime_settings", side_effect=Exception("db down")):
            att._alert_long_day(EMPLOYEE, "2026-12-01", 0, 12)
        frappe.log_error.assert_called_once()



SHIFT = _Dict(name="General Shift", start_time="9:00:00", end_time="20:00:00", enable_late_entry_marking=1,
              late_entry_grace_period=60, enable_early_exit_marking=1, early_exit_grace_period=60, holiday_list="HL")


class GraceTimeTests(unittest.TestCase):
    def test_late_entry_counts_only_after_the_grace_time(self):
        _f, att = _load()
        start = datetime(2026, 12, 2, 9, 0)
        self.assertEqual(att.late_by(datetime(2026, 12, 2, 9, 45), start, 60), 0)  # inside grace
        self.assertEqual(att.late_by(datetime(2026, 12, 2, 10, 0), start, 60), 0)  # exactly the end of grace
        self.assertEqual(att.late_by(datetime(2026, 12, 2, 10, 15), start, 60), 15)
        self.assertEqual(att.late_by(datetime(2026, 12, 2, 10, 15, 20), start, 60), 16)  # a part minute counts
        self.assertEqual(att.late_by(datetime(2026, 12, 2, 11, 0), start, 60, enabled=False), 0)

    def test_early_exit_counts_only_before_the_grace_time(self):
        _f, att = _load()
        end = datetime(2026, 12, 2, 20, 0)
        self.assertEqual(att.early_by(datetime(2026, 12, 2, 19, 10), end, 60), 0)
        self.assertEqual(att.early_by(datetime(2026, 12, 2, 19, 0), end, 60), 0)
        self.assertEqual(att.early_by(datetime(2026, 12, 2, 18, 30), end, 60), 30)
        self.assertEqual(att.early_by(datetime(2026, 12, 2, 17, 0), end, 60, enabled=False), 0)

    def test_night_shift_ends_next_day(self):
        _f, att = _load()
        start, end = att.shift_window(datetime(2026, 12, 2).date(), "22:00:00", "06:00:00")
        self.assertEqual((start, end), (datetime(2026, 12, 2, 22, 0), datetime(2026, 12, 3, 6, 0)))

    def test_day_marks_feed_the_attendance(self):
        _f, att = _load()
        from datetime import date

        marks = att.day_marks(SHIFT, date(2026, 12, 2), datetime(2026, 12, 2, 10, 30), datetime(2026, 12, 2, 18, 0))
        self.assertEqual(marks, {"late_minutes": 30, "early_minutes": 60})
        self.assertEqual(att.day_marks(None, date(2026, 12, 2), datetime(2026, 12, 2, 23), None),
                         {"late_minutes": 0, "early_minutes": 0})


class LateAndDayAlertTests(unittest.TestCase):
    SETTINGS = {"hours": 10.0, "employee": True, "manager": True, "extra": [], "late_entry": True,  # noqa: RUF012
                "early_exit": True, "absent": True}

    def test_first_late_check_in_is_emailed(self):
        frappe, att = _load()
        frappe.db.count.return_value = 1
        with (
            patch.object(att, "overtime_settings", return_value=self.SETTINGS),
            patch.object(att, "shift_for", return_value=SHIFT),
            patch.object(att, "_notify") as notify,
        ):
            att._alert_late_entry(EMPLOYEE, datetime(2026, 12, 2, 10, 20))
            self.assertIn("20 minutes late", notify.call_args[0][2])
            notify.reset_mock()
            att._alert_late_entry(EMPLOYEE, datetime(2026, 12, 2, 9, 50))  # inside grace
            notify.assert_not_called()
            frappe.db.count.return_value = 2  # a second check-in that day
            att._alert_late_entry(EMPLOYEE, datetime(2026, 12, 2, 15, 0))
            notify.assert_not_called()

    def _close(self, logs, attendance=None, on_leave=False, settings=None):
        from datetime import date

        frappe, att = _load()
        frappe.db.sql.return_value = [_Dict(employee="HR-EMP-1")]
        frappe.db.get_value.return_value = _Dict(EMPLOYEE, date_of_joining=None)
        frappe.get_all.return_value = logs
        frappe.db.exists.return_value = attendance
        with (
            patch.object(att, "overtime_settings", return_value=settings or self.SETTINGS),
            patch.object(att, "shift_for", return_value=SHIFT),
            patch.object(att, "_on_leave_or_holiday", return_value=on_leave),
            patch.object(att, "_notify", return_value=True) as notify,
        ):
            sent = att.day_close_alerts(date(2026, 12, 2))
        return sent, notify

    def test_early_exit_is_emailed_at_day_close(self):
        sent, notify = self._close([_Dict(log_type="IN", time=datetime(2026, 12, 2, 9)),
                                    _Dict(log_type="OUT", time=datetime(2026, 12, 2, 17, 30), device_id=None)])
        self.assertEqual(sent, {"early_exit": 1, "absent": 0})
        self.assertIn("90 minutes early", notify.call_args[0][2])

    def test_automatic_check_out_is_not_an_early_exit(self):
        sent, notify = self._close([_Dict(log_type="IN", time=datetime(2026, 12, 2, 9)),
                                    _Dict(log_type="OUT", time=datetime(2026, 12, 2, 23, 50), device_id="Auto check-out")])
        self.assertEqual(sent, {"early_exit": 0, "absent": 0})
        notify.assert_not_called()

    def test_no_check_in_on_a_working_day_is_an_absence(self):
        sent, _n = self._close([])
        self.assertEqual(sent, {"early_exit": 0, "absent": 1})

    def test_leave_holiday_or_marked_attendance_is_not_an_absence(self):
        self.assertEqual(self._close([], on_leave=True)[0]["absent"], 0)
        self.assertEqual(self._close([], attendance="ATT-1")[0]["absent"], 0)
        off = dict(self.SETTINGS, absent=False)
        self.assertEqual(self._close([], settings=off)[0]["absent"], 0)


if __name__ == "__main__":
    unittest.main()
