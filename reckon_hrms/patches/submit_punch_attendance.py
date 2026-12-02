"""Submit the draft attendance that check-out used to leave behind, and link the day's punches to it.

Before this fix a check-out created the Attendance as a draft, which counts nowhere. Only drafts that
came from punches (they carry an in or out time) are touched; one that cannot be submitted (for
example a leave that day) is logged and left as a draft for HR.
"""

import frappe


def execute():
    from reckon_hrms.api.attendance import _upsert_attendance

    rows = frappe.get_all(
        "Attendance",
        filters={"docstatus": 0},
        or_filters=[["in_time", "is", "set"], ["out_time", "is", "set"]],
        fields=["employee", "attendance_date"],
        limit_page_length=0,
    )
    for row in rows:
        employee = frappe.db.get_value("Employee", row.employee, ["name", "company", "employee_name"], as_dict=True)
        if not employee:
            continue
        frappe.db.savepoint("reckon_submit_punch_attendance")
        try:
            _upsert_attendance(employee, row.attendance_date)
        except Exception:  # noqa: BLE001 - one bad day must not stop the rest
            frappe.db.rollback(save_point="reckon_submit_punch_attendance")
            frappe.log_error(title="Draft punch attendance not submitted", message=frappe.get_traceback())
            frappe.clear_messages()
