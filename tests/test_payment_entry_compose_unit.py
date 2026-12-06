import sys
import types
import unittest

# ERPNext is not installed where the unit tests run: a stand-in is enough to check the class composition.
erpnext = types.ModuleType("erpnext")
for name in ("accounts", "accounts.doctype", "accounts.doctype.payment_entry"):
    sys.modules.setdefault(f"erpnext.{name}", types.ModuleType(f"erpnext.{name}"))
pe = types.ModuleType("erpnext.accounts.doctype.payment_entry.payment_entry")


class _PaymentEntry:
    def hello(self):
        return ["erpnext"]


pe.PaymentEntry = _PaymentEntry
sys.modules.setdefault("erpnext", erpnext)
sys.modules["erpnext.accounts.doctype.payment_entry.payment_entry"] = pe

from reckon_hrms.overrides.payment_entry import compose


class AccountsPE(_PaymentEntry):
    def hello(self):
        return ["accounts", *super().hello()]


class HrmsPE(_PaymentEntry):
    def hello(self):
        return ["hrms", *super().hello()]


class ComposeTests(unittest.TestCase):
    def test_keeps_both_behaviours_in_order(self):
        cls = compose(AccountsPE, HrmsPE)
        self.assertEqual(cls().hello(), ["accounts", "hrms", "erpnext"])

    def test_missing_app_is_skipped_and_alone_is_the_base(self):
        self.assertIs(compose(None, None), _PaymentEntry)
        self.assertEqual(compose(None, HrmsPE)().hello(), ["hrms", "erpnext"])
