import frappe
from frappe import _
from frappe.utils import flt, now_datetime

from okavango_enhancements.item_replacement import (
    movement,
    planner,
)


PHYSICAL_STOCK_STATES = {
    "UNKNOWN",
    "PRESENT",
    "UNAVAILABLE",
    "UNCERTAIN",
}


def recommend_route(
    docstatus,
    movement_state,
    flags,
    dispatch_state,
    physical_stock_state,
):

    if physical_stock_state not in PHYSICAL_STOCK_STATES:
        frappe.throw(_("Invalid physical stock condition."))

    route = planner.decide_route(
        docstatus,
        movement_state,
        flags,
        dispatch_state,
    )

    if route in {
        "INELIGIBLE_INVOICE",
        "SPECIAL_ITEM_REVIEW",
        "RETURN_OR_EXCHANGE_REVIEW",
        "MANUAL_TRANSACTION_REVIEW",
        "MANUAL_DELIVERY_STOCK_REVIEW",
    }:
        return route

    if physical_stock_state == "UNKNOWN":
        return "PHYSICAL_VERIFICATION_REQUIRED"

    if physical_stock_state == "UNCERTAIN":
        return "PHYSICAL_STOCK_REVIEW"

    if (
        physical_stock_state == "UNAVAILABLE"
        and movement_state == "INVOICE_STOCK_DEDUCTED"
    ):
        return "INVENTORY_DISCREPANCY_REVIEW"

    return route


def validate_physical_verification(doc):

    selected = [
        row.original_invoice_item
        for row in doc.items
    ]

    # Always read current information from this site.
    result = movement.inspect_invoice(
        doc.sales_invoice,
        list(dict.fromkeys(selected)),
    )

    if result["company"] != doc.company:
        frappe.throw(
            _("Invoice company has changed.")
        )

    evidence = {
        row["invoice_item_row"]: row
        for row in result["items"]
    }

    all_verified = bool(doc.items)

    for row in doc.items:

        current = evidence.get(
            row.original_invoice_item
        )

        if not current:
            frappe.throw(
                _("Original invoice item no longer exists.")
            )

        if (
            current["item_code"] != row.original_item
            or current["invoice_uom"] != row.original_uom
            or current["invoice_warehouse"]
                != row.original_warehouse
            or abs(
                current["invoice_qty"]
                - flt(row.original_qty)
            ) > 0.000001
            or flt(row.qty_to_replace)
                > current["invoice_qty"]
        ):
            frappe.throw(
                _("Row {0}: Original invoice has changed. "
                  "Replacement requires review.")
                .format(row.idx)
            )

        dispatch = row.dispatch_state or "UNKNOWN"

        physical = (
            row.original_physical_stock_state
            or "UNKNOWN"
        )

        if dispatch not in planner.PHYSICAL_STATES:
            frappe.throw(_("Invalid dispatch state."))

        if physical not in PHYSICAL_STOCK_STATES:
            frappe.throw(_("Invalid physical stock state."))

        row.dispatch_state = dispatch
        row.original_physical_stock_state = physical

        remarks = str(
            row.physical_verification_evidence or ""
        ).strip()

        if (
            dispatch != "UNKNOWN"
            or physical != "UNKNOWN"
        ) and not remarks:

            frappe.throw(
                _("Row {0}: Physical verification "
                  "evidence is required.")
                .format(row.idx)
            )

        flags = list(current["review_flags"])

        deducted = flt(
            current["total_stock_deducted"]
        )

        expected = flt(current["stock_qty"])

        if (
            deducted > 0
            and abs(deducted - expected) > 0.000001
        ):
            flags.append("PARTIAL_STOCK_DEDUCTION")

        row.detected_movement_state = (
            current["movement_state"]
        )

        row.detected_stock_deducted = deducted

        row.recommended_route = recommend_route(
            result["docstatus"],
            current["movement_state"],
            flags,
            dispatch,
            physical,
        )

        row.transaction_review_flags = "\n".join(
            sorted(set(flags))
        )

        if (
            dispatch == "UNKNOWN"
            or physical in {"UNKNOWN", "UNCERTAIN"}
            or not remarks
            or not row.replacement_warehouse
            or flt(row.replacement_qty) <= 0
            or abs(
                flt(row.verified_qty)
                - flt(row.replacement_qty)
            ) > 0.000001
        ):
            all_verified = False

    doc.physical_verification_complete = int(
        all_verified
    )

    if all_verified:
        doc.physically_verified_by = frappe.session.user
        doc.physically_verified_on = now_datetime()
    else:
        doc.physically_verified_by = None
        doc.physically_verified_on = None

    # Verification never submits documents or posts stock.
