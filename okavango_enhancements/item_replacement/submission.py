import math
from collections import Counter, defaultdict

import frappe
from frappe import _
from frappe.utils import cint, flt

from . import api, stores, automatic_draft, movement


def require(condition, message):
    if not condition:
        frappe.throw(_(message))


def require_store_company(company):

    stores.require_stores_role()

    user = frappe.session.user

    if user == "Administrator":

        from .permissions import allowed_companies

        require(
            company in allowed_companies(user),
            "Unsupported replacement company."
        )

        return

    require(
        user not in ("Guest", None),
        "An authorised Stores employee is required."
    )

    require(
        frappe.db.get_value("User", user, "enabled"),
        "Stores user is disabled."
    )

    require(
        frappe.db.exists("Employee", {
            "user_id": user,
            "company": company,
            "status": "Active"
        }),
        "Stores employee is not authorised for this company."
    )


def stock_position(actual, reserved, required):

    actual = flt(actual)
    reserved = flt(reserved)
    require(
        math.isfinite(actual) and math.isfinite(reserved),
        "Invalid warehouse stock balance."
    )
    reserved = max(0, reserved)
    required = flt(required)

    require(
        math.isfinite(required) and required > 0,
        "Invalid required stock quantity."
    )

    return {
        "actual_qty": actual,
        "reserved_qty": reserved,
        "required_qty": required,
        "actual_stock_sufficient": actual >= required,
        "allocation_review_required": (
            actual - reserved < required
        )
    }


def verify_entry_items(request, entry, account, center):

    expected = Counter()
    actual = Counter()

    require(bool(request.get("items")), "No replacement items.")

    for row in (request.get("items") or []):

        qty = flt(row.replacement_qty)

        require(
            math.isfinite(qty) and qty > 0,
            "Invalid agreed replacement quantity."
        )

        require(
            flt(row.verified_qty) == qty,
            "The full replacement quantity must be verified."
        )

        require(
            bool(row.replacement_warehouse),
            "Stores must select a source warehouse."
        )

        expected[(
            row.replacement_item,
            row.replacement_warehouse,
            row.replacement_uom,
            qty
        )] += 1

    for row in (entry.get("items") or []):

        require(
            not row.t_warehouse,
            "A replacement issue cannot have a target warehouse."
        )

        require(
            row.expense_account == account,
            "Replacement expense account has changed."
        )

        require(
            row.cost_center == center,
            "Replacement cost centre has changed."
        )

        require(
            flt(row.conversion_factor) == 1
            and row.uom == row.stock_uom
            and flt(row.transfer_qty) == flt(row.qty),
            "Replacement Stock Entry UOM mismatch."
        )

        require(
            not cint(row.get("set_basic_rate_manually")),
            "Manual replacement valuation is not permitted."
        )

        actual[(
            row.item_code,
            row.s_warehouse,
            row.stock_uom,
            flt(row.qty)
        )] += 1

    require(
        expected == actual,
        "Stock Entry differs from the verified replacement."
    )


