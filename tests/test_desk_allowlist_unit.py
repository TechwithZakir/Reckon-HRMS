"""Everything the left menu offers must be allowed by the module registration, or a tenant meets
"X is not available in your workspace" / "Page X is not available"."""

import unittest
from pathlib import Path

from reckon_hrms.constants import DESK_DOCTYPES, DESK_PAGES, TENANT_OWNED_DOCTYPES
from reckon_hrms.menu import MENU
from reckon_hrms.saas_module import get_module_definition

PAGE_DIR = Path(__file__).resolve().parents[1] / "reckon_hrms" / "reckon_hrms" / "page"


class DeskAllowlistTests(unittest.TestCase):
    def test_every_menu_doctype_is_allowed(self):
        wanted = {item[1] for _g, items in MENU for item in items if item[0] == "DocType"}
        self.assertEqual(sorted(wanted - set(DESK_DOCTYPES)), [])

    def test_every_menu_page_and_every_page_folder_is_allowed(self):
        wanted = {item[1] for _g, items in MENU for item in items if item[0] == "Page"}
        folders = {p.name.replace("_", "-") for p in PAGE_DIR.iterdir() if p.is_dir() and not p.name.startswith("__")}
        self.assertEqual(sorted((wanted | folders) - set(DESK_PAGES)), [])

    def test_the_registration_publishes_pages_and_reports(self):
        definition = get_module_definition()
        self.assertIn("reckon-hrms-setup", definition["desk_pages"])
        self.assertIn("Salary Register", definition["desk_reports"])
        self.assertIn("Expense Claim Type", definition["desk_doctypes"])

    def test_expense_claim_has_a_company_so_it_is_tenant_owned(self):
        self.assertIn("Expense Claim", TENANT_OWNED_DOCTYPES)


if __name__ == "__main__":
    unittest.main()


class TenantScopingTests(unittest.TestCase):
    """A doctype a tenant can open must be scoped to the tenant: no row of another company may show."""

    def test_every_reachable_doctype_has_a_scoping_rule(self):
        from reckon_hrms import hooks
        from reckon_hrms.constants import (
            EMPLOYEE_CHECKIN,
            HOLIDAY_ASSIGNMENT,
            READ_ONLY_SETTINGS,
            SHARED_CATALOG_DOCTYPES,
        )

        scoped = set(TENANT_OWNED_DOCTYPES) | set(SHARED_CATALOG_DOCTYPES) | set(READ_ONLY_SETTINGS) | {EMPLOYEE_CHECKIN, HOLIDAY_ASSIGNMENT}
        self.assertEqual(sorted(set(DESK_DOCTYPES) - scoped), [])
        for doctype in set(DESK_DOCTYPES):
            if doctype not in READ_ONLY_SETTINGS:  # single records have no rows to filter
                self.assertIn(doctype, hooks.permission_query_conditions, doctype)
            self.assertIn(doctype, hooks.has_permission, doctype)

    def test_company_less_masters_get_a_company_field_and_stamping(self):
        from reckon_hrms import hooks
        from reckon_hrms.constants import SHARED_CATALOG_DOCTYPES

        for doctype in SHARED_CATALOG_DOCTYPES:
            self.assertEqual(hooks.permission_query_conditions[doctype], "reckon_hrms.tenancy_hooks.shared_query")
            self.assertIn("bind_catalog_company", hooks.doc_events[doctype]["before_validate"])
        patch = (Path(__file__).resolve().parents[1] / "reckon_hrms" / "patches.txt").read_text(encoding="utf-8")
        self.assertIn("reckon_hrms.patches.company_on_shared_masters", patch)


class ComponentAccountsTests(unittest.TestCase):
    def test_a_slip_validates_with_both_the_company_stamp_and_the_account_fill(self):
        from reckon_hrms import hooks

        self.assertIn("reckon_hrms.tenancy_hooks.bind_company", hooks.doc_events["Salary Slip"]["before_validate"])
        for event in ("validate", "before_submit"):
            self.assertIn("reckon_hrms.component_accounts.ensure_component_accounts", hooks.doc_events["Salary Slip"][event])


