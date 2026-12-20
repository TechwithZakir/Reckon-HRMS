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
from frappe.utils import add_days, flt, getdate, now_datetime, nowdate

from reckon_hrms.geo import within_geofence
from reckon_hrms.punch_hours import day_hours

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


def _punch_values(logs, day, later=()) -> dict:
    """In and out are the day's first check-in and last check-out. Hours are the sum of the day's
    IN -> OUT pairs (reckon_hrms.punch_hours), so breaks are not counted; later holds the next day's
    punches, which close a session that crosses midnight."""
    ins = [row.time for row in logs if row.log_type == "IN"]
    outs = [row.time for row in logs if row.log_type == "OUT"]
    in_time = ins[0] if ins else None
    out_time = outs[-1] if outs else None
    return {"in_time": in_time, "out_time": out_time, "working_hours": day_hours([*logs, *later], day)}


def _upsert_attendance(employee: dict, day) -> str | None:
    """Record the day's attendance from its punches (first check-in, last check-out, paired hours), submitted.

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
    later = frappe.get_all(
        "Employee Checkin",
        filters={"employee": employee.name,
                 "time": ["between", [f"{add_days(day, 1)} 00:00:00", f"{add_days(day, 1)} 23:59:59"]]},
        fields=["name", "log_type", "time"],
        order_by="time asc",
    )
    values = _punch_values(logs, getdate(day), later)
    shift = shift_for(employee, day)
    marks = day_marks(shift, day, values["in_time"], values["out_time"])
    # Late entry and early exit are counted after the shift's grace time; they drive the deduction policy.
    values.update({"late_entry": int(bool(marks["late_minutes"])), "early_exit": int(bool(marks["early_minutes"]))})
    if shift:
        values["shift"] = shift.name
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


ALERT_FLAGS = ("notify_late_entry", "notify_early_exit", "notify_absent")


def overtime_settings(company: str) -> dict:
    """The company's attendance alert settings; without a record every alert is on (long day at 10 hours),
    for the employee and the reporting manager."""
    row = None
    if frappe.db.exists("DocType", "HRMS Attendance Settings"):
        meta_fields = {"overtime_alert_hours", "notify_employee", "notify_reporting_manager", "extra_recipients"}
        meta_fields |= {f for f in ALERT_FLAGS if frappe.db.has_column("HRMS Attendance Settings", f)}
        row = frappe.db.get_value("HRMS Attendance Settings", {"company": company}, sorted(meta_fields), as_dict=True)
    if not row:
        return {"hours": DEFAULT_OVERTIME_ALERT_HOURS, "employee": True, "manager": True, "extra": [],
                "late_entry": True, "early_exit": True, "absent": True}
    extra = [line.strip() for line in (row.extra_recipients or "").replace(",", "\n").splitlines() if "@" in line]
    flags = {key[len("notify_"):]: row.get(key) is None or bool(row.get(key)) for key in ALERT_FLAGS}
    return {"hours": flt(row.overtime_alert_hours), "employee": bool(row.notify_employee),
            "manager": bool(row.notify_reporting_manager), "extra": extra, **flags}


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


def _recipients(employee: dict, settings: dict) -> list[str]:
    """The employee, their Reports To manager and the extra addresses, as the company's settings say."""
    reports_to = frappe.db.get_value("Employee", employee.name, "reports_to")
    recipients = []
    if settings["employee"]:
        recipients.append(_employee_email(employee.name))
    if settings["manager"]:
        recipients.append(_employee_email(reports_to))
    return sorted({r for r in recipients + settings["extra"] if r})


def _notify(employee: dict, settings: dict, subject: str, message: str) -> bool:
    recipients = _recipients(employee, settings)
    if not recipients:
        return False
    frappe.sendmail(
        recipients=recipients, subject=subject,
        message=message + " " + _("This is an automatic notice from Reckon HRMS."),
        reference_doctype="Employee", reference_name=employee.name,
    )
    return True


def _alert_long_day(employee: dict, day, before, after) -> None:
    """Email the employee, their reporting manager and any extra address when the day passes the limit."""
    try:
        settings = overtime_settings(employee.company)
        if not crosses_limit(before, after, settings["hours"]):
            return
        hours = f"{flt(after):.2f}"
        _notify(
            employee, settings,
            _("Long working day: {0} worked {1} hours on {2}").format(employee.employee_name, hours, day),
            _("{0} checked in and out for a working time of {1} hours on {2}, above the {3}-hour limit set for {4}.").format(
                employee.employee_name, hours, day, f"{flt(settings['hours']):g}", employee.company),
        )
    except Exception:  # noqa: BLE001 - an alert must never block a check-out
        frappe.log_error(title="Long working day alert not sent", message=frappe.get_traceback())


