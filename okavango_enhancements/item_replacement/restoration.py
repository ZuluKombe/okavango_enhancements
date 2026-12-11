import frappe

from frappe.utils import cint, flt, today

from . import (
    api,
    stores,
    submission,
    stock_correction,
    permissions as security
)


require = submission.require


def original_accounting(invoice, plan):

    require(
        len(invoice.items) == 1,
        "Multi-item accounting requires review."
    )

    company = frappe.get_doc("Company", invoice.company)

    require(
        cint(company.enable_perpetual_inventory),
        "Perpetual inventory is required."
    )

    require(
        company.default_currency == "ZMW"
        and invoice.currency == "ZMW",
        "Foreign currency accounting requires review."
    )

    entries = frappe.get_all(
        "GL Entry",
        filters={
            "voucher_type": "Sales Invoice",
            "voucher_no": invoice.name,
            "is_cancelled": 0
        },
        fields=[
            "name", "account", "company",
            "debit", "credit", "cost_center"
        ],
        limit_page_length=0
    )

    require(bool(entries), "Original GL evidence missing.")

    require(
        all(row.company == invoice.company for row in entries),
        "GL company mismatch."
    )

    expense = []
    inventory = []

    for row in entries:

        account = frappe.get_doc("Account", row.account)

        if (
            account.root_type == "Expense"
            and flt(row.debit) > 0
        ):
            expense.append(row)

        if (
            account.account_type == "Stock"
            and flt(row.credit) > 0
        ):
            inventory.append(row)

    require(
        len(expense) == 1 and len(inventory) == 1,
        "Original stock accounting is ambiguous."
    )

    cost = flt(plan["historical_stock_value"])

    require(
        abs(flt(expense[0].debit) - cost) < 0.005
        and abs(flt(inventory[0].credit) - cost) < 0.005,
        "Original GL and Stock Ledger values differ."
    )

    require(
        expense[0].account == invoice.items[0].expense_account,
        "Original expense account mismatch."
    )

    require(
        expense[0].cost_center
        and expense[0].cost_center == invoice.items[0].cost_center,
        "Original cost center mismatch."
    )

    for row in [expense[0], inventory[0]]:

        account = frappe.get_doc("Account", row.account)

        require(
            account.company == invoice.company
            and not cint(account.disabled)
            and not cint(account.is_group),
            "Original account is no longer valid."
        )

    center = frappe.get_doc(
        "Cost Center", expense[0].cost_center
    )

    require(
        center.company == invoice.company
        and not cint(center.disabled)
        and not cint(center.is_group),
        "Original cost center is no longer valid."
    )

    return {
        "expense_account": expense[0].account,
        "inventory_account": inventory[0].account,
        "cost_center": expense[0].cost_center,
        "historical_value": cost,
        "original_gl_entries": [
            expense[0].name,
            inventory[0].name
        ]
    }


