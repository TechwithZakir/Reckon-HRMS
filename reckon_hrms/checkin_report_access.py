"""Give each company's "Reckon HRMS User - <Company>" role the Check-in and Attendance report.

The platform makes one such role per company (reckon_saas_platform.team.ensure_tenant_roles) with no
rights, so a team member holding only that role could not open the report. Running a query report
needs two things: a role on the report (its Custom Role, when one exists, replaces the report's own
roles) and "report" permission on the report's DocType, Attendance. So each User role gets:

- an Attendance permission row with only "report" set: no read, write or create, so it does not open
  the Attendance list or form, and other Attendance reports keep their own role lists;
- a place among the report's allowed roles.

The report shows a non-admin only their own employee's days (check_in_and_attendance._employees), so
an HRMS User sees their own check-ins, never their colleagues'.

Runs on every migrate (all User roles) and when a new User role is created (a new company).
"""

from __future__ import annotations

import frappe

REPORT = "Check-in and Attendance"
REF_DOCTYPE = "Attendance"
USER_ROLE_PREFIX = "Reckon HRMS User - "


def is_user_role(role: str | None) -> bool:
    return bool(role) and role.startswith(USER_ROLE_PREFIX)


def roles_to_add(allowed: list[str], user_roles: list[str]) -> list[str]:
    """The User roles not yet among the report's allowed roles, in a stable order."""
    have = set(allowed)
    return sorted(role for role in set(user_roles) if is_user_role(role) and role not in have)


def _user_roles() -> list[str]:
    return frappe.get_all("Role", filters={"name": ["like", f"{USER_ROLE_PREFIX}%"]}, pluck="name")


def _grant_report_permission(role: str) -> bool:
    """Report permission on Attendance (level 0) for role. True when something changed."""
    name = frappe.db.get_value("Custom DocPerm", {"parent": REF_DOCTYPE, "role": role, "permlevel": 0}, "name")
    if name:
        if frappe.db.get_value("Custom DocPerm", name, "report"):
            return False
        frappe.db.set_value("Custom DocPerm", name, "report", 1)
        return True
    frappe.get_doc({
        "doctype": "Custom DocPerm", "parent": REF_DOCTYPE, "parenttype": "DocType", "parentfield": "permissions",
        "role": role, "permlevel": 0, "report": 1,
        "read": 0, "write": 0, "create": 0, "delete": 0, "submit": 0, "cancel": 0,
    }).insert(ignore_permissions=True)
    return True


def _add_to_report(roles: list[str]) -> bool:
    """Put roles among the report's allowed roles, through its Custom Role. True when changed.

    A standard Report cannot be saved outside developer mode, and migrate reloads its roles from the JSON,
    so the roles go on the Custom Role (which replaces the report's own roles). Without one, it is made
    from the report's current roles so nobody who had the report loses it.
    """
    custom_name = frappe.db.get_value("Custom Role", {"report": REPORT}, "name")
    if custom_name:
        doc = frappe.get_doc("Custom Role", custom_name)
        current = [row.role for row in doc.roles]
    else:
        current = frappe.get_all("Has Role", filters={"parenttype": "Report", "parent": REPORT}, pluck="role")
        doc = frappe.get_doc({"doctype": "Custom Role", "report": REPORT, "ref_doctype": REF_DOCTYPE})
        for role in current:
            doc.append("roles", {"role": role})
    add = roles_to_add(current, roles)
    if not add:
        return False
    for role in add:
        doc.append("roles", {"role": role})
    doc.save(ignore_permissions=True) if custom_name else doc.insert(ignore_permissions=True)
    return True


def grant(roles: list[str] | None = None) -> list[str]:
    """Give the report to roles (default: every HRMS User role). Returns the roles that changed."""
    if not frappe.db.exists("Report", REPORT):
        return []
    roles = [role for role in (roles if roles is not None else _user_roles()) if is_user_role(role)]
    changed = [role for role in roles if _grant_report_permission(role)]
    if _add_to_report(roles):
        changed = sorted(set(changed) | set(roles))
    if changed:
        frappe.clear_cache()
    return changed


def after_migrate():
    grant()


def on_role_insert(doc, method=None):
    """A new company's User role gets the report straight away."""
    if is_user_role(doc.name):
        grant([doc.name])
