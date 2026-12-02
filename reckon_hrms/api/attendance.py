"""Geo-tagged check-in and check-out, and bulk attendance for HR.

The employee is always the logged-in user's own active employee record. Check-in and check-out
are accepted only inside the company's office geofence (HRMS Office Location). Bulk marking is
limited to HR and admin roles, and to employees the caller can already see (company scoped).
"""

from __future__ import annotations

import math
from datetime import datetime, time, timedelta

import frappe
from frappe import _
from frappe.utils import flt, getdate, now_datetime, nowdate

from reckon_hrms.geo import within_geofence

PUNCH_TYPES = ("IN", "OUT")
ATTENDANCE_STATUSES = ("Present", "Absent", "Half Day", "On Leave", "Work From Home")
BULK_ROLES = ("HR Manager", "System Manager")


def _my_employee():
    user = frappe.session.user
    if user in {"Guest"}:
        frappe.throw(_("Sign in to check in."), frappe.PermissionError)
    employee = frappe.db.get_value(
        "Employee", {"user_id": user, "status": "Active"}, ["name", "company", "employee_name", "branch"], as_dict=True
    )
    if not employee:
        frappe.throw(_("No active employee record is linked to your login."), frappe.PermissionError)
    return employee


def _office_for(company: str, branch: str | None):
    """The employee's branch location. Without one, the company's first Office Location."""
    fields = ["latitude", "longitude", "radius_m"]
    if branch:
        office = frappe.db.get_value("HRMS Office Location", {"company": company, "branch": branch}, fields, as_dict=True)
        if office:
            return office
    return frappe.db.get_value("HRMS Office Location", {"company": company}, fields, as_dict=True,
                               order_by="creation asc")


def _check_geofence(company: str, latitude, longitude, branch: str | None = None) -> dict:
    office = _office_for(company, branch)
    if not office:
        return {"geofence": False}
    inside, distance = within_geofence(latitude, longitude, office.latitude, office.longitude, office.radius_m)
    if not inside:
        if math.isinf(distance):
            frappe.throw(_("Turn on location access so we can confirm you are at the office."))
        frappe.throw(_("You are {0} m from the office. Check-in is allowed within {1} m.").format(
            round(distance), int(office.radius_m or 150)))
    return {"geofence": True, "distance_m": round(distance)}


# Statuses a punch may refresh; a submitted On Leave or Absent marked by HR is left as it is.
PUNCH_STATUSES = ("Present", "Half Day", "Work From Home")


def _punch_values(logs) -> dict:
    """In, out and hours from the day's punches: first check-in, last check-out."""
    ins = [row.time for row in logs if row.log_type == "IN"]
    outs = [row.time for row in logs if row.log_type == "OUT"]
    in_time = ins[0] if ins else None
    out_time = outs[-1] if outs else None
    hours = round((out_time - in_time).total_seconds() / 3600, 2) if in_time and out_time and out_time > in_time else 0
    return {"in_time": in_time, "out_time": out_time, "working_hours": hours}


def _upsert_attendance(employee: dict, day) -> str | None:
    """Record the day's attendance from its first check-in and last check-out, submitted.

    A draft Attendance counts nowhere (attendance reports, payroll, the employee's own view), so the
    record is submitted on check-out. A later check-out the same day refreshes its times. The day's
    punches are linked to it, as HRMS does for auto attendance.
    """
    logs = frappe.get_all(
        "Employee Checkin",
        filters={"employee": employee.name, "time": ["between", [f"{day} 00:00:00", f"{day} 23:59:59"]]},
        fields=["name", "log_type", "time"],
        order_by="time asc",
    )
    values = _punch_values(logs)
    existing = frappe.get_all(
        "Attendance",
        filters={"employee": employee.name, "attendance_date": day, "docstatus": ["<", 2]},
        fields=["name", "docstatus", "status"],
        order_by="docstatus desc, creation asc",
        limit_page_length=1,
    )
    row = existing[0] if existing else None
    before = 0
    if row and row.docstatus == 1:
        if row.status not in PUNCH_STATUSES:
            return row.name  # HR marked the day (leave, absent): the punch does not overrule it
        doc = frappe.get_doc("Attendance", row.name)
        before = flt(doc.get("working_hours"))
        doc.db_set(values, update_modified=True)
    elif row:
        doc = frappe.get_doc("Attendance", row.name)
        before = flt(doc.get("working_hours"))
        doc.update({"status": "Present", **values})
        doc.save(ignore_permissions=True)
        doc.submit()
    else:
        doc = frappe.get_doc({
            "doctype": "Attendance", "employee": employee.name, "employee_name": employee.employee_name,
            "attendance_date": day, "company": employee.company, "status": "Present", **values,
        }).insert(ignore_permissions=True)
        doc.submit()
    names = [log.name for log in logs]
    if names:
        frappe.db.set_value("Employee Checkin", {"name": ["in", names]}, "attendance", doc.name, update_modified=False)
    _alert_long_day(employee, day, before, values["working_hours"])
    return doc.name


