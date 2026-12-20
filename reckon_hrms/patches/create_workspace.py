"""Create the Reckon HRMS Desk workspace (the SaaS module's landing page)."""

import frappe

WORKSPACE = "reckon-hrms"
SHORTCUTS = [
    ("Employee", "Employees"),
    ("Attendance", "Attendance"),
    ("Leave Application", "Leave Applications"),
    ("Salary Structure", "Salary Structures"),
    ("Payroll Entry", "Payroll Entry"),
    ("Salary Slip", "Salary Slips"),
]


def after_migrate():
    """Build the workspace on every migrate, not only when this patch is first added.

    Installing an app marks its patches complete in ``tabPatch Log`` without running them, so on
    a rebuilt site this patch never created the Workspace. Nothing failed loudly: the two patches
    that keep the menu in step, ``desk_menu_arrangement._rebuild_workspace`` and
    ``holiday_list_and_workspace``, both open with ``if not frappe.db.exists("Workspace", ...)``
    and return, so the HR landing page simply never appeared and every migrate silently agreed.
    The body is get-or-create, so running it each migrate costs nothing.

    This must run before the patches that fill the workspace in, which is why ``hooks.py`` lists
    it first.
    """
    execute()


def execute():
    # Frappe stores the workspace under its title, so check both names.
    if frappe.db.exists("Workspace", WORKSPACE) or frappe.db.exists("Workspace", "Reckon HRMS"):
        return
    doc = frappe.get_doc(
        {
            "doctype": "Workspace",
            "name": WORKSPACE,
            "title": "Reckon HRMS",
            "label": "Reckon HRMS",
            "module": "Reckon HRMS",
            "public": 1,
            "is_hidden": 0,
            "shortcuts": [
                {"type": "DocType", "link_to": doctype, "label": label, "color": "Blue"}
                for doctype, label in SHORTCUTS
            ],
        }
    )
    doc.insert(ignore_permissions=True)
