"""Recompute working hours of attendance recorded from punches: the sum of IN -> OUT pairs.

Check-out used to store first check-in to last check-out, so a day with a break counted the break
(15:50-17:08 plus 23:44-23:50 was stored as 8.00 instead of 1.40). Only submitted days whose status
a punch may set (Present, Half Day, Work From Home) and that carry an in time are touched, and only
working_hours changes: no alerts are sent and late entry, early exit and status stay as they are.
"""

import frappe
from frappe.utils import add_days, flt, getdate

from reckon_hrms.api.attendance import PUNCH_STATUSES
from reckon_hrms.punch_hours import day_hours


def execute():
    rows = frappe.get_all(
        "Attendance",
        filters={"docstatus": 1, "status": ["in", PUNCH_STATUSES], "in_time": ["is", "set"]},
        fields=["name", "employee", "attendance_date", "working_hours"],
        limit_page_length=0,
    )
    for row in rows:
        day = getdate(row.attendance_date)
        logs = frappe.get_all(
            "Employee Checkin",
            filters={"employee": row.employee,
                     "time": ["between", [f"{day} 00:00:00", f"{add_days(day, 1)} 23:59:59"]]},
            fields=["log_type", "time"],
            order_by="time asc",
            limit_page_length=0,
        )
        hours = day_hours(logs, day)
        if abs(hours - flt(row.working_hours)) >= 0.005:
            frappe.db.set_value("Attendance", row.name, "working_hours", hours, update_modified=False)
