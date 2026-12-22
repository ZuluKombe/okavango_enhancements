import frappe
from frappe import _
from frappe.utils import flt

from okavango_enhancements.item_replacement.movement import (
    inspect_invoice,
)


POSTING_READY = True

PHYSICAL_STATES = {
    "UNKNOWN",
    "NOT_DISPATCHED",
    "DISPATCHED",
    "PARTIALLY_DISPATCHED",
}


def decide_route(
    docstatus,
    movement_state,
    review_flags=None,
    physical_state="UNKNOWN",
):
    flags = set(review_flags or [])

    if physical_state not in PHYSICAL_STATES:
        frappe.throw(_("Invalid physical delivery state."))

    if docstatus not in (0, 1):
        return "INELIGIBLE_INVOICE"

    if flags.intersection({
        "NON_STOCK_ITEM",
        "PRODUCT_BUNDLE",
    }):
        return "SPECIAL_ITEM_REVIEW"

    if physical_state in {
        "DISPATCHED",
        "PARTIALLY_DISPATCHED",
    }:
        return "RETURN_OR_EXCHANGE_REVIEW"

    if flags:
        return "MANUAL_TRANSACTION_REVIEW"

    if physical_state == "UNKNOWN":
        return "PHYSICAL_VERIFICATION_REQUIRED"

    if docstatus == 0:

        if movement_state != "NO_DIRECT_STOCK_DEDUCTION":
            return "MANUAL_TRANSACTION_REVIEW"

        return "DRAFT_INVOICE_REVIEW"

    if movement_state == "NO_DIRECT_STOCK_DEDUCTION":
        return "REPLACEMENT_ISSUE_ONLY"

    if movement_state == "INVOICE_STOCK_DEDUCTED":
        return "RESTORE_ORIGINAL_AND_ISSUE_REPLACEMENT"

    if movement_state == "DELIVERY_STOCK_DEDUCTED":
        return "MANUAL_DELIVERY_STOCK_REVIEW"

    return "MANUAL_TRANSACTION_REVIEW"


def payment_position(invoice):
    total = flt(invoice["grand_total"])
    outstanding = flt(invoice["outstanding_amount"])

    if invoice["docstatus"] == 0:
        return "DRAFT"

    if outstanding < -0.005:
        return "CUSTOMER_CREDIT_REVIEW"

    if abs(outstanding) <= 0.005:
        return "NO_OUTSTANDING_BALANCE"

    if outstanding >= total - 0.005:
        return "OUTSTANDING"

    return "PARTIALLY_OUTSTANDING"


def build_plan(invoice_name, row_ids=None):

    # Internal, read-only planning service.
    # No stock or financial posting is permitted.

    invoice = inspect_invoice(
        invoice_name, row_ids
    )

    position = payment_position(invoice)

    items = []

    for row in invoice["items"]:

        route = decide_route(
            docstatus=invoice["docstatus"],
            movement_state=row["movement_state"],
            review_flags=row["review_flags"],
            physical_state="UNKNOWN",
        )

        items.append({
            "invoice_item_row":
                row["invoice_item_row"],
            "item_code":
                row["item_code"],
            "invoice_qty":
                row["invoice_qty"],
            "invoice_stock_deducted":
                row["invoice_stock_deducted"],
            "delivery_stock_deducted":
                row["delivery_stock_deducted"],
            "movement_state":
                row["movement_state"],
            "proposed_route": route,
            "review_flags":
                row["review_flags"],
            "physical_verification_required": True,
            "posting_authorised": False,
        })

    return {
        "sales_invoice": invoice["sales_invoice"],
        "company": invoice["company"],
        "currency": invoice["currency"],
        "invoice_status": invoice["invoice_status"],
        "payment_position": position,
        "grand_total": invoice["grand_total"],
        "outstanding_amount":
            invoice["outstanding_amount"],
        "preserve_original_payment": True,
        "fiscal_document_review_required":
            invoice["docstatus"] == 1,
        "smart_invoice_reference_present":
            invoice["smart_invoice_reference_present"],
        "items": items,
        "stock_posting_enabled": False,
        "financial_posting_enabled": False,
        "posting_authorised": False,
    }
