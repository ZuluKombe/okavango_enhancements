
import math
import frappe

from frappe.utils import cint, flt

from . import stock_correction, submission

require = submission.require

SUPPORTED_ROUTES = {
    "REPLACEMENT_ISSUE_ONLY",
    "RESTORE_ORIGINAL_AND_ISSUE_REPLACEMENT"
}


def validate_invoice(invoice):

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

    require(
        not invoice.get("loyalty_program")
        and not cint(invoice.get("redeem_loyalty_points"))
        and not flt(invoice.get("loyalty_amount")),
        "Loyalty transaction requires separate review."
    )

    require(
        not cint(invoice.is_pos),
        "POS transaction requires separate review."
    )

    require(
        invoice.custom_order_status in (
            "Ordered", "Delayed", "Ready"
        )
        and not invoice.custom_actual_delivery_time,
        "Invoice dispatch status requires separate review."
    )

    require(
        len(invoice.items) == 1,
        "Multi-item invoices require separate review."
    )

    require(
        not frappe.db.count("Accounting Dimension")
        and not invoice.get("project")
        and not invoice.items[0].get("project"),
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

    row = invoice.items[0]

    original_item = frappe.get_cached_doc(
        "Item", row.item_code
    )

    require(
        not cint(original_item.disabled)
        and cint(original_item.is_stock_item)
        and not cint(original_item.has_batch_no)
        and not cint(original_item.has_serial_no),
        "Original item requires separate stock review."
    )

    require(
        bool(row.warehouse),
        "Original warehouse is missing."
    )

    warehouse = frappe.get_cached_doc(
        "Warehouse", row.warehouse
    )

    require(
        warehouse.company == invoice.company
        and not cint(warehouse.disabled)
        and not cint(warehouse.is_group),
        "Original warehouse requires company stock review."
    )

    require(
        not frappe.db.exists(
            "Stock Entry",
            {
                "sales_invoice_no": invoice.name,
                "docstatus": ["!=", 2]
            }
        ),
        "Existing linked Stock Entry requires review."
    )

    # Preliminary route assessment only.
    # These assumptions do not constitute physical
    # stock verification or customer handover evidence.

    plan = stock_correction.inspect_plan(
        invoice.name,
        row.name,
        "NOT_DISPATCHED",
        "PRESENT",
        flt(row.qty)
    )

    require(
        plan["route"] in SUPPORTED_ROUTES,
        "Original stock movement requires review: "
        + plan["route"]
    )

    return plan["route"]


def validate_selection(request, invoice):

    require(
        len(request.items) == 1,
        "Only one replacement row is currently supported."
    )

    row = request.items[0]
    original = invoice.items[0]

    require(
        row.original_invoice_item == original.name
        and abs(
            flt(row.qty_to_replace) - flt(original.qty)
        ) < 0.000001,
        "Partial original item replacement requires review."
    )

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

    # Conservative pilot: check replacement availability
    # in the original invoice's warehouse.
    # Stores will verify and lock stock again before posting.

    position = frappe.db.get_value(
        "Bin",
        {
            "item_code": item.name,
            "warehouse": original.warehouse
        },
        [
            "actual_qty",
            "reserved_qty",
            "valuation_rate",
            "stock_value"
        ],
        as_dict=True
    )

    require(
        bool(position),
        "Replacement stock is unavailable in the original warehouse."
    )

    actual = flt(position.actual_qty)
    reserved = flt(position.reserved_qty)
    valuation = flt(position.valuation_rate)
    value = flt(position.stock_value)

    require(
        all(math.isfinite(n) for n in [
            actual, reserved, valuation, value
        ])
        and valuation > 0
        and value > 0,
        "Replacement stock valuation requires review."
    )

    require(
        actual - max(reserved, 0) >= qty,
        "Insufficient unreserved replacement stock."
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
