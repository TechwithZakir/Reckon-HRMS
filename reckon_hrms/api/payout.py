"""Monthly payroll payout: per-employee pay types, additions, deductions, basis and gross payable,
plus bulk custom entries for the selected employees.

Figures come from the month's salary slips where a run has been made. Employees without a slip show
their structure base and any approved additions, marked as not generated.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import add_months, flt, get_first_day, getdate

from reckon_hrms.api.home import _company
from reckon_hrms.api.scope import shared_or_own

PAYROLL_ROLES = ["HR Manager", "Payroll Manager", "System Manager"]


def _month_bounds(month: str, *, required: bool = True):
    """The month's first day and the next month's, or (None, None) when none was chosen.

    A blank month is not the same as a bad one. Left to itself ``getdate("-01")`` quietly fills
    the missing parts from today, so an empty filter used to return the current month's figures
    as though the person had asked for them. Now it answers plainly: screens that open before a
    month is picked pass ``required=False`` and get nothing back to show, while anything that
    acts on a month says so.
    """
    if not (month or "").strip():
        if required:
            frappe.throw(_("Choose a month."), title=_("Month is required"))
        return None, None
    try:
        start = getdate(f"{month}-01")
    except (frappe.ValidationError, TypeError, ValueError):
        frappe.throw(_("Choose a month as YYYY-MM."))
    return get_first_day(start), get_first_day(add_months(start, 1))


def _company_for(company: str | None) -> str:
    own = _company()
    if company and company != own:
        frappe.throw(_("You can only work with your own company."), frappe.PermissionError)
    return own


def _empty_sheet(company: str, month: str) -> dict:
    """What the payout screen shows before a month is chosen: the same shape, with nothing in it."""
    return {
        "company": company, "month": month, "rows": [],
        "earning_names": [], "deduction_names": [],
        "totals": {"base": 0, "gross": 0, "total_deduction": 0, "net": 0},
        "components": frappe.get_all("Salary Component", filters=shared_or_own("Salary Component"),
                                     fields=["name", "type"], order_by="name asc", limit_page_length=0),
    }


@frappe.whitelist(methods=["GET"])
def payout_sheet(month: str, company: str | None = None) -> dict:
    frappe.only_for(PAYROLL_ROLES)
    company = _company_for(company)
    start, next_start = _month_bounds(month, required=False)
    if start is None:
        return _empty_sheet(company, month)

    employees = frappe.get_all(
        "Employee", filters={"company": company, "status": "Active"},
        fields=["name", "employee_name"], order_by="employee_name asc", limit_page_length=0,
    )
    assignments = {
        a.employee: a for a in frappe.get_all(
            "Salary Structure Assignment", filters={"company": company, "docstatus": 1, "from_date": ["<", next_start]},
            fields=["employee", "base", "salary_structure", "from_date"], order_by="from_date asc", limit_page_length=0,
        )
    }
    slips = {}
    for s in frappe.get_all(
        "Salary Slip", filters={"company": company, "docstatus": ["!=", 2],
                                "start_date": [">=", start], "end_date": ["<", next_start]},
        fields=["name", "employee", "start_date"], order_by="modified desc", limit_page_length=0,
    ):
        slips.setdefault(s.employee, s)  # latest slip per employee

    additions = {}
    for a in frappe.get_all(
        "Additional Salary", filters={"company": company, "docstatus": 1,
                                      "payroll_date": ["between", [start, next_start]]},
        fields=["name", "employee", "salary_component", "amount"], limit_page_length=0,
    ):
        additions.setdefault(a.employee, []).append(a)

    earning_names, deduction_names = [], []
    rows = []
    for emp in employees:
        row = {"employee": emp.name, "employee_name": emp.employee_name, "base": 0, "working_days": 0,
               "payment_days": 0, "earnings": {}, "deductions": {}, "gross": 0, "total_deduction": 0,
               "net": 0, "status": "Not generated", "slip": None}
        slip = slips.get(emp.name)
        if slip:
            doc = frappe.get_doc("Salary Slip", slip.name)
            row.update(status="Generated", slip=doc.name, working_days=flt(doc.total_working_days),
                       payment_days=flt(doc.payment_days), gross=flt(doc.gross_pay),
                       total_deduction=flt(doc.total_deduction), net=flt(doc.net_pay))
            base_row = assignments.get(emp.name)
            row["base"] = flt(base_row.base) if base_row else 0
            for r in doc.earnings:
                row["earnings"][r.salary_component] = flt(r.amount)
                if r.salary_component not in earning_names:
                    earning_names.append(r.salary_component)
            for r in doc.deductions:
                row["deductions"][r.salary_component] = flt(r.amount)
                if r.salary_component not in deduction_names:
                    deduction_names.append(r.salary_component)
            # Additions entered after the slip was made are not in it yet. Show them as pending.
            in_slip = {r.additional_salary for r in doc.earnings if r.get("additional_salary")}
            pending = [a for a in additions.get(emp.name, []) if a.name not in in_slip]
            if pending:
                row["pending"] = sum(flt(a.amount) for a in pending)
                row["pending_items"] = [{"component": a.salary_component, "amount": flt(a.amount)} for a in pending]
                row["status"] = "Generated, regenerate to add pending"
        else:
            base_row = assignments.get(emp.name)
            row["base"] = flt(base_row.base) if base_row else 0
            extra = sum(flt(a.amount) for a in additions.get(emp.name, []))
            row["gross"] = row["base"] + extra
            row["net"] = row["gross"]
            for a in additions.get(emp.name, []):
                row["earnings"][a.salary_component] = row["earnings"].get(a.salary_component, 0) + flt(a.amount)
                if a.salary_component not in earning_names:
                    earning_names.append(a.salary_component)
        rows.append(row)

    totals = {"base": 0, "gross": 0, "total_deduction": 0, "net": 0}
    for r in rows:
        for key in totals:
            totals[key] += flt(r[key])

    return {
        "company": company, "month": month, "rows": rows,
        "earning_names": earning_names, "deduction_names": deduction_names,
        "totals": totals,
        "components": frappe.get_all("Salary Component", filters=shared_or_own("Salary Component"), fields=["name", "type"], order_by="name asc", limit_page_length=0),
    }


@frappe.whitelist(methods=["POST"])
def bulk_custom_entry(employees: list | str, month: str, component: str, amount: float, remarks: str | None = None) -> dict:
    """Add one custom earning or deduction (Additional Salary) to every selected employee for the month."""
    frappe.only_for(PAYROLL_ROLES)
    company = _company()
    if isinstance(employees, str):
        employees = frappe.parse_json(employees)
    if not employees:
        frappe.throw(_("Select at least one employee."))
    if flt(amount) <= 0:
        frappe.throw(_("Enter an amount above zero."))
    if not frappe.db.exists("Salary Component", component):
        frappe.throw(_("Unknown salary component."))
    start, _next = _month_bounds(month)

    valid = set(frappe.get_all("Employee", filters={"company": company, "status": "Active"}, pluck="name",
                               limit_page_length=0))
    created = []
    for emp in employees:
        if emp not in valid:
            frappe.throw(_("Employee {0} is not in your company.").format(emp), frappe.PermissionError)
        doc = frappe.get_doc({
            "doctype": "Additional Salary", "employee": emp, "company": company,
            "salary_component": component, "amount": flt(amount), "payroll_date": start,
        }).insert(ignore_permissions=True)
        doc.submit()
        if remarks:
            doc.add_comment("Comment", remarks)
        created.append(doc.name)
    frappe.db.commit()
    return {"created": len(created), "names": created}
