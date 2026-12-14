from .delivery_time import time_requires_review
import math

from frappe.utils import flt, cint

from . import movement


CORRECTION_READY = True


def plan_row(
    invoice,
    row,
    dispatch_state,
    physical_state,
    qty_to_replace
):

    result = {
        "original_item": row.get("item_code"),
        "warehouse": row.get("invoice_warehouse"),
        "restore_qty": 0,
        "historical_stock_value": 0,
        "historical_unit_cost": 0,
        "restore_required": False,
        "replacement_issue_required": False,
        "invoice_modification_required": False,
        "receipt_modification_required": False,
        "posting_authorised": False
    }

    def route(code):

        result["route"] = code
        return result

    if cint(invoice.get("docstatus")) not in (0, 1):

        return route("INELIGIBLE_INVOICE")

    if dispatch_state in (
        "DISPATCHED", "PARTIALLY_DISPATCHED"
    ):

        return route("RETURN_OR_EXCHANGE_REVIEW")

    if dispatch_state != "NOT_DISPATCHED":

        return route("DISPATCH_VERIFICATION_REQUIRED")

    if time_requires_review(invoice.get("company"), invoice.get("actual_delivery_time")):

        return route("DELIVERY_EVIDENCE_REVIEW")

    if invoice.get("order_status") not in (
        "Ordered", "Delayed", "Ready"
    ):

        return route("ORDER_STATUS_REVIEW")

    if row.get("review_flags"):

        result["review_flags"] = row["review_flags"]

        return route("MANUAL_STOCK_REVIEW")

    if physical_state not in (
        "PRESENT", "UNAVAILABLE"
    ):

        return route("PHYSICAL_VERIFICATION_REQUIRED")

    requested = flt(qty_to_replace)
    billed = flt(row.get("invoice_qty"))
    stock_qty = flt(row.get("stock_qty"))
    conversion = flt(row.get("conversion_factor"))

    numbers = [
        requested, billed, stock_qty, conversion
    ]

    if (
        not all(math.isfinite(n) for n in numbers)
        or min(numbers) <= 0
        or requested > billed
        or abs(billed * conversion - stock_qty) > 0.000001
    ):

        return route("QUANTITY_REVIEW")

    if cint(invoice.get("docstatus")) == 0:

        return route("DRAFT_INVOICE_REVIEW")

    if invoice.get("is_pos"):

        return route("POS_TRANSACTION_REVIEW")

    if invoice.get("smart_invoice_reference_present"):

        return route("FISCAL_TRANSACTION_REVIEW")

    state = row.get("movement_state")

    if state == "NO_DIRECT_STOCK_DEDUCTION":

        if (
            cint(invoice.get("update_stock"))
            or flt(row.get("total_stock_deducted"))
            or row.get("invoice_ledger_entries")
            or row.get("delivery_ledger_entries")
        ):

            return route("LEDGER_EVIDENCE_REVIEW")

        result["replacement_issue_required"] = True

        return route("REPLACEMENT_ISSUE_ONLY")

    if state != "INVOICE_STOCK_DEDUCTED":

        return route("MANUAL_STOCK_REVIEW")

    if physical_state == "UNAVAILABLE":

        return route("INVENTORY_DISCREPANCY_REVIEW")

    if not cint(invoice.get("update_stock")):

        return route("LEDGER_EVIDENCE_REVIEW")

    if flt(row.get("delivery_stock_deducted")):

        return route("DELIVERY_STOCK_REVIEW")

    if (
        abs(
            flt(row.get("invoice_stock_deducted"))
            - stock_qty
        ) > 0.000001
    ):

        return route("PARTIAL_DEDUCTION_REVIEW")

    entries = row.get("invoice_ledger_entries") or []

    if not entries:

        return route("LEDGER_EVIDENCE_MISSING")

    restored_qty = 0
    stock_value = 0

    for entry in entries:

        actual = flt(entry.get("actual_qty"))
        value = flt(
            entry.get("stock_value_difference")
        )

        if (
            not math.isfinite(actual)
            or not math.isfinite(value)
            or actual >= 0
            or value > 0
            or entry.get("item_code")
                != row.get("item_code")
            or entry.get("warehouse")
                != row.get("invoice_warehouse")
            or entry.get("voucher_detail_no")
                != row.get("invoice_item_row")
            or entry.get("voucher_no")
                != invoice.get("sales_invoice")
        ):

            return route("LEDGER_EVIDENCE_MISMATCH")

        restored_qty += abs(actual)
        stock_value += abs(value)

    if abs(restored_qty - stock_qty) > 0.000001:

        return route("LEDGER_QUANTITY_MISMATCH")

    if stock_value <= 0:

        return route("VALUATION_REVIEW")

    # Verify the full ledger above, then cost only the selected units.
    from decimal import Decimal
    units = float(Decimal(str(requested)) * Decimal(str(conversion)))
    if not math.isfinite(units) or units <= 0 or units > restored_qty + 0.000001:
        return route("QUANTITY_REVIEW")
    units = restored_qty if requested == billed else units
    result.update({
        "restore_qty": units,
        "stock_uom": row.get("stock_uom"),
        "historical_stock_value": stock_value * (units / restored_qty),
        "historical_unit_cost":
            stock_value / restored_qty,
        "restore_required": True,
        "replacement_issue_required": True
    })

    return route("RESTORE_ORIGINAL_AND_ISSUE_REPLACEMENT")


def inspect_plan(
    invoice_name,
    original_row,
    dispatch_state,
    physical_state,
    qty_to_replace
):

    evidence = movement.inspect_invoice(
        invoice_name, [original_row]
    )

    rows = evidence.get("items") or []

    if len(rows) != 1:

        return {
            "route": "MANUAL_STOCK_REVIEW",
            "posting_authorised": False
        }

    result = plan_row(
        evidence,
        rows[0],
        dispatch_state,
        physical_state,
        qty_to_replace
    )

    result.update({
        "sales_invoice": invoice_name,
        "company": evidence["company"],
        "original_invoice_item": original_row,
        "physical_stock_state": physical_state,
        "dispatch_state": dispatch_state
    })

    return result
