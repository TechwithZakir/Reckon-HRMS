"""Show a menu report only to roles that can actually run it.

Frappe lists a report in the sidebar for any role on the report, but running it also needs "report"
permission on its DocType. So an employee saw Employee CTC Break-up in the menu and got "You don't have
permission to get a report on: Salary Slip". For each menu report, the roles that cannot report on its
DocType are dropped through Frappe's own Custom Role for that report, which replaces the report's roles
in both the sidebar and the run check. Roles are only ever removed, never added.
"""

import frappe


def reporting_roles(perms: list[dict]) -> set[str]:
    """Roles with report permission at level 0 among a DocType's permission rows."""
    return {p["role"] for p in perms if int(p.get("report") or 0) and not int(p.get("permlevel") or 0)}


def roles_to_keep(current: list[str], can_report: set[str]) -> list[str]:
    """The report's roles that can report on its DocType. A report with no roles is open to everyone, so
    it gets exactly the roles that can report (sorted, to keep the result stable)."""
    if not current:
        return sorted(can_report)
    return [role for role in current if role in can_report]


def _doctype_perms(doctype: str) -> list[dict]:
    fields = ["role", "report", "permlevel"]
    # Custom DocPerm, when a site has any for the DocType, replaces the standard permissions entirely.
    custom = frappe.get_all("Custom DocPerm", filters={"parent": doctype}, fields=fields)
    return custom or frappe.get_all("DocPerm", filters={"parent": doctype}, fields=fields)


def _menu_reports() -> list[str]:
    from reckon_hrms.menu import MENU

    return [item[1] for _group, items in MENU for item in items if item[0] == "Report"]


def sync_report_roles() -> list[str]:
    """Narrow each menu report's roles to those that can report on its DocType. Returns the reports changed."""
    changed = []
    for report in _menu_reports():
        ref_doctype = frappe.db.get_value("Report", report, "ref_doctype")
        if not ref_doctype:
            continue
        can_report = reporting_roles(_doctype_perms(ref_doctype))
        if can_report and not frappe.db.exists("Has Role", {"parenttype": "Report", "parent": report}):
            # Frappe counts roles on the Report itself to tell "no roles, open to all" from restricted, and
            # a Custom Role does not change that count. So a report with none gets its roles directly.
            doc = frappe.get_doc("Report", report)
            for role in roles_to_keep([], can_report):
                doc.append("roles", {"role": role})
            doc.save(ignore_permissions=True)
            changed.append(report)
            continue
        custom_name = frappe.db.get_value("Custom Role", {"report": report}, "name")
        parenttype, parent = ("Custom Role", custom_name) if custom_name else ("Report", report)
        current = frappe.get_all("Has Role", filters={"parenttype": parenttype, "parent": parent}, pluck="role")
        keep = roles_to_keep(current, can_report)
        if set(keep) == set(current):
            continue
        if custom_name:
            doc = frappe.get_doc("Custom Role", custom_name)
            doc.set("roles", [])
        else:
            doc = frappe.get_doc({"doctype": "Custom Role", "report": report, "ref_doctype": ref_doctype})
        for role in keep:
            doc.append("roles", {"role": role})
        doc.save(ignore_permissions=True) if custom_name else doc.insert(ignore_permissions=True)
        changed.append(report)
    if changed:
        frappe.clear_cache()
    return changed
