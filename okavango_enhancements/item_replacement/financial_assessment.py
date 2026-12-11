from decimal import Decimal, ROUND_HALF_UP

import frappe
from frappe import _
from frappe.utils import cint

from . import api


def require(condition, message):

    if not condition:
        frappe.throw(_(message))


def money(value):

    try:
        amount = Decimal(str(value))
    except Exception:
        frappe.throw(_("Invalid monetary amount."))

    require(
        amount.is_finite(),
        "Invalid monetary amount."
    )

    return amount.quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP
    )


def compare_amounts(original_total, replacement_total, outstanding):
    """Retired legacy replacement service."""
    frappe.throw('This legacy replacement function has been retired. Use the controlled Stores stock replacement process. The original customer invoice must remain unchanged.')


def invoice_total(doc):

    if (
        not cint(doc.get("disable_rounded_total"))
        and doc.get("rounded_total")
    ):
        return money(doc.rounded_total)

    return money(doc.grand_total)


FINANCE_ROLE = "Okavango Replacement Finance"


def require_finance_actor(request=None):
    """Retired legacy replacement service."""
    frappe.throw('This legacy replacement function has been retired. Use the controlled Stores stock replacement process. The original customer invoice must remain unchanged.')


def assess_proposal(request_name, proposal):
    """Retired legacy replacement service."""
    frappe.throw('This legacy replacement function has been retired. Use the controlled Stores stock replacement process. The original customer invoice must remain unchanged.')
