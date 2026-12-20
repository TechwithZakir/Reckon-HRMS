"""Add a Company field to Holiday List, so each tenant's calendar is its own.

Holiday List has no Company field in Frappe HRMS, so a default calendar would be shared by all
tenants. This adds a Company link (a Custom Field) and fills it in on calendars that predate it.
Idempotent.

This patch used to group the workspace's links as well, from a shorter list of its own. That
fought ``desk_menu_arrangement``, which builds the same links from ``reckon_hrms.menu.MENU`` and
runs just before it on every migrate: whichever ran last won, and this one ran last, so the full
ten-group menu would have been cut back to four groups of DocTypes with no reports. ``menu.py``
is the single source for the menu, as its own docstring says, so the grouping lives only there.
"""

import frappe


def _ensure_holiday_list_company():
    name = "Holiday List-company"
    if not frappe.db.exists("Custom Field", name):
        frappe.get_doc({
            "doctype": "Custom Field",
            "dt": "Holiday List",
            "fieldname": "company",
            "label": "Company",
            "fieldtype": "Link",
            "options": "Company",
        }).insert(ignore_permissions=True)


def _fill_company_on_default_calendars():
    """Give each company's own calendar its company.

    The field arrives empty on a site whose Holiday Lists predate it, and a calendar with no
    company is invisible to every company-filtered lookup. A list a company already names as
    its default plainly belongs to that company, so that is the one link safe to infer; a list
    that already names a company is left alone.
    """
    for company, holiday_list in frappe.get_all(
        "Company", filters={"default_holiday_list": ["is", "set"]},
        fields=["name", "default_holiday_list"], as_list=True
    ):
        if frappe.db.exists("Holiday List", holiday_list) and not frappe.db.get_value(
            "Holiday List", holiday_list, "company"
        ):
            frappe.db.set_value("Holiday List", holiday_list, "company", company, update_modified=False)


def after_migrate():
    """Keep the Holiday List Company field in step with the code on every migrate.

    Installing an app marks its patches as already run without executing them, so on a fresh
    site this patch never created the Custom Field, and every query that filters Holiday List
    by company failed with ``Unknown column 'company' in 'WHERE'``. Both steps are get-or-create,
    so running them each migrate costs nothing and cannot drift.
    """
    execute()


def execute():
    _ensure_holiday_list_company()
    _fill_company_on_default_calendars()
    frappe.clear_cache()
