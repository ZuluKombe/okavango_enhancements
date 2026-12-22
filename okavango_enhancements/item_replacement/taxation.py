import frappe
from frappe import _
from frappe.utils import cint, flt


def tax_signature(rows):

    return [
        (
            row.charge_type,
            row.account_head,
            flt(row.rate),
            cint(row.included_in_print_rate),
        )
        for row in rows
    ]


def prepare_replacement_tax(original, replacement):
    """Retired legacy replacement service."""
    frappe.throw('This legacy replacement function has been retired. Use the controlled Stores stock replacement process. The original customer invoice must remain unchanged.')
