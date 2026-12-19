"""Add a Company field to the shared reference masters so a tenant's own rows can be kept apart.

The vendor's seeded rows keep an empty Company and stay a read-only catalog for every tenant.

``shared_or_own()`` filters every one of these masters by ``company``, so without the field the
link queries behind Salary Structure, Expense Claim, Leave Application and the Employee form all
fail with ``Unknown column 'company' in 'WHERE'``. Installing an app marks its patches as run
without executing them, so a fresh site never got the fields; ``after_migrate`` below puts that
right on every migrate. Each step is get-or-create, so repeating it costs nothing.
"""

import frappe

from reckon_hrms.constants import SHARED_CATALOG_DOCTYPES


def execute():
    for doctype in SHARED_CATALOG_DOCTYPES:
        if not frappe.db.exists("DocType", doctype) or frappe.db.has_column(doctype, "company"):
            continue
        name = f"{doctype}-company"
        if frappe.db.exists("Custom Field", name):
            continue
        frappe.get_doc({
            "doctype": "Custom Field", "dt": doctype, "fieldname": "company", "label": "Company", "fieldtype": "Link",
            "options": "Company", "no_copy": 1,
            "description": "Empty for the shared catalog; set for a company's own entry.",
        }).insert(ignore_permissions=True)
    frappe.clear_cache()


def after_migrate():
    """Keep the Company fields in step with the code on every migrate, fresh sites included."""
    execute()
