"""Check-in and Attendance: one row per employee per day with first check-in, last check-out, hours,
late entry and early exit (after the shift's grace time) and the attendance status.

Hours are the sum of the day's IN -> OUT pairs, not first check-in to last check-out, so a break
between two sessions is not counted. The punches are read in time order:

- an IN opens a session and the next OUT closes it; the pair counts on the day of its IN, so a
  pair that crosses midnight counts in full on the day it started;
- an OUT with no open session (consecutive OUTs, or a day that starts with an OUT) is ignored;
- an IN while a session is open restarts the session from the later IN (consecutive INs), so a
  forgotten check-out never stretches over the next check-in;
- an IN with no OUT counts nothing until something closes it. The 23:50 auto check-out is a real
  OUT punch, so the session it closes counts up to 23:50;
- a pair longer than MAX_PAIR_HOURS is not counted: it is a missed check-out, not work.

An employee sees only their own days. HR and company admins see every employee of their company
(the platform's tenant rules limit the Employee list to the company).
"""

from __future__ import annotations

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import add_days, flt, get_first_day, getdate, nowdate

MAX_DAYS = 92
MAX_PAIR_HOURS = 24
ADMIN_ROLES = frozenset({"Administrator", "System Manager", "HR Manager", "HR User", "Payroll Manager",
                         "Reckon HRMS Manager"})
ADMIN_ROLE_PREFIX = "Reckon HRMS Admin"


def is_report_admin(roles) -> bool:
    """HR staff and company admins see everyone; anyone else only their own days."""
    roles = set(roles or ())
    return bool(roles & ADMIN_ROLES) or any(r.startswith(ADMIN_ROLE_PREFIX) for r in roles)


def date_range(from_date, to_date) -> list:
    start, end = getdate(from_date), getdate(to_date)
    if end < start:
        frappe.throw(_("From Date must be on or before To Date."))
    if (end - start).days + 1 > MAX_DAYS:
        frappe.throw(_("Choose at most {0} days.").format(MAX_DAYS))
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def _employees(filters, admin: bool) -> list[dict]:
    fields = ["name", "employee_name", "department", "company", "status"]
    if not admin:
        row = frappe.db.get_value("Employee", {"user_id": frappe.session.user}, fields, as_dict=True)
        if not row:
            frappe.throw(_("No employee record is linked to your login."), frappe.PermissionError)
        return [row]
    conditions = {}
    for key in ("company", "department"):
        if filters.get(key):
            conditions[key] = filters[key]
    if filters.get("employee"):
        conditions["name"] = filters["employee"]
    # get_list applies the tenant rules, so a company admin never lists another company's people.
    return frappe.get_list("Employee", filters=conditions, fields=fields, order_by="employee_name asc",
                           limit_page_length=0)


def _time(value):
    return value.strftime("%H:%M") if value else None


def paired_seconds(logs) -> dict:
    """Seconds worked per day from IN -> OUT pairs, keyed by the date of each pair's IN.

    logs are one employee's punches; they are sorted here. See the module docstring for the rules.
    """
    worked = {}
    opened = None
    for log in sorted(logs, key=lambda row: row.time):
        if log.log_type == "IN":
            opened = log.time  # a second IN restarts the open session
        elif log.log_type == "OUT" and opened is not None:
            seconds = (log.time - opened).total_seconds()
            if 0 < seconds <= MAX_PAIR_HOURS * 3600:
                day = getdate(opened)
                worked[day] = worked.get(day, 0) + seconds
            opened = None
    return worked


def build_rows(employees, days, checkins, attendance, shift_of, marks_of, include_empty=False) -> list[dict]:
    """Rows for each employee and day; days with no check-in and no attendance only when asked."""
    rows = []
    punches_of = {}
    for (name, _day), logs in checkins.items():
        punches_of.setdefault(name, []).extend(logs)
    for emp in employees:
        worked = paired_seconds(punches_of.get(emp.name, []))
        for day in days:
            logs = checkins.get((emp.name, day), [])
            att = attendance.get((emp.name, day))
            if not logs and not att and not include_empty:
                continue
            ins = [log.time for log in logs if log.log_type == "IN"]
            outs = [log.time for log in logs if log.log_type == "OUT"]
            first_in, last_out = (ins[0] if ins else None), (outs[-1] if outs else None)
            hours = round(worked.get(day, 0) / 3600, 2)
            shift = shift_of(emp, day)
            marks = marks_of(shift, day, first_in, last_out)
            if att:
                status = att.status if att.docstatus == 1 else _("{0} (draft)").format(att.status)
            elif logs:
                status = _("Checked in") if not last_out else _("Present (not recorded)")
            else:
                status = _("No check-in")
            rows.append({
                "date": day, "employee": emp.name, "employee_name": emp.employee_name, "department": emp.department,
                "shift": shift.name if shift else None, "first_in": _time(first_in), "last_out": _time(last_out),
                "working_hours": hours, "late_minutes": marks["late_minutes"], "early_minutes": marks["early_minutes"],
                "punches": len(logs), "auto_checkout": int(any(getattr(log, "device_id", None) == "Auto check-out" for log in logs)),
                "status": status, "attendance": att.name if att else None,
            })
    return rows


