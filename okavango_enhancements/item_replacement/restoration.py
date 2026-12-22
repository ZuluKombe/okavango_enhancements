import frappe
from .admission import loyalty_clear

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

    from .selection import find_line
    original = find_line(invoice, plan["original_invoice_item"])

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

    # GL can be consolidated. Reconcile the complete original voucher by
    # account and cost centre before attributing any cost to the selection.
    from collections import defaultdict
    from . import movement
    evidence = movement.inspect_invoice(invoice.name)
    lines = {r.name: r for r in invoice.items}
    expected_expense = defaultdict(float)
    expected_stock = defaultdict(float)
    from .selection import service_ids
    charges = service_ids(invoice)
    seen = set()
    for entry in evidence["items"]:
        key = entry["invoice_item_row"]
        require(key in lines and key not in seen, "Ambiguous invoice line.")
        seen.add(key)
        if key in charges:
            require(entry["review_flags"] == ["NON_STOCK_ITEM"] and not entry["invoice_ledger_entries"]
                    and not entry["delivery_ledger_entries"], "Verify service charge evidence.")
            continue
        line = lines[key]
        full = stock_correction.plan_row(
            evidence, entry, "NOT_DISPATCHED", "PRESENT", line.qty
        )
        require(full["route"] == "RESTORE_ORIGINAL_AND_ISSUE_REPLACEMENT",
                "Original stock ledger requires review.")
        warehouse = frappe.get_cached_doc("Warehouse", line.warehouse)
        account = warehouse.get("account") or company.default_inventory_account
        require(account and line.cost_center and line.expense_account,
                "Missing accounting allocation.")
        amount = full["historical_stock_value"]
        expected_expense[line.expense_account, line.cost_center] += amount
        expected_stock[account] += amount
        if key == original.name:
            selected_account = account
            require(0 < plan["historical_stock_value"] <= amount + 0.000001
                    and abs(plan["historical_unit_cost"] - full["historical_unit_cost"]) < 0.000001
                    and abs(plan["historical_unit_cost"] * plan["restore_qty"]
                            - plan["historical_stock_value"]) < 0.000001,
                    "Selected valuation differs from the original ledger.")
    require(seen == set(lines), "Incomplete original ledger.")

    def reconcile(rows, expected, key, field):
        observed = defaultdict(float)
        for row in rows:
            observed[key(row)] += flt(row.get(field))
        require(observed.keys() == expected.keys() and all(
            abs(observed[k] - expected[k]) < 0.005 for k in expected
        ), "Original GL and Stock Ledger values differ.")

    reconcile(expense, expected_expense, lambda e: (e.account, e.cost_center), "debit")
    reconcile(inventory, expected_stock, lambda e: e.account, "credit")
    expense = [e for e in expense if e.account == original.expense_account
               and e.cost_center == original.cost_center]
    inventory = [e for e in inventory if e.account == selected_account]
    cost = flt(plan["historical_stock_value"])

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
            entry.name for entry in expense + inventory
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
        loyalty_clear(invoice)
        and not invoice.get("custom_smart_invoice_no"),
        "Invoice requires separate exception review."
    )

    from .selection import selected
    original = selected(request, invoice)
    row = request.items[0]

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
