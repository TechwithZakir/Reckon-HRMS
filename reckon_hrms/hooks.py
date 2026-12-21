import hashlib
from pathlib import Path

from reckon_hrms.constants import (
    EXTRA_SCOPED_DOCTYPES,
    READ_ONLY_SETTINGS,
    SHARED_CATALOG_DOCTYPES,
    TENANT_OWNED_DOCTYPES,
)


def _asset_version(*parts):
    """A short fingerprint of an asset file. nginx caches /assets for a year, so the URL changes when the file does."""
    try:
        return hashlib.md5((Path(__file__).parent / "public" / Path(*parts)).read_bytes()).hexdigest()[:10]
    except OSError:
        return "0"


app_name = "reckon_hrms"
app_title = "Reckon HRMS"
app_publisher = "Reckon Technologies Ltd"
app_description = "Compact, company-wise SaaS HRMS and payroll"
app_email = ""
app_license = "GPL-3.0-or-later"

# Frappe HRMS is the engine. The SaaS platform provides tenants and companies.
required_apps = ["frappe", "erpnext", "hrms", "reckon_saas_platform"]

# Shared stage code for the single Setup page (Your company, Salary rules, Run salary).
app_include_js = [f"/assets/reckon_hrms/js/{name}?v={_asset_version('js', name)}" for name in ("reckon_setup_stages.js", "reckon_guided_setup.js", "reckon_home_redirect.js")]

# The Reckon HRMS tile on the Desk apps screen, and the landing page for HRMS-only tenants.
add_to_apps_screen = [
    {
        "name": "reckon_hrms",
        "logo": "/assets/reckon_hrms/images/reckon-hrms.svg",
        "title": "Reckon HRMS",
        "route": "/desk/reckon-hrms/reckon-hrms-overview",
        "has_permission": "reckon_hrms.desk.can_see_app",
    }
]

# Registers Reckon HRMS as a SaaS module, the same way Distribution does.
reckon_saas_modules = [
    "reckon_hrms.saas_module.get_module_definition",
]

# Tenant users see only their Company's rows. Same platform rules as Distribution.
# Vendor staff (who see every company) see only the selected Default Company's rows: Session Defaults > Company.
_SCOPED = TENANT_OWNED_DOCTYPES + EXTRA_SCOPED_DOCTYPES
permission_query_conditions = {
    doctype: "reckon_hrms.tenancy_hooks.owned_query"
    for doctype in _SCOPED
}
has_permission = {
    doctype: "reckon_saas_platform.tenant_security.has_tenant_owned_permission"
    for doctype in _SCOPED
}
# Reference masters: the vendor's seeded rows are a read-only catalog; a tenant's own rows are its alone.
permission_query_conditions.update({
    doctype: "reckon_hrms.tenancy_hooks.shared_query" for doctype in SHARED_CATALOG_DOCTYPES
})
# An applicant has no Company of its own: it belongs to the company of the job opening it applies to.
permission_query_conditions["Job Applicant"] = "reckon_hrms.tenancy_hooks.job_applicant_query"
has_permission.update({
    doctype: "reckon_saas_platform.tenant_security.has_tenant_shared_permission" for doctype in SHARED_CATALOG_DOCTYPES
})
# Vendor-wide settings: read-only for tenants (single records, so no row filter is needed).
for _settings in READ_ONLY_SETTINGS:
    has_permission[_settings] = "reckon_hrms.tenancy_hooks.read_only_permission"
# Rows that name another record are scoped through it.
permission_query_conditions["Holiday List Assignment"] = "reckon_hrms.tenancy_hooks.holiday_assignment_query"
has_permission["Holiday List Assignment"] = "reckon_hrms.tenancy_hooks.holiday_assignment_permission"
permission_query_conditions["Employee Checkin"] = "reckon_hrms.tenancy_hooks.employee_linked_query"
has_permission["Employee Checkin"] = "reckon_hrms.tenancy_hooks.employee_linked_permission"
doc_events = {
    doctype: {
        "before_validate": "reckon_hrms.tenancy_hooks.bind_company",
        "validate": [
            "reckon_hrms.tenancy_hooks.validate_company_immutable",
            "reckon_hrms.tenancy_hooks.validate_owned",
        ],
    }
    for doctype in _SCOPED
}
# A tenant's own addition to a shared master is stamped with its company (vendor and seed writes stay unstamped).
for _doctype in SHARED_CATALOG_DOCTYPES:
    doc_events[_doctype] = {"before_validate": "reckon_hrms.tenancy_hooks.bind_catalog_company"}