def summary(rows) -> list[dict]:
    present = sum(1 for r in rows if r["first_in"])
    return [
        {"label": _("Days checked in"), "value": present, "indicator": "Blue", "datatype": "Int"},
        {"label": _("Late entries"), "value": sum(1 for r in rows if r["late_minutes"]), "indicator": "Orange", "datatype": "Int"},
        {"label": _("Early exits"), "value": sum(1 for r in rows if r["early_minutes"]), "indicator": "Orange", "datatype": "Int"},
        {"label": _("Hours worked"), "value": round(sum(flt(r["working_hours"]) for r in rows), 2), "indicator": "Green",
         "datatype": "Float"},
    ]


def columns(admin: bool) -> list[dict]:
    cols = [{"fieldname": "date", "label": _("Date"), "fieldtype": "Date", "width": 100}]
    if admin:
        cols += [
            {"fieldname": "employee", "label": _("Employee"), "fieldtype": "Link", "options": "Employee", "width": 120},
            {"fieldname": "employee_name", "label": _("Name"), "fieldtype": "Data", "width": 170},
            {"fieldname": "department", "label": _("Department"), "fieldtype": "Link", "options": "Department", "width": 140},
        ]
    cols += [
        {"fieldname": "shift", "label": _("Shift"), "fieldtype": "Link", "options": "Shift Type", "width": 120},
        {"fieldname": "first_in", "label": _("Check In"), "fieldtype": "Data", "width": 85},
        {"fieldname": "last_out", "label": _("Check Out"), "fieldtype": "Data", "width": 85},
        {"fieldname": "working_hours", "label": _("Hours"), "fieldtype": "Float", "precision": 2, "width": 80},
        {"fieldname": "late_minutes", "label": _("Late (min)"), "fieldtype": "Int", "width": 90},
        {"fieldname": "early_minutes", "label": _("Early Exit (min)"), "fieldtype": "Int", "width": 115},
        {"fieldname": "punches", "label": _("Punches"), "fieldtype": "Int", "width": 80},
        {"fieldname": "auto_checkout", "label": _("Auto Check-out"), "fieldtype": "Check", "width": 110},
        {"fieldname": "status", "label": _("Status"), "fieldtype": "Data", "width": 150},
        {"fieldname": "attendance", "label": _("Attendance"), "fieldtype": "Link", "options": "Attendance", "width": 150},
    ]
    return cols


def execute(filters=None):
    from reckon_hrms.api.attendance import day_marks, shift_for

    filters = frappe._dict(filters or {})
    admin = is_report_admin(frappe.get_roles())
    days = date_range(filters.get("from_date") or get_first_day(nowdate()), filters.get("to_date") or nowdate())
    employees = _employees(filters, admin)
    names = [e.name for e in employees]
    if not names:
        return columns(admin), [], None, None, []
    start, end = days[0], days[-1]
    checkins = {}
    # One day past the range, so a pair that starts on the last day and ends after midnight is closed.
    for log in frappe.get_all("Employee Checkin", filters={"employee": ["in", names],
                                                          "time": ["between", [f"{start} 00:00:00",
                                                                               f"{add_days(end, 1)} 23:59:59"]]},
                              fields=["employee", "log_type", "time", "device_id"], order_by="time asc",
                              ignore_permissions=True, limit_page_length=0):
        checkins.setdefault((log.employee, getdate(log.time)), []).append(log)
    attendance = {}
    for att in frappe.get_all("Attendance", filters={"employee": ["in", names], "docstatus": ["<", 2],
                                                     "attendance_date": ["between", [start, end]]},
                              fields=["name", "employee", "attendance_date", "status", "docstatus"],
                              order_by="docstatus asc", ignore_permissions=True, limit_page_length=0):
        attendance[(att.employee, getdate(att.attendance_date))] = att  # a submitted record wins over a draft
    shifts = {}

    def shift_of(emp, day):
        key = (emp.name, day)
        if key not in shifts:
            shifts[key] = shift_for(emp, day)
        return shifts[key]

    rows = build_rows(employees, days, checkins, attendance, shift_of, day_marks,
                      include_empty=bool(filters.get("include_days_without_checkin")))
    rows.sort(key=lambda r: (r["date"], r["employee_name"] or ""), reverse=True)
    return columns(admin), rows, None, None, summary(rows)


@frappe.whitelist()
def report_context() -> dict:
    """What the report's filters show: an employee sees only their own, so the admin filters are hidden."""
    admin = is_report_admin(frappe.get_roles())
    return {"admin": admin, "from_date": str(get_first_day(nowdate())), "to_date": nowdate(),
            "yesterday": str(add_days(nowdate(), -1))}