def preflight(request_name):

    # Internal validation only.
    # Does not insert, submit, save or commit.

    request = frappe.get_doc(
        api.DOCTYPE, request_name
    )

    request.check_permission("write")

    require_store_company(request.company)

    require(
        api.DRAFT_FLOW_READY
        and api.feature_enabled(request.company),
        "Replacement processing is disabled."
    )

    invoice = frappe.get_doc(
        "Sales Invoice",
        request.sales_invoice,
        for_update=True
    )

    request = frappe.get_doc(
        api.DOCTYPE,
        request_name,
        for_update=True
    )

    request.check_permission("write")

    require_store_company(request.company)

    require(
        request.sales_invoice == invoice.name
        and request.company == invoice.company
        and request.customer == invoice.customer,
        "Original invoice details have changed."
    )

    require(
        request.docstatus == 0
        and request.replacement_status == "Pending Stores",
        "Replacement is not pending Stores."
    )

    require(
        cint(request.customer_confirmed)
        and request.confirmed_by
        and request.confirmation_reference,
        "Valid customer consent is required."
    )

    require(
        request.confirmed_by != frappe.session.user,
        "Customer Care and Stores must be independent."
    )

    require(
        cint(request.physical_verification_complete)
        and request.physically_verified_by
        and request.physically_verified_on,
        "Complete Stores physical verification first."
    )

    require(
        bool(request.stock_entry),
        "No linked replacement Stock Entry."
    )

    entry = frappe.get_doc(
        "Stock Entry",
        request.stock_entry,
        for_update=True
    )

    for permission in ("read", "write", "submit"):
        entry.check_permission(permission)

    require(
        entry.docstatus == 0
        and entry.stock_entry_type == "Replacements"
        and entry.purpose == "Material Issue"
        and entry.company == request.company
        and entry.sales_invoice_no == invoice.name
        and entry.custom_okavango_replacement_request
            == request.name,
        "Invalid linked replacement Stock Entry."
    )

    require(
        not cint(invoice.is_return)
        and not cint(invoice.is_pos),
        "This invoice requires a separate correction route."
    )

    original_rows = {
        row.name: row for row in invoice.items
    }

    from .selection import allocations
    allocations(request, invoice)
    selected = set()

    for row in (request.get("items") or []):

        original = original_rows.get(
            row.original_invoice_item
        )

        require(
            original is not None,
            "Original invoice row is invalid."
        )

        selected.add(row.original_invoice_item)

        require(
            original.item_code == row.original_item
            and original.uom == row.original_uom
            and original.warehouse == row.original_warehouse
            and flt(original.qty) == flt(row.original_qty)
            and 0 < flt(row.qty_to_replace) <= flt(original.qty),
            "Original invoice item has changed."
        )

        require(
            row.dispatch_state == "NOT_DISPATCHED"
            and row.original_physical_stock_state
                in ("PRESENT", "UNAVAILABLE")
            and row.physical_verification_evidence,
            "Physical verification requires further review."
        )

    evidence = movement.inspect_invoice(
        invoice.name,
        list(selected)
    )

    require(
        automatic_draft.eligible_movement(evidence),
        "Original stock or fulfilment status has changed."
    )

    require(
        not frappe.db.exists("Stock Entry", {
            "sales_invoice_no": invoice.name,
            "name": ["!=", entry.name],
            "docstatus": ["!=", 2]
        }),
        "Another linked Stock Entry requires investigation."
    )

    settings = frappe.get_cached_doc(api.SETTINGS)

    fields = automatic_draft.ACCOUNTING_FIELDS[
        request.company
    ]

    account = settings.get(fields[0])
    center = settings.get(fields[1])

    require(
        account and center,
        "Replacement accounting configuration is missing."
    )

    account_doc = frappe.get_doc("Account", account)
    center_doc = frappe.get_doc("Cost Center", center)

    require(
        account_doc.company == request.company
        and account_doc.root_type == "Expense"
        and not cint(account_doc.is_group)
        and not cint(account_doc.disabled),
        "Invalid replacement expense account."
    )

    require(
        center_doc.company == request.company
        and not cint(center_doc.is_group)
        and not cint(center_doc.get("disabled")),
        "Invalid replacement cost centre."
    )

    verify_entry_items(
        request, entry, account, center
    )

    totals = defaultdict(float)

    for row in (request.get("items") or []):

        stores.validate_warehouse(
            row.replacement_warehouse,
            request.company
        )

        item = frappe.get_doc(
            "Item", row.replacement_item
        )

        require(
            not cint(item.disabled)
            and cint(item.is_stock_item)
            and cint(item.is_sales_item)
            and not cint(item.has_batch_no)
            and not cint(item.has_serial_no)
            and item.stock_uom == row.replacement_uom,
            "Replacement item requires further review."
        )

        totals[(
            item.name,
            row.replacement_warehouse
        )] += flt(row.replacement_qty)

    positions = []

    for (code, warehouse), qty in sorted(totals.items()):

        balances = frappe.db.sql(
            """
            SELECT actual_qty, reserved_qty
            FROM `tabBin`
            WHERE item_code = %s
              AND warehouse = %s
            FOR UPDATE
            """,
            (code, warehouse),
            as_dict=True
        )

        balance = balances[0] if balances else {}

        position = stock_position(
            balance.get("actual_qty"),
            balance.get("reserved_qty"),
            qty
        )

        position.update({
            "item_code": code,
            "warehouse": warehouse
        })

        positions.append(position)

    return {
        "request": request.name,
        "stock_entry": entry.name,
        "company": request.company,
        "stock_positions": positions,
        "actual_stock_sufficient": all(
            p["actual_stock_sufficient"]
            for p in positions
        ),
        "allocation_review_required": any(
            p["allocation_review_required"]
            for p in positions
        ),
        "posting_authorised": False
    }


def require_stock_clear(result):

    require(
        result.get("stock_positions"),
        "No replacement stock positions verified."
    )

    require(
        result.get("actual_stock_sufficient"),
        "Insufficient actual replacement stock."
    )

    # V4.3: ordinary sales reservations remain visible
    # for allocation review but do not prevent posting.
    # Actual stock sufficiency remains mandatory.
    # Explicit stock commitments are checked separately.
