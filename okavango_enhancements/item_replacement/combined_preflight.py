import math

import frappe

from frappe.utils import cint, flt

from . import (
    api, stores, submission, restoration,
    stock_issue, automatic_draft,
    permissions as security
)

require = submission.require


def check_allocation(balance, required):

    require(bool(balance), "Replacement stock balance missing.")

    position = submission.stock_position(
        balance.get("actual_qty"),
        balance.get("reserved_qty"),
        required
    )

    submission.require_stock_clear({
        "stock_positions": [position],
        "actual_stock_sufficient":
            position["actual_stock_sufficient"],
        "allocation_review_required":
            position["allocation_review_required"]
    })

    for field in [
        "reserved_qty_for_production",
        "reserved_qty_for_sub_contract",
        "reserved_qty_for_production_plan",
        "reserved_stock"
    ]:

        value = flt(balance.get(field))

        require(
            math.isfinite(value) and value == 0,
            "Additional stock commitments require review: "
            + field
        )

    return position


def prepare_pair(request_name):

    # Internal preparation service only.
    # The caller owns the transaction and its locks.
    # No insert, submission or commit is permitted here.

    initial = frappe.get_doc(
        api.DOCTYPE, request_name
    )

    initial.check_permission("read")
    initial.check_permission("write")

    submission.require_store_company(initial.company)

    require(
        api.DRAFT_FLOW_READY
        and api.feature_enabled(initial.company),
        "Replacement processing is disabled."
    )

    # Lock invoice first, then request.

    invoice = frappe.get_doc(
        "Sales Invoice",
        initial.sales_invoice,
        for_update=True
    )

    request = frappe.get_doc(
        api.DOCTYPE,
        request_name,
        for_update=True
    )

    require(
        request.sales_invoice == invoice.name
        and request.company == initial.company,
        "Replacement identity changed."
    )

    require(
        not request.stock_entry
        and not request.original_stock_restoration,
        "Existing stock documents require review."
    )

    receipt, plan, accounting = (
        restoration.prepare_restoration(request_name)
    )

    row = request.items[0]

    require(
        row.original_item != row.replacement_item,
        "Original and replacement items must differ."
    )

    item = frappe.get_doc(
        "Item", row.replacement_item
    )

    qty = flt(row.replacement_qty)

    require(
        math.isfinite(qty)
        and qty > 0
        and flt(row.verified_qty) == qty,
        "Replacement quantity is invalid."
    )

    require(
        cint(item.is_stock_item)
        and cint(item.is_sales_item)
        and not cint(item.disabled)
        and not cint(item.has_batch_no)
        and not cint(item.has_serial_no)
        and item.stock_uom == row.replacement_uom,
        "Replacement item requires special stock review."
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

    stores.validate_warehouse(
        row.replacement_warehouse,
        request.company
    )

    # Check original and replacement Bin rows
    # in a consistent locking order.

    bin_fields = [
        "actual_qty", "reserved_qty"
    ]

    meta = frappe.get_meta("Bin")

    for field in [
        "reserved_qty_for_production",
        "reserved_qty_for_sub_contract",
        "reserved_qty_for_production_plan",
        "reserved_stock"
    ]:

        if meta.has_field(field):
            bin_fields.append(field)

    selected = ", ".join(
        "`" + name + "`"
        for name in bin_fields
    )

    positions = {}

    keys = {
        (row.original_item, plan["warehouse"]),
        (
            row.replacement_item,
            row.replacement_warehouse
        )
    }

    for code, warehouse in sorted(keys):

        found = frappe.db.sql(
            f"""
            SELECT {selected}
            FROM `tabBin`
            WHERE item_code = %s
              AND warehouse = %s
            FOR UPDATE
            """,
            (code, warehouse),
            as_dict=True
        )

        require(
            len(found) == 1,
            "Stock balance missing or ambiguous."
        )

        positions[(code, warehouse)] = found[0]

    replacement_position = check_allocation(
        positions[(
            row.replacement_item,
            row.replacement_warehouse
        )],
        qty
    )

    settings = frappe.get_cached_doc(
        api.SETTINGS
    )

    fields = automatic_draft.ACCOUNTING_FIELDS[
        request.company
    ]

    account = settings.get(fields[0])
    center = settings.get(fields[1])

    require(
        account and center,
        "Replacement accounting settings incomplete."
    )

    issue = stock_issue.build_draft(
        invoice,
        [{
            "item_code": row.replacement_item,
            "warehouse": row.replacement_warehouse,
            "qty": qty
        }],
        account,
        center
    )

    issue.set(
        security.STOCK_LINK,
        request.name
    )

    issue.remarks = (
        f"Replacement Request: {request.name}; "
        f"Sales Invoice: {invoice.name}. "
        "Controlled stock replacement."
    )

    submission.verify_entry_items(
        request, issue, account, center
    )

    require(
        frappe.has_permission("Stock Entry", "create")
        and frappe.has_permission("Stock Entry", "submit"),
        "Stores Stock Entry permissions required."
    )

    require(
        receipt.is_new()
        and issue.is_new()
        and receipt.docstatus == 0
        and issue.docstatus == 0,
        "Both Stock Entries must be unsaved drafts."
    )

    return {
        "request": request.name,
        "invoice": invoice.name,
        "company": request.company,
        "receipt": receipt,
        "issue": issue,
        "restoration_plan": plan,
        "original_accounting": accounting,
        "replacement_expense_account": account,
        "replacement_cost_center": center,
        "replacement_stock_position":
            replacement_position,
        "posting_authorised": False
    }
