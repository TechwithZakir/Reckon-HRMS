"""Add the industry segment field to Company, set by the onboarding choice. Idempotent."""

import frappe


def execute():
    if frappe.db.exists("Custom Field", {"dt": "Company", "fieldname": "reckon_industry"}):
        return
    frappe.get_doc({
        "doctype": "Custom Field",
        "dt": "Company",
        "fieldname": "reckon_industry",
        "fieldtype": "Data",
        "label": "Industry segment",
        "insert_after": "company_name",
        "read_only": 1,
        "description": "Chosen at onboarding. Sets which starter masters were seeded.",
    }).insert(ignore_permissions=True)
    frappe.clear_cache(doctype="Company")


def after_migrate():
    """A fresh site has this patch logged without ever running it, and the Guided setup, the AI
    setup and the HR Studio all read ``Company.reckon_industry``: without the column they fail
    with "Unknown column 'reckon_industry'". Get-or-create, so repeating it costs nothing."""
    execute()