class HolidayAssignmentTests(unittest.TestCase):
    def test_a_new_employee_gets_a_holiday_list_assignment(self):
        from reckon_hrms import hooks

        self.assertIn("reckon_hrms.tenancy_hooks.ensure_holiday_assignment", hooks.doc_events["Employee"]["after_insert"])

    def test_holiday_list_gets_its_company_field_on_every_migrate(self):
        """Installing an app logs its patches as run without running them, so a fresh site would
        never get the Custom Field that every Holiday List company filter depends on."""
        from reckon_hrms import hooks
        from reckon_hrms.patches import holiday_list_and_workspace

        self.assertIn("reckon_hrms.patches.holiday_list_and_workspace.after_migrate", hooks.after_migrate)
        self.assertTrue(callable(holiday_list_and_workspace.after_migrate))

    def test_the_workspace_itself_is_built_on_every_migrate(self):
        """The two patches that fill the HR landing page in both open with
        ``if not frappe.db.exists("Workspace", ...)`` and return, so on a site that logged its
        patches at install without running them the page never appeared and nothing complained.
        Building it must therefore come first in the list, before the two that fill it."""
        import sys
        import types

        for name in ("frappe", "frappe.utils"):
            sys.modules.setdefault(name, types.ModuleType(name))
        from reckon_hrms import hooks
        from reckon_hrms.patches import create_workspace

        path = "reckon_hrms.patches.create_workspace.after_migrate"
        self.assertIn(path, hooks.after_migrate)
        self.assertTrue(callable(create_workspace.after_migrate))
        for dependent in (
            "reckon_hrms.patches.desk_menu_arrangement.after_migrate",
            "reckon_hrms.patches.holiday_list_and_workspace.after_migrate",
        ):
            self.assertLess(hooks.after_migrate.index(path), hooks.after_migrate.index(dependent), dependent)

    def test_only_the_menu_module_writes_the_workspace_links(self):
        """``holiday_list_and_workspace`` used to group the same links from a shorter list of its
        own and ran after ``desk_menu_arrangement``, so once the workspace existed it would have
        cut the ten-group menu back to four groups of DocTypes with no reports at all. Read as
        text, so the assertion needs no Frappe."""
        source = (
            Path(__file__).resolve().parents[1]
            / "reckon_hrms" / "patches" / "holiday_list_and_workspace.py"
        ).read_text(encoding="utf-8")
        body = source.split('"""', 2)[-1]
        self.assertNotIn("WORKSPACE_GROUPS", body)
        self.assertNotIn('append("links"', body)
        self.assertEqual(len(MENU), 10)

    def test_the_shared_catalog_masters_get_their_company_field_on_every_migrate(self):
        """shared_or_own() filters all nine by company. Without the field the link queries behind
        Salary Structure, Expense Claim, Leave Application and the Employee form fail with
        "Unknown column 'company' in 'WHERE'", which is what a fresh site met."""
        from reckon_hrms import hooks
        from reckon_hrms.patches import (
            company_on_more_masters,
            company_on_shared_masters,
        )

        self.assertIn("reckon_hrms.patches.company_on_shared_masters.after_migrate", hooks.after_migrate)
        self.assertIn("reckon_hrms.patches.company_on_more_masters.after_migrate", hooks.after_migrate)
        self.assertTrue(callable(company_on_shared_masters.after_migrate))
        self.assertTrue(callable(company_on_more_masters.after_migrate))

    def test_the_company_and_salary_slip_fields_are_added_on_every_migrate_too(self):
        """Three more patches a fresh site logged without running. HR Studio met the first of
        them as "Unknown column 'reckon_industry'". The industry field must be hooked before the
        deduction policy, whose fields are inserted after it."""
        from reckon_hrms import hooks
        from reckon_hrms.patches import (
            attendance_deduction_policy,
            company_industry_field,
            payment_hold_fields,
        )

        for module, path in (
            (company_industry_field, "reckon_hrms.patches.company_industry_field.after_migrate"),
            (attendance_deduction_policy, "reckon_hrms.patches.attendance_deduction_policy.after_migrate"),
            (payment_hold_fields, "reckon_hrms.patches.payment_hold_fields.after_migrate"),
        ):
            self.assertIn(path, hooks.after_migrate)
            self.assertTrue(callable(module.after_migrate))
        self.assertLess(
            hooks.after_migrate.index("reckon_hrms.patches.company_industry_field.after_migrate"),
            hooks.after_migrate.index("reckon_hrms.patches.attendance_deduction_policy.after_migrate"),
        )

    def test_each_of_those_fields_is_only_created_when_it_is_missing(self):
        """Running them on every migrate is only safe while every step is get-or-create."""
        import inspect

        from reckon_hrms.patches import (
            attendance_deduction_policy,
            company_industry_field,
            payment_hold_fields,
        )

        for module in (company_industry_field, attendance_deduction_policy, payment_hold_fields):
            self.assertIn('frappe.db.exists("Custom Field"', inspect.getsource(module.execute))

    def test_the_modules_own_roles_are_created_on_every_migrate(self):
        """Other Reckon apps ship roles as fixtures, which migrate syncs. These are made in a patch,
        so a fresh site had none of the three, nor Payroll Manager, nor a single Custom DocPerm:
        the roles could not be granted at all, and HR home fell back to the self-service view."""
        from reckon_hrms import hooks
        from reckon_hrms.patches import grant_module_roles, payroll_manager_role

        for module, path in (
            (grant_module_roles, "reckon_hrms.patches.grant_module_roles.after_migrate"),
            (payroll_manager_role, "reckon_hrms.patches.payroll_manager_role.after_migrate"),
        ):
            self.assertIn(path, hooks.after_migrate)
            self.assertTrue(callable(module.after_migrate))

    def test_the_roles_and_their_permissions_are_only_created_when_missing(self):
        """Running them on every migrate is only safe while every step is get-or-create."""
        import inspect

        from reckon_hrms.patches import grant_module_roles, payroll_manager_role

        for module in (grant_module_roles, payroll_manager_role):
            source = inspect.getsource(module.execute)
            self.assertIn('frappe.db.exists("Role"', source)
            self.assertIn('frappe.db.exists("Custom DocPerm"', source)

    def test_each_shared_catalog_field_is_only_created_when_it_is_missing(self):
        """Running it on every migrate is only safe while every step is get-or-create."""
        import inspect

        from reckon_hrms.patches import (
            company_on_more_masters,
            company_on_shared_masters,
        )

        shared = inspect.getsource(company_on_shared_masters.execute)
        self.assertIn('frappe.db.has_column(doctype, "company")', shared)
        self.assertIn('frappe.db.exists("Custom Field", name)', shared)
        more = inspect.getsource(company_on_more_masters.execute)
        self.assertIn('not frappe.db.has_column("Salary Component", "component_type")', more)

    def test_the_company_field_is_only_created_when_it_is_missing(self):
        """Running it on every migrate is only safe while the step is get-or-create."""
        import inspect

        from reckon_hrms.patches import holiday_list_and_workspace

        source = inspect.getsource(holiday_list_and_workspace._ensure_holiday_list_company)
        self.assertIn('if not frappe.db.exists("Custom Field", name)', source)


class PayrollPaymentRowsTests(unittest.TestCase):
    def test_the_payment_debits_each_employee_on_the_payable_account(self):
        import sys
        import types
        from unittest.mock import MagicMock

        frappe = MagicMock()
        frappe._ = lambda text: text
        frappe.whitelist = lambda *a, **k: (lambda fn: fn)
        for name in ("frappe", "frappe.utils"):
            sys.modules.setdefault(name, types.ModuleType(name))
        # The helper is plain arithmetic: load just it from the source.
        import ast
        from pathlib import Path

        source = (Path(__file__).resolve().parents[1] / "reckon_hrms" / "api" / "payroll_run.py").read_text(encoding="utf-8")
        node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == "_net_by_employee")
        namespace = {"flt": float}
        exec(compile(ast.Module([node], []), "payroll_run", "exec"), namespace)  # noqa: S102
        slips = [types.SimpleNamespace(employee="E1", net_pay=100), types.SimpleNamespace(employee="E2", net_pay=50),
                 types.SimpleNamespace(employee="E1", net_pay=25)]
        self.assertEqual(namespace["_net_by_employee"](slips), [("E1", 125.0), ("E2", 50.0)])
