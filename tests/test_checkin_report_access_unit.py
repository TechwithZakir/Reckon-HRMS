"""Each company's HRMS User role gets the Check-in and Attendance report: report right only, own days only."""

import importlib
import sys
import types
import unittest
from unittest.mock import MagicMock, patch


class _Dict(dict):
    __getattr__ = dict.get


NAME = "reckon_hrms.checkin_report_access"


def _load():
    frappe = types.ModuleType("frappe")
    frappe.db = MagicMock()
    frappe.get_all = MagicMock(return_value=[])
    frappe.get_doc = MagicMock()
    frappe.clear_cache = MagicMock()
    with patch.dict(sys.modules, {"frappe": frappe}):
        sys.modules.pop(NAME, None)
        module = importlib.import_module(NAME)
    module.frappe = frappe
    return frappe, module


class _Doc:
    def __init__(self, roles=()):
        self.roles = [_Dict(role=r) for r in roles]
        self.save = MagicMock()
        self.insert = MagicMock()

    def append(self, field, row):
        self.roles.append(_Dict(row))


USER = "Reckon HRMS User - Acme Ltd"


class AccessTests(unittest.TestCase):
    def test_only_user_roles_are_added_once(self):
        _f, acc = _load()
        self.assertTrue(acc.is_user_role(USER))
        self.assertFalse(acc.is_user_role("Reckon HRMS Admin - Acme Ltd"))
        self.assertFalse(acc.is_user_role(None))
        self.assertEqual(acc.roles_to_add(["Employee", USER], [USER, "Reckon HRMS User - Beta", "Sales User"]),
                         ["Reckon HRMS User - Beta"])

    def _db(self, frappe, custom_role="CR-1", perm_row=None, perm_report=0):
        def get_value(doctype, filters, field=None):
            if doctype == "Custom Role":
                return custom_role
            if doctype == "Custom DocPerm" and isinstance(filters, dict):
                return perm_row
            if doctype == "Custom DocPerm":
                return perm_report
            return None

        frappe.db.exists.return_value = True
        frappe.db.get_value.side_effect = get_value

    def test_a_new_role_gets_a_report_only_permission_and_joins_the_custom_role(self):
        frappe, acc = _load()
        self._db(frappe)
        custom = _Doc(["Employee", "HR User"])
        perm = _Doc()
        frappe.get_doc.side_effect = lambda *a, **k: custom if a[0] == "Custom Role" else perm
        self.assertEqual(acc.grant([USER, "Sales User"]), [USER])
        perm_values = frappe.get_doc.call_args_list[0][0][0]
        self.assertEqual((perm_values["parent"], perm_values["role"], perm_values["report"]), ("Attendance", USER, 1))
        for right in ("read", "write", "create", "delete", "submit", "cancel"):
            self.assertEqual(perm_values[right], 0, right)
        perm.insert.assert_called_once()
        self.assertEqual([r.role for r in custom.roles], ["Employee", "HR User", USER])
        custom.save.assert_called_once()
        frappe.clear_cache.assert_called_once()

    def test_an_existing_zero_rights_row_gets_report_set(self):
        frappe, acc = _load()
        self._db(frappe, perm_row="PERM-1", perm_report=0)
        custom = _Doc([USER])
        frappe.get_doc.return_value = custom
        acc.grant([USER])
        frappe.db.set_value.assert_called_once_with("Custom DocPerm", "PERM-1", "report", 1)
        custom.save.assert_not_called()

    def test_nothing_changes_when_already_granted(self):
        frappe, acc = _load()
        self._db(frappe, perm_row="PERM-1", perm_report=1)
        frappe.get_doc.return_value = _Doc([USER])
        self.assertEqual(acc.grant([USER]), [])
        frappe.db.set_value.assert_not_called()
        frappe.clear_cache.assert_not_called()

    def test_without_a_custom_role_one_is_made_from_the_reports_roles(self):
        frappe, acc = _load()
        self._db(frappe, custom_role=None, perm_row="PERM-1", perm_report=1)
        frappe.get_all.return_value = ["Employee", "HR Manager"]
        custom = _Doc()
        frappe.get_doc.return_value = custom
        acc.grant([USER])
        self.assertEqual(frappe.get_doc.call_args[0][0]["doctype"], "Custom Role")
        self.assertEqual([r.role for r in custom.roles], ["Employee", "HR Manager", USER])
        custom.insert.assert_called_once()

    def test_a_new_company_role_is_granted_on_insert(self):
        _frappe, acc = _load()
        with patch.object(acc, "grant") as grant:
            acc.on_role_insert(_Dict(name=USER))
            acc.on_role_insert(_Dict(name="Reckon HRMS Admin - Acme Ltd"))
        grant.assert_called_once_with([USER])


if __name__ == "__main__":
    unittest.main()
