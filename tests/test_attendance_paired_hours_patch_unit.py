"""The patch recomputes stored attendance hours as paired IN -> OUT time and touches nothing else."""

import importlib
import sys
import types
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import MagicMock, patch


class _Dict(dict):
    __getattr__ = dict.get


def _load(attendance_rows, checkins):
    frappe = types.ModuleType("frappe")
    frappe.get_all = MagicMock(side_effect=lambda doctype, **kw: attendance_rows if doctype == "Attendance" else checkins)
    frappe.db = MagicMock()
    utils = types.ModuleType("frappe.utils")
    utils.getdate = lambda v: v if isinstance(v, date) else date.fromisoformat(str(v)[:10])
    utils.add_days = lambda v, n: utils.getdate(v) + timedelta(days=n)
    utils.flt = lambda v: float(v or 0)
    frappe.utils = utils
    att = types.ModuleType("reckon_hrms.api.attendance")
    att.PUNCH_STATUSES = ("Present", "Half Day", "Work From Home")
    name = "reckon_hrms.patches.attendance_paired_hours"
    with patch.dict(sys.modules, {"frappe": frappe, "frappe.utils": utils, "reckon_hrms.api.attendance": att}):
        sys.modules.pop(name, None)
        module = importlib.import_module(name)
    return frappe, module


LOGS = [_Dict(log_type="IN", time=datetime(2026, 12, 19, 15, 50, 2)),
        _Dict(log_type="OUT", time=datetime(2026, 12, 19, 17, 8, 14)),
        _Dict(log_type="IN", time=datetime(2026, 12, 19, 23, 44, 14)),
        _Dict(log_type="OUT", time=datetime(2026, 12, 19, 23, 50))]


class PatchTests(unittest.TestCase):
    def test_a_stored_first_in_last_out_is_corrected(self):
        frappe, patch_mod = _load([_Dict(name="ATT-1", employee="E", attendance_date="2026-12-19", working_hours=8.0)], LOGS)
        patch_mod.execute()
        frappe.db.set_value.assert_called_once_with("Attendance", "ATT-1", "working_hours", 1.40, update_modified=False)

    def test_a_correct_day_is_left_alone(self):
        frappe, patch_mod = _load([_Dict(name="ATT-1", employee="E", attendance_date="2026-12-19", working_hours=1.4)], LOGS)
        patch_mod.execute()
        frappe.db.set_value.assert_not_called()


if __name__ == "__main__":
    unittest.main()