# ---------- late entry, early exit and absence, measured against the employee's shift ----------


def _as_time_delta(value) -> timedelta:
    """A shift time as stored (timedelta from the database, or "HH:MM[:SS]") as a timedelta from midnight."""
    if isinstance(value, timedelta):
        return value
    if isinstance(value, time):
        return timedelta(hours=value.hour, minutes=value.minute, seconds=value.second)
    parts = [int(p) for p in str(value or "0").split(":")[:3]] + [0, 0]
    return timedelta(hours=parts[0], minutes=parts[1], seconds=parts[2])


def shift_window(day, start_time, end_time) -> tuple[datetime, datetime]:
    """The shift's start and end on ``day``; an end at or before the start is on the next day (night shift)."""
    midnight = datetime.combine(getdate(day), time())
    start = midnight + _as_time_delta(start_time)
    end = midnight + _as_time_delta(end_time)
    if end <= start:
        end += timedelta(days=1)
    return start, end


def late_by(in_time, shift_start, grace_minutes, enabled=True) -> int:
    """Minutes late after the grace time (0 when on time, within grace, or marking is off)."""
    if not enabled or not in_time:
        return 0
    allowed = shift_start + timedelta(minutes=int(grace_minutes or 0))
    if in_time <= allowed:
        return 0
    seconds = (in_time - allowed).total_seconds()
    return int(seconds // 60) + (1 if seconds % 60 else 0)


def early_by(out_time, shift_end, grace_minutes, enabled=True) -> int:
    """Minutes left early before the grace time (0 when on time, within grace, or marking is off)."""
    if not enabled or not out_time:
        return 0
    allowed = shift_end - timedelta(minutes=int(grace_minutes or 0))
    if out_time >= allowed:
        return 0
    seconds = (allowed - out_time).total_seconds()
    return int(seconds // 60) + (1 if seconds % 60 else 0)


SHIFT_FIELDS = ["name", "start_time", "end_time", "enable_late_entry_marking", "late_entry_grace_period",
                "enable_early_exit_marking", "early_exit_grace_period", "holiday_list"]


def shift_for(employee: dict, day):
    """The employee's shift that day: an active Shift Assignment, else their default shift, else the company's shift."""
    name = frappe.db.get_value(
        "Shift Assignment",
        {"employee": employee.name, "docstatus": 1, "status": "Active", "start_date": ["<=", day]},
        "shift_type",
        order_by="start_date desc",
    ) if frappe.db.exists("DocType", "Shift Assignment") else None
    if name:
        end = frappe.db.get_value("Shift Assignment", {"employee": employee.name, "docstatus": 1, "status": "Active",
                                                       "start_date": ["<=", day], "shift_type": name}, "end_date",
                                  order_by="start_date desc")
        if end and getdate(end) < getdate(day):
            name = None
    name = name or frappe.db.get_value("Employee", employee.name, "default_shift")
    if not name and frappe.db.has_column("Shift Type", "company"):
        name = frappe.db.get_value("Shift Type", {"company": employee.company}, "name", order_by="creation asc")
    if not name:
        return None
    return frappe.db.get_value("Shift Type", name, SHIFT_FIELDS, as_dict=True)


def day_marks(shift, day, in_time, out_time) -> dict:
    """Late entry and early exit for the day, each counted after the shift's grace time."""
    if not shift:
        return {"late_minutes": 0, "early_minutes": 0}
    start, end = shift_window(day, shift.start_time, shift.end_time)
    return {
        "late_minutes": late_by(in_time, start, shift.late_entry_grace_period, bool(shift.enable_late_entry_marking)),
        "early_minutes": early_by(out_time, end, shift.early_exit_grace_period, bool(shift.enable_early_exit_marking)),
    }


def _alert_late_entry(employee: dict, checkin_time) -> None:
    """On the day's first check-in: email when it is later than the shift start plus the grace time."""
    try:
        day = getdate(checkin_time)
        first = frappe.db.count("Employee Checkin", {
            "employee": employee.name, "log_type": "IN",
            "time": ["between", [f"{day} 00:00:00", f"{day} 23:59:59"]]})
        if first != 1:
            return
        settings = overtime_settings(employee.company)
        shift = shift_for(employee, day)
        minutes = day_marks(shift, day, checkin_time, None)["late_minutes"]
        if not (settings["late_entry"] and minutes):
            return
        start, _end = shift_window(day, shift.start_time, shift.end_time)
        _notify(
            employee, settings,
            _("Late entry: {0} checked in {1} minutes late on {2}").format(employee.employee_name, minutes, day),
            _("{0} checked in at {1}. The {2} starts at {3} with {4} minutes' grace.").format(
                employee.employee_name, checkin_time.strftime("%H:%M"), shift.name, start.strftime("%H:%M"),
                int(shift.late_entry_grace_period or 0)),
        )
    except Exception:  # noqa: BLE001 - an alert must never block a check-in
        frappe.log_error(title="Late entry alert not sent", message=frappe.get_traceback())


def _on_leave_or_holiday(employee: dict, day, shift) -> bool:
    if frappe.db.exists("Leave Application", {"employee": employee.name, "docstatus": 1, "status": "Approved",
                                              "from_date": ["<=", day], "to_date": [">=", day]}):
        return True
    holiday_list = (shift and shift.holiday_list) or frappe.db.get_value("Employee", employee.name, "holiday_list") \
        or frappe.db.get_value("Company", employee.company, "default_holiday_list")
    return bool(holiday_list and frappe.db.exists("Holiday", {"parent": holiday_list, "holiday_date": day}))


ABSENCE_LOOKBACK_DAYS = 30


def day_close_alerts(today=None) -> dict:
    """At the end of the day: email early exits and absences for employees who use check-in.

    Early exit: the day's last check-out was before the shift end less the grace time (an automatic
    check-out does not count). Absent: no check-in at all on a working day (not a holiday, no approved
    leave, no attendance marked) for an employee who checked in at least once in the last 30 days.
    """
    day = getdate(today or nowdate())
    sent = {"early_exit": 0, "absent": 0}
    since = day - timedelta(days=ABSENCE_LOOKBACK_DAYS)
    users = frappe.db.sql(
        """select distinct c.employee from `tabEmployee Checkin` c join `tabEmployee` e on e.name = c.employee
           where e.status = 'Active' and c.time >= %(since)s""",
        {"since": f"{since} 00:00:00"}, as_dict=True,
    )
    for row in users:
        try:
            employee = frappe.db.get_value("Employee", row.employee, ["name", "company", "employee_name", "date_of_joining"],
                                           as_dict=True)
            if not employee or (employee.date_of_joining and getdate(employee.date_of_joining) > day):
                continue
            settings = overtime_settings(employee.company)
            logs = frappe.get_all(
                "Employee Checkin",
                filters={"employee": employee.name, "time": ["between", [f"{day} 00:00:00", f"{day} 23:59:59"]]},
                fields=["log_type", "time", "device_id"], order_by="time asc")
            shift = shift_for(employee, day)
            if logs:
                outs = [log for log in logs if log.log_type == "OUT"]
                last = outs[-1] if outs else None
                if not (settings["early_exit"] and last and last.device_id != AUTO_CHECKOUT_DEVICE):
                    continue
                minutes = day_marks(shift, day, None, last.time)["early_minutes"]
                if minutes:
                    _start, end = shift_window(day, shift.start_time, shift.end_time)
                    if _notify(employee, settings,
                               _("Early exit: {0} left {1} minutes early on {2}").format(employee.employee_name, minutes, day),
                               _("{0} checked out at {1}. The {2} ends at {3} with {4} minutes' grace.").format(
                                   employee.employee_name, last.time.strftime("%H:%M"), shift.name, end.strftime("%H:%M"),
                                   int(shift.early_exit_grace_period or 0))):
                        sent["early_exit"] += 1
                continue
            if not settings["absent"] or not shift:
                continue
            if frappe.db.exists("Attendance", {"employee": employee.name, "attendance_date": day, "docstatus": ["<", 2]}):
                continue
            if _on_leave_or_holiday(employee, day, shift):
                continue
            if _notify(employee, settings,
                       _("Absent: {0} did not check in on {1}").format(employee.employee_name, day),
                       _("{0} has no check-in on {1}, a working day of the {2}, and no approved leave.").format(
                           employee.employee_name, day, shift.name)):
                sent["absent"] += 1
        except Exception:  # noqa: BLE001 - one employee must not stop the rest
            frappe.log_error(title="Attendance day alert not sent", message=frappe.get_traceback())
    return sent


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
    if log_type == "IN":
        _as_system(_alert_late_entry, employee, checkin.time)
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
    alerts = {}
    try:
        alerts = day_close_alerts(today)  # early exits and absences, after everyone is checked out
        frappe.db.commit()
    except Exception:  # noqa: BLE001 - the check-outs above are already saved
        frappe.log_error(title="Attendance day alerts failed", message=frappe.get_traceback())
    return {"checked_out": done, "failed": failed, "alerts": alerts}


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
