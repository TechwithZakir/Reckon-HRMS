"""One Payment Entry controller for sites that run HRMS and Reckon Accounts together.

Frappe keeps only the last installed app's ``override_doctype_class`` for a DocType. HRMS registers one for Payment
Entry (employee payments), ReckonBooks registers another (Office Expense) and Reckon Accounts a third (direct
income/expense vouchers with no party). Reckon HRMS installs after them, so its registration is the one that wins:
it composes the others' classes so none of their behaviour is dropped. Leave an app out of the list below and its
Payment Entry behaviour silently stops happening: that is how Office Expense came to fail with "Party Type is
mandatory" once it moved from reckon_accounts into reckon_accounts_saas.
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
    # ReckonBooks owns Office Expense since the carve-out; reckon_accounts still has it
    # on sites that have not moved, and _optional drops whichever app is not there.
    _optional("reckon_accounts_saas.overrides.payment_entry.PaymentEntry"),
    _optional("reckon_accounts.overrides.payment_entry.PaymentEntry"),
    _optional("hrms.overrides.employee_payment_entry.EmployeePaymentEntry"),
)
