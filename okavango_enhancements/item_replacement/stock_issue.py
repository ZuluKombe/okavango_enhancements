import math
from collections import defaultdict

import frappe

from frappe import _
from frappe.utils import cint, flt, today


ENTRY_TYPE = "Replacements"

COMPANIES = {
    "Okavango Foods Limited",
    "Okavango Catering Limited"
}


def require(condition, message):
    if not condition:
        frappe.throw(_(message))


def build_draft(invoice, lines, expense_account, cost_center):

    # Internal document preparation only.
    # Never inserts, submits or commits.
    # The request workflow must validate posting eligibility
    # before this document can be saved or submitted.

    company = invoice.company

    require(
        company in COMPANIES,
        "Unsupported replacement company."
    )

    require(
        bool(invoice.name) and bool(lines),
        "Invoice and replacement items are required."
    )

    require(
        cint(invoice.docstatus) in (0, 1)
        and not cint(invoice.is_return),
        "Invalid original Sales Invoice."
    )

    entry_type = frappe.get_doc(
        "Stock Entry Type", ENTRY_TYPE
    )

    require(
        entry_type.purpose == "Material Issue",
        "Replacements must be a Material Issue."
    )

    account = frappe.get_doc(
        "Account", expense_account
    )

    require(
        account.company == company
        and account.root_type == "Expense"
        and not cint(account.is_group)
        and not cint(account.disabled),
        "A valid company expense account is required."
    )

    center = frappe.get_doc(
        "Cost Center", cost_center
    )

    require(
        center.company == company
        and not cint(center.is_group)
        and not cint(center.get("disabled")),
        "Invalid company cost centre."
    )

    entry = frappe.new_doc("Stock Entry")

    entry.company = company
    entry.stock_entry_type = ENTRY_TYPE
    entry.purpose = "Material Issue"
    entry.sales_invoice_no = invoice.name
    entry.posting_date = today()

    entry.remarks = (
        f"Customer item replacement against "
        f"Sales Invoice {invoice.name}"
    )

    totals = defaultdict(float)

    for line in lines:

        code = line.get("item_code")
        warehouse = line.get("warehouse")
        qty = flt(line.get("qty"))

        require(
            math.isfinite(qty) and qty > 0,
            "Replacement quantity must be positive."
        )

        item = frappe.get_doc("Item", code)

        require(
            not cint(item.disabled)
            and cint(item.is_stock_item)
            and cint(item.is_sales_item),
            "Replacement item must be an active stock item."
        )

        require(
            not cint(item.has_batch_no)
            and not cint(item.has_serial_no),
            "Batch or serial items require separate review."
        )

        if cint(frappe.db.get_value(
            "UOM", item.stock_uom,
            "must_be_whole_number"
        )):
            require(
                qty.is_integer(),
                "Replacement quantity must be a whole number."
            )

        wh = frappe.get_doc("Warehouse", warehouse)

        require(
            wh.company == company
            and not cint(wh.is_group)
            and not cint(wh.disabled),
            "Invalid replacement source warehouse."
        )

        totals[(code, warehouse)] += qty

        entry.append("items", {
            "item_code": code,
            "item_name": item.item_name,
            "qty": qty,
            "uom": item.stock_uom,
            "stock_uom": item.stock_uom,
            "conversion_factor": 1,
            "transfer_qty": qty,
            "s_warehouse": warehouse,
            "t_warehouse": None,
            "expense_account": account.name,
            "cost_center": center.name
        })

    for (code, warehouse), required_qty in totals.items():

        actual_qty = flt(frappe.db.get_value(
            "Bin",
            {
                "item_code": code,
                "warehouse": warehouse
            },
            "actual_qty"
        ))

        require(
            required_qty <= actual_qty,
            f"Insufficient actual stock for {code} "
            f"in {warehouse}. "
            f"Required: {required_qty}; "
            f"Actual: {actual_qty}"
        )

    return entry
