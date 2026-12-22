
import math
import frappe
from .delivery_time import time_requires_review

from frappe.utils import cint, flt

from . import stock_correction, submission

require = submission.require

SUPPORTED_ROUTES = {
    "REPLACEMENT_ISSUE_ONLY",
    "RESTORE_ORIGINAL_AND_ISSUE_REPLACEMENT"
}


def validate_invoice(invoice, row_id=None, quantity=None, previous=None):

    require(
        invoice.docstatus == 1
        and not cint(invoice.is_return),
        "Only submitted original invoices are eligible."
    )

    require(
        not invoice.get("custom_smart_invoice_no")
        and not invoice.get("smart_invoice_no"),
        "Fiscal invoice requires separate review."
    )

    require(loyalty_clear(invoice),
            "Loyalty redemption or a non-zero or incomplete points record requires review.")

    require(
        not cint(invoice.is_pos),
        "POS transaction requires separate review."
    )

    require(
        invoice.custom_order_status in (
            "Ordered", "Delayed", "Ready"
        ),
        f"Order status {invoice.custom_order_status or 'unset'} requires dispatch review."
    )
    require(
        not time_requires_review(invoice.company, invoice.custom_actual_delivery_time),
        f"Actual Delivery Time is recorded as {invoice.custom_actual_delivery_time}. "
        "Confirm handover with Dispatch before requesting a replacement."
    )

    from .selection import find_line, validate_quantity
    require(bool(invoice.items), "Invoice has no lines.")
    row = find_line(invoice, row_id) if row_id is not None else None
    require(row or quantity is None, "Choose an invoice line.")
    qty = validate_quantity(row, quantity) if quantity is not None else None

    require(
        not frappe.db.count("Accounting Dimension")
        and not invoice.get("project")
        and not any(line.get("project") for line in invoice.items),
        "Special accounting dimensions require review."
    )

    company = frappe.get_cached_doc(
        "Company", invoice.company
    )

    require(
        cint(company.enable_perpetual_inventory)
        and company.default_currency == "ZMW"
        and invoice.currency == "ZMW",
        "Unsupported inventory accounting configuration."
    )

    # The handover covers the whole order. Check all lines, even unchanged ones.
    from .selection import service_ids
    charges = service_ids(invoice)
    require(len(charges) < len(invoice.items), "Invoice contains no replaceable products.")
    for line in invoice.items:
        if line.name in charges:
            continue
        validate_quantity(line, line.qty)
        item = frappe.get_cached_doc("Item", line.item_code)
        require(
            not cint(item.disabled) and cint(item.is_stock_item)
            and not cint(item.has_batch_no) and not cint(item.has_serial_no)
            and flt(line.qty) > 0 and line.warehouse,
            "Original item or warehouse requires separate stock review."
        )
        warehouse = frappe.get_cached_doc("Warehouse", line.warehouse)
        require(
            warehouse.company == invoice.company and not cint(warehouse.disabled)
            and not cint(warehouse.is_group),
            "Original warehouse requires company stock review."
        )

    from .history import references
    prior = references(previous or [])
    require(
        not frappe.db.exists(
            "Stock Entry",
            {
                "sales_invoice_no": invoice.name,
                **({"name": ["not in", list(prior)]} if prior else {}),
                "docstatus": ["!=", 2]
            }
        ),
        "Existing linked Stock Entry requires review."
    )

    # Preliminary route assessment only.
    # These assumptions do not constitute physical
    # stock verification or customer handover evidence.

    from . import movement
    evidence = movement.inspect_invoice(invoice.name)
    plans = {}
    for entry in evidence["items"]:
        key = entry["invoice_item_row"]
        if key in charges:
            require(entry["review_flags"] == ["NON_STOCK_ITEM"] and not entry["invoice_ledger_entries"]
                    and not entry["delivery_ledger_entries"], "Service line has stock or review evidence.")
            continue
        line = find_line(invoice, key)
        amount = qty if qty is not None and key == row.name else line.qty
        current = stock_correction.plan_row(
            evidence, entry, "NOT_DISPATCHED", "PRESENT", amount
        )
        require(current["route"] in SUPPORTED_ROUTES,
                "Original stock movement requires review: " + current["route"])
        plans[key] = current
    require(set(plans) == {r.name for r in invoice.items} - charges,
            "Incomplete stock movement evidence.")
    routes = {p["route"] for p in plans.values()}
    require(len(routes) == 1, "Mixed stock routes require review.")
    return routes.pop()


def validate_selection(request, invoice):

    from .selection import allocations
    allocations(request, invoice)
    for row in request.items:
        validate_substitute(row)


def validate_substitute(row):
    item = frappe.get_cached_doc(
        "Item", row.replacement_item
    )

    qty = flt(row.replacement_qty)

    require(
        math.isfinite(qty)
        and qty > 0
        and not cint(item.disabled)
        and cint(item.is_stock_item)
        and cint(item.is_sales_item)
        and not cint(item.has_batch_no)
        and not cint(item.has_serial_no)
        and item.stock_uom == row.replacement_uom,
        "Replacement item requires separate stock review."
    )

    if cint(frappe.db.get_value(
        "UOM",
        item.stock_uom,
        "must_be_whole_number"
    )):

        require(
            qty.is_integer(),
            "Replacement quantity must be a whole number."
        )


def verify_created(request, route):

    require(
        request.docstatus == 0
        and request.replacement_status == "Pending Stores",
        "Unexpected replacement creation status."
    )

    if route == "REPLACEMENT_ISSUE_ONLY":

        require(
            bool(request.stock_entry),
            "Required replacement Stock Entry draft "
            "could not be created."
        )

        entry = frappe.get_doc(
            "Stock Entry", request.stock_entry
        )

        require(
            entry.docstatus == 0
            and entry.company == request.company
            and entry.stock_entry_type == "Replacements"
            and entry.purpose == "Material Issue"
            and entry.sales_invoice_no == request.sales_invoice
            and entry.get(
                "custom_okavango_replacement_request"
            ) == request.name,
            "Invalid automatically created Stock Entry."
        )

    else:

        require(
            not request.stock_entry
            and not request.original_stock_restoration,
            "Unexpected stock correction document."
        )


def loyalty_clear(invoice):
    if (cint(invoice.get("redeem_loyalty_points")) or flt(invoice.get("loyalty_amount"))
            or flt(invoice.get("loyalty_points"))):
        return False
    if not invoice.get("loyalty_program"):
        return True
    if not invoice.get("name"):
        return False
    # Inspect each entry. An earn and redemption must never cancel each other out.
    entries = frappe.get_all(
        "Loyalty Point Entry",
        filters={"invoice": invoice.name, "docstatus": ["!=", 2]},
        fields=["loyalty_points"], limit_page_length=0,
    )
    return all(row.get("loyalty_points") == 0 for row in entries)