def prepare_restoration(request_name):

    # Internal service only.
    # No saving, submission or database commit.

    request = frappe.get_doc(api.DOCTYPE, request_name)

    request.check_permission("read")
    request.check_permission("write")

    submission.require_store_company(request.company)

    require(
        api.DRAFT_FLOW_READY
        and api.feature_enabled(request.company),
        "Replacement processing is disabled."
    )

    require(
        request.docstatus == 0
        and request.replacement_status == "Pending Stores",
        "Replacement must be pending Stores."
    )

    require(
        cint(request.customer_confirmed)
        and request.confirmation_reference
        and request.confirmed_by,
        "Customer confirmation evidence required."
    )

    require(
        request.confirmed_by != frappe.session.user,
        "Customer Care and Stores must be independent."
    )

    require(
        cint(request.physical_verification_complete)
        and request.physically_verified_by == frappe.session.user
        and request.physically_verified_on,
        "Stores physical verification required."
    )

    require(
        not request.original_stock_restoration,
        "Original stock has an existing restoration reference."
    )

    require(
        not frappe.db.exists(
            "Stock Entry",
            {security.RESTORATION_LINK: request.name}
        ),
        "An existing restoration Stock Entry was found."
    )

    require(
        not frappe.db.exists(
            "Stock Entry",
            {
                "sales_invoice_no": request.sales_invoice,
                "docstatus": ["!=", 2]
            }
        ),
        "Existing stock transactions require review."
    )

    invoice = frappe.get_doc(
        "Sales Invoice", request.sales_invoice
    )

    invoice.check_permission("read")

    require(
        invoice.company == request.company
        and invoice.customer == request.customer,
        "Original invoice identity mismatch."
    )

    require(
        invoice.docstatus == 1
        and not cint(invoice.is_return)
        and not cint(invoice.is_pos)
        and cint(invoice.update_stock),
        "Invoice is not eligible for stock restoration."
    )

    require(
        not invoice.get("loyalty_program")
        and not invoice.get("custom_smart_invoice_no"),
        "Invoice requires separate exception review."
    )

    require(
        len(request.items) == 1
        and len(invoice.items) == 1,
        "Only single-item full replacements are supported."
    )

    row = request.items[0]
    original = invoice.items[0]

    require(
        row.original_invoice_item == original.name
        and row.original_item == original.item_code
        and row.original_warehouse == original.warehouse
        and row.original_uom == original.uom
        and flt(row.original_qty) == flt(original.qty)
        and flt(row.qty_to_replace) == flt(original.qty),
        "Original invoice item details have changed."
    )

    require(
        row.dispatch_state == "NOT_DISPATCHED"
        and row.original_physical_stock_state == "PRESENT"
        and row.physical_verification_evidence,
        "Original physical stock must be confirmed present."
    )

    require(
        flt(row.verified_qty) > 0
        and flt(row.verified_qty) == flt(row.replacement_qty),
        "Replacement quantity must be fully verified."
    )

    plan = stock_correction.inspect_plan(
        invoice.name,
        original.name,
        row.dispatch_state,
        row.original_physical_stock_state,
        row.qty_to_replace
    )

    require(
        plan["route"]
        == "RESTORE_ORIGINAL_AND_ISSUE_REPLACEMENT",
        "Stock restoration is not eligible: " + plan["route"]
    )

    item = frappe.get_doc("Item", original.item_code)

    require(
        cint(item.is_stock_item)
        and not cint(item.disabled)
        and not cint(item.has_batch_no)
        and not cint(item.has_serial_no)
        and item.stock_uom == plan["stock_uom"],
        "Original item requires special stock review."
    )

    stores.validate_warehouse(
        plan["warehouse"], request.company
    )

    accounting = original_accounting(invoice, plan)

    require(
        frappe.db.get_value(
            "Stock Entry Type",
            "Material Receipt",
            "purpose"
        ) == "Material Receipt",
        "Material Receipt type is unavailable."
    )

    receipt = frappe.new_doc("Stock Entry")

    receipt.update({
        "company": request.company,
        "stock_entry_type": "Material Receipt",
        "purpose": "Material Receipt",
        "posting_date": today(),
        "sales_invoice_no": invoice.name,
        security.RESTORATION_LINK: request.name,
        "remarks": (
            f"Original stock restoration for {request.name}; "
            f"Sales Invoice {invoice.name}. "
            "Original physical stock verified by Stores."
        )
    })

    receipt.append("items", {
        "item_code": original.item_code,
        "qty": plan["restore_qty"],
        "uom": plan["stock_uom"],
        "stock_uom": plan["stock_uom"],
        "conversion_factor": 1,
        "transfer_qty": plan["restore_qty"],
        "t_warehouse": plan["warehouse"],
        "expense_account": accounting["expense_account"],
        "cost_center": accounting["cost_center"],
        "basic_rate": plan["historical_unit_cost"],
        "set_basic_rate_manually": 1
    })

    return receipt, plan, accounting