# A slip gives its components the company's accounts, after HRMS has added any tax components, so submitting it
# and booking the payroll run find an account for every line.
doc_events["Salary Slip"]["validate"] = [
    *doc_events["Salary Slip"]["validate"], "reckon_hrms.component_accounts.ensure_component_accounts",
]
doc_events["Salary Slip"]["before_submit"] = "reckon_hrms.component_accounts.ensure_component_accounts"

# Tenant User Assignment access is reconciled by the platform (reckon_saas_platform.team).

# Self-service scope: a self-service login sees only its own employee record.
doc_events.setdefault("Tenant User Assignment", {}).update({
    "after_insert": ["reckon_hrms.access.sync_self_service"],
    "on_update": ["reckon_hrms.access.sync_self_service"],
})
# A new company's HRMS User role gets the Check-in and Attendance report as soon as the platform creates it.
doc_events.setdefault("Role", {}).update({"after_insert": ["reckon_hrms.checkin_report_access.on_role_insert"]})
doc_events.setdefault("Employee", {}).update({
    "after_insert": ["reckon_hrms.access.sync_employee_self_service", "reckon_hrms.tenancy_hooks.ensure_holiday_assignment"],
    "on_update": ["reckon_hrms.access.sync_employee_self_service"],
})


# The check-in page lives at /hrms-checkin. Frappe cannot load a hyphenated www module, so the file is named hrms_checkin.
website_route_rules = [
    {"from_route": "/hrms-checkin", "to_route": "hrms_checkin"},
    {"from_route": "/hrms-home", "to_route": "hrms_home"},
]

# Every migrate: the left menu is rebuilt from menu.py (Frappe's own auto items hidden) and each menu report
# is shown only to roles that can run it.
after_migrate = [
    # The Desk workspace itself. It must come first: the two entries below rebuild its links and
    # its cards, and both return early when it does not exist, so without this the HR landing page
    # never appears on a site where the patches were marked complete at install.
    "reckon_hrms.patches.create_workspace.after_migrate",
    "reckon_hrms.patches.desk_menu_arrangement.after_migrate",
    # Holiday List needs its Company field on a fresh site too, where patches never ran.
    "reckon_hrms.patches.holiday_list_and_workspace.after_migrate",
    # The shared catalog masters need theirs for the same reason: shared_or_own() filters all
    # nine by company, so without the field the link queries behind Salary Structure, Expense
    # Claim, Leave Application and the Employee form fail with an unknown column.
    "reckon_hrms.patches.company_on_shared_masters.after_migrate",
    # Component Type, which the payroll reports select, is added the same way.
    "reckon_hrms.patches.company_on_more_masters.after_migrate",
    # Company.reckon_industry, which Guided setup, the AI setup and HR Studio all read. Must come
    # before attendance_deduction_policy, whose fields are inserted after it.
    "reckon_hrms.patches.company_industry_field.after_migrate",
    "reckon_hrms.patches.attendance_deduction_policy.after_migrate",
    # The Salary Slip payment-hold fields payroll reads when it decides which slips to pay.
    "reckon_hrms.patches.payment_hold_fields.after_migrate",
    # The module's own roles and their document permissions. Other Reckon apps ship roles as
    # fixtures, which migrate syncs; these are made in a patch, so a fresh site had none at all.
    "reckon_hrms.patches.grant_module_roles.after_migrate",
    "reckon_hrms.patches.payroll_manager_role.after_migrate",
    # Each company's "Reckon HRMS User - <Company>" role gets the Check-in and Attendance report (its own
    # days only). After desk_menu_arrangement, whose report-role sync drops roles without report rights.
    "reckon_hrms.checkin_report_access.after_migrate",
]

# Biometric devices: every minute, queue a punch sync for each enabled ZKTeco / ZKBio Time device that is due.
scheduler_events = {
    "cron": {
        "* * * * *": ["reckon_hrms.reckon_hrms.doctype.hrms_attendance_device.hrms_attendance_device.run_due_devices"],
        # 23:50 every day (site time zone): check out anyone still checked in and record that day's attendance.
        "50 23 * * *": ["reckon_hrms.api.attendance.auto_checkout"],
    },
}

# The Frappe HR mobile app (the installable web app at /hrms) carries the Reckon HRMS name, icons and manifest.
after_request = ["reckon_hrms.pwa.rebrand_response"]

# Ask Aura AI agents: a chat that asks questions and then does the work, by name.
aura_agents = {"hrms_setup": "reckon_hrms.ai_agent.chat"}
# A plain question that is really a request for that agent starts it (the function returns its first message, or None).
aura_agent_intents = {"hrms_setup": "reckon_hrms.ai_agent.intent"}

# Frappe keeps one controller per DocType (the last installed app's); this one composes HRMS' and Reckon Accounts'.
override_doctype_class = {"Payment Entry": "reckon_hrms.overrides.payment_entry.PaymentEntry"}