DEFAULT_OVERTIME_ALERT_HOURS = 10.0


def overtime_settings(company: str) -> dict:
    """The company's long-day alert settings; without a record the alert is on at 10 hours for both people."""
    row = None
    if frappe.db.exists("DocType", "HRMS Attendance Settings"):
        row = frappe.db.get_value(
            "HRMS Attendance Settings", {"company": company},
            ["overtime_alert_hours", "notify_employee", "notify_reporting_manager", "extra_recipients"], as_dict=True,
        )
    if not row:
        return {"hours": DEFAULT_OVERTIME_ALERT_HOURS, "employee": True, "manager": True, "extra": []}
    extra = [line.strip() for line in (row.extra_recipients or "").replace(",", "\n").splitlines() if "@" in line]
    return {"hours": flt(row.overtime_alert_hours), "employee": bool(row.notify_employee),
            "manager": bool(row.notify_reporting_manager), "extra": extra}


def crosses_limit(before, after, limit) -> bool:
    """True once per day: when this check-out takes the hours above the limit for the first time."""
    return bool(limit) and flt(limit) > 0 and flt(before) <= flt(limit) < flt(after)


def _employee_email(name: str | None) -> str | None:
    if not name:
        return None
    row = frappe.db.get_value("Employee", name, ["user_id", "prefered_email", "company_email", "personal_email"], as_dict=True)
    if not row:
        return None
    for value in (row.prefered_email, row.user_id, row.company_email, row.personal_email):
        if value and "@" in value:
            return value
    return None


def _alert_long_day(employee: dict, day, before, after) -> None:
    """Email the employee, their reporting manager and any extra address when the day passes the limit."""
    try:
        settings = overtime_settings(employee.company)
        if not crosses_limit(before, after, settings["hours"]):
            return
        reports_to = frappe.db.get_value("Employee", employee.name, "reports_to")
        recipients = []
        if settings["employee"]:
            recipients.append(_employee_email(employee.name))
        if settings["manager"]:
            recipients.append(_employee_email(reports_to))
        recipients = sorted({r for r in recipients + settings["extra"] if r})
        if not recipients:
            return
        hours = f"{flt(after):.2f}"
        frappe.sendmail(
            recipients=recipients,
            subject=_("Long working day: {0} worked {1} hours on {2}").format(employee.employee_name, hours, day),
            message=_(
                "{0} checked in and out for a working time of {1} hours on {2}, above the {3}-hour limit set "
                "for {4}. This is an automatic notice from Reckon HRMS."
            ).format(employee.employee_name, hours, day, f"{flt(settings['hours']):g}", employee.company),
            reference_doctype="Employee", reference_name=employee.name,
        )
    except Exception:  # noqa: BLE001 - an alert must never block a check-out
        frappe.log_error(title="Long working day alert not sent", message=frappe.get_traceback())


def _record_attendance(employee: dict, day) -> tuple[str | None, str | None]:
    """The check-out is kept even when the attendance cannot be recorded (for example an approved leave that day)."""
    frappe.db.savepoint("reckon_punch_attendance")
    try:
        return _upsert_attendance(employee, day), None
    except Exception as exc:  # noqa: BLE001 - reported to the employee, logged for HR
        frappe.db.rollback(save_point="reckon_punch_attendance")
        frappe.log_error(title="Check-out attendance not recorded", message=frappe.get_traceback())
        frappe.clear_messages()
        return None, str(exc) or exc.__class__.__name__


@frappe.whitelist(methods=["GET"])
def my_status() -> dict:
    employee = _my_employee()
    last = frappe.db.get_value(
        "Employee Checkin", {"employee": employee.name}, ["log_type", "time"], order_by="time desc, creation desc", as_dict=True
    )
    today_open = bool(last and last.log_type == "IN" and getdate(last.time) == getdate(nowdate()))
    return {"employee": employee.name, "employee_name": employee.employee_name,
            "checked_in": today_open, "last_punch": str(last.time) if last else None,
            "last_type": last.log_type if last else None}


def _as_system(fn, *args):
    """Run a write as Administrator. The caller's identity is already verified by _my_employee,
    and the tenant hooks would otherwise reject self-service writes for users without an assignment row."""
    user = frappe.session.user
    frappe.set_user("Administrator")
    try:
        return fn(*args)
    finally:
        frappe.set_user(user)


