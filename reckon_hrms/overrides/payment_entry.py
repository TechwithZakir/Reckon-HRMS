"""One Payment Entry controller for sites that run HRMS and Reckon Accounts together.

Frappe keeps only the last installed app's ``override_doctype_class`` for a DocType. HRMS registers one for Payment
Entry (employee payments) and Reckon Accounts registers another (Office Expense, direct income/expense vouchers
with no party). Reckon HRMS installs after both, so its registration is the one that wins: it composes the others'
classes so none of their behaviour is dropped.
"""

from __future__ import annotations

from erpnext.accounts.doctype.payment_entry.payment_entry import (
    PaymentEntry as ERPNextPaymentEntry,
)


def compose(*classes) -> type:
    """A class that derives from every given Payment Entry class once, most specific first."""
    bases = []
    for cls in classes:
        if cls is not None and cls is not ERPNextPaymentEntry and cls not in bases:
            bases.append(cls)
    bases.append(ERPNextPaymentEntry)
    if len(bases) == 1:
        return ERPNextPaymentEntry
    return type("PaymentEntry", tuple(bases), {"__module__": __name__})


def _optional(path: str):
    module, _, name = path.rpartition(".")
    try:
        return getattr(__import__(module, fromlist=[name]), name)
    except (ImportError, AttributeError):
        return None


PaymentEntry = compose(
    _optional("reckon_accounts.overrides.payment_entry.PaymentEntry"),
    _optional("hrms.overrides.employee_payment_entry.EmployeePaymentEntry"),
)