def _insert_checkin(employee, log_type: str, lat, lon):
    return frappe.get_doc({
        "doctype": "Employee Checkin", "employee": employee.name, "log_type": log_type,
        "time": now_datetime(), "latitude": lat, "longitude": lon, "skip_auto_attendance": 1,
    }).insert(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def punch(log_type: str, latitude: float | None = None, longitude: float | None = None) -> dict:
    if log_type not in PUNCH_TYPES:
        frappe.throw(_("Choose check-in or check-out."))
    employee = _my_employee()
    lat = flt(latitude) if latitude not in (None, "") else None
    lon = flt(longitude) if longitude not in (None, "") else None
    geo = _check_geofence(employee.company, lat, lon, employee.get("branch"))

    last = frappe.db.get_value(
        "Employee Checkin", {"employee": employee.name}, "log_type", order_by="time desc, creation desc"
    )
    if last == log_type:
        frappe.throw(_("You are already checked {0}.").format("in" if log_type == "IN" else "out"))

    checkin = _as_system(_insert_checkin, employee, log_type, lat, lon)
    attendance, attendance_error = (
        _as_system(_record_attendance, employee, getdate(checkin.time)) if log_type == "OUT" else (None, None)
    )
    result = {"log_type": log_type, "checkin": checkin.name, "attendance": attendance, **geo}
    if attendance_error:
        result["attendance_error"] = attendance_error
    return result


AUTO_CHECKOUT_DEVICE = "Auto check-out"
AUTO_CHECKOUT_LOOKBACK_DAYS = 7
# The daily job runs at this time (site time zone) and closes the day there, before midnight.
AUTO_CHECKOUT_TIME = time(23, 50)


def open_days(today) -> list[dict]:
    """Employees whose latest punch is a check-in from today or earlier (within the look-back window)."""
    start = getdate(today) - timedelta(days=AUTO_CHECKOUT_LOOKBACK_DAYS)
    return frappe.db.sql(
        """
        select c.employee, c.time
        from `tabEmployee Checkin` c
        join (select employee, max(time) as latest from `tabEmployee Checkin` group by employee) m
            on m.employee = c.employee and m.latest = c.time
        where c.log_type = 'IN' and c.time >= %(start)s and c.time < %(end)s
        """,
        {"start": f"{start} 00:00:00", "end": f"{getdate(today) + timedelta(days=1)} 00:00:00"},
        as_dict=True,
    )


def auto_checkout(today=None) -> dict:
    """Daily at 23:50: check out everyone still checked in, at 23:50 of their check-in day, and record attendance.

    A day the job missed (server down) is closed at 23:50 of that day the next time it runs; a check-in
    made after 23:50 on such a day is closed one second after it.

    Runs from the scheduler as the system. Each employee is committed on their own, so one failure does
    not undo the others.
    """
    today = getdate(today or nowdate())
    done, failed = [], []
    for row in open_days(today):
        employee = frappe.db.get_value("Employee", row.employee, ["name", "company", "employee_name"], as_dict=True)
        if not employee:
            continue
        day = getdate(row.time)
        try:
            frappe.get_doc({
                "doctype": "Employee Checkin", "employee": employee.name, "log_type": "OUT",
                "time": max(datetime.combine(day, AUTO_CHECKOUT_TIME), row.time + timedelta(seconds=1)),
                "device_id": AUTO_CHECKOUT_DEVICE,
                "skip_auto_attendance": 1,
            }).insert(ignore_permissions=True)
            attendance, error = _record_attendance(employee, day)
            frappe.db.commit()
            done.append({"employee": employee.name, "day": str(day), "attendance": attendance, "error": error})
        except Exception:  # noqa: BLE001 - one employee must not stop the rest
            frappe.db.rollback()
            frappe.log_error(title="Auto check-out failed", message=frappe.get_traceback())
            failed.append(employee.name)
    return {"checked_out": done, "failed": failed}


@frappe.whitelist(methods=["POST"])
def bulk_mark(attendance_date: str | None = None, status: str = "Present", employees: list | str | None = None) -> dict:
    roles = set(frappe.get_roles())
    is_admin = any(r.startswith("Reckon HRMS Admin - ") for r in roles)
    if not (roles & set(BULK_ROLES) or is_admin):
        frappe.throw(_("Only HR managers can mark attendance for others."), frappe.PermissionError)
    if status not in ATTENDANCE_STATUSES:
        frappe.throw(_("Unknown attendance status."))
    day = getdate(attendance_date or nowdate())

    if isinstance(employees, str):
        employees = frappe.parse_json(employees)
    visible = set(frappe.get_list("Employee", filters={"status": "Active"}, pluck="name", limit_page_length=0))
    targets = sorted(visible if not employees else visible & set(employees))

    created, skipped = 0, 0
    for name in targets:
        if frappe.db.exists("Attendance", {"employee": name, "attendance_date": day, "docstatus": 0}):
            skipped += 1
            continue
        row = frappe.db.get_value("Employee", name, ["employee_name", "company"], as_dict=True)
        frappe.get_doc({
            "doctype": "Attendance", "employee": name, "employee_name": row.employee_name,
            "attendance_date": day, "status": status, "company": row.company,
        }).insert(ignore_permissions=True)
        created += 1
    return {"date": str(day), "status": status, "created": created, "skipped": skipped}
