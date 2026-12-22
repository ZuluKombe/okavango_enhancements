import json

import frappe
from .admission import loyalty_clear

from frappe.utils import cint, flt, get_datetime

from . import (
    api, planner, stock_correction,
    submission, completion, combined_posting,
    atomic_stock, automatic_draft
)

require = submission.require

STORES_ACTION_READY = True


def ready(company=None):

    enabled = (
        STORES_ACTION_READY
        and api.DRAFT_FLOW_READY
        and planner.POSTING_READY
        and stock_correction.CORRECTION_READY
    )

    if company:

        return enabled and api.feature_enabled(company)

    return enabled


def flexible_request(request, invoice):
    return (len(request.items) > 1 or (not cint(invoice.update_stock) and not request.stock_entry)
            or (request.confirmation_reference or "").startswith("Customer accepted unchanged invoice total. "))


def select_route(request, invoice):

    require(
        request.docstatus == 0
        and request.replacement_status == "Pending Stores",
        "Replacement must be pending Stores."
    )

    require(
        invoice.docstatus == 1
        and not cint(invoice.is_return)
        and not cint(invoice.is_pos),
        "Submitted original invoice required."
    )

    require(
        request.company == invoice.company
        and request.customer == invoice.customer,
        "Original invoice identity mismatch."
    )

    require(
        cint(request.customer_confirmed)
        and request.confirmation_reference
        and request.confirmed_by
        and request.confirmed_by != frappe.session.user,
        "Independent customer confirmation required."
    )

    require(
        cint(request.physical_verification_complete)
        and request.physically_verified_by == frappe.session.user
        and request.physically_verified_on,
        "Complete and save Stores verification first."
    )

    require(
        request.financial_status == "Not Assessed",
        "Existing financial assessment requires review."
    )

    from .selection import allocations
    allocations(request, invoice)

    require(
        not request.original_stock_restoration
        and not request.credit_note
        and not request.replacement_invoice
        and not request.reconciliation_journal,
        "Existing correction references require review."
    )

    require(
        loyalty_clear(invoice)
        and not invoice.get("custom_smart_invoice_no"),
        "Fiscal or loyalty transaction requires review."
    )

    if flexible_request(request, invoice):
        from .flexible import plans
        return plans(request, invoice)[0]

    row = request.items[0]

    require(
        row.physical_verification_evidence
        and flt(row.verified_qty) > 0
        and flt(row.verified_qty) == flt(row.replacement_qty),
        "Full physical verification required."
    )

    plan = stock_correction.inspect_plan(
        invoice.name,
        row.original_invoice_item,
        row.dispatch_state,
        row.original_physical_stock_state,
        row.qty_to_replace
    )

    route = plan["route"]

    require(
        route in (
            "REPLACEMENT_ISSUE_ONLY",
            "RESTORE_ORIGINAL_AND_ISSUE_REPLACEMENT"
        ),
        "Manual stock review required: " + route
    )

    if route == "REPLACEMENT_ISSUE_ONLY":

        require(
            bool(request.stock_entry),
            "Linked Replacements draft is missing."
        )

    else:

        require(
            not request.stock_entry,
            "Existing stock documents require review."
        )

    return route


@frappe.whitelist(methods=["GET"])
def can_complete(request_name):

    if not ready():

        return {"allowed": False}

    try:

        request = frappe.get_doc(
            api.DOCTYPE, request_name
        )

        request.check_permission("read")
        request.check_permission("write")

        submission.require_store_company(request.company)

        if not ready(request.company):

            return {"allowed": False}

        invoice = frappe.get_doc(
            "Sales Invoice", request.sales_invoice
        )

        invoice.check_permission("read")

        route = select_route(request, invoice)

        return {
            "allowed": True,
            "route": route
        }

    except (
        frappe.PermissionError,
        frappe.ValidationError,
        frappe.DoesNotExistError
    ):

        frappe.clear_messages()

        return {"allowed": False}


def complete_issue_only(request, invoice):

    # Retain the existing, tested issue-only service.
    # Add stock accountability evidence consistently
    # with the combined restoration route.

    require(
        not cint(invoice.update_stock),
        "Original stock deduction requires restoration."
    )

    company = frappe.get_doc(
        "Company", request.company
    )

    require(
        cint(company.enable_perpetual_inventory)
        and company.default_currency == "ZMW"
        and invoice.currency == "ZMW",
        "Inventory accounting requires review."
    )

    row = request.items[0]

    warehouse = frappe.get_doc(
        "Warehouse", row.replacement_warehouse
    )

    require(
        warehouse.company == request.company
        and not cint(warehouse.disabled)
        and not cint(warehouse.is_group),
        "Invalid replacement warehouse."
    )

    inventory = (
        warehouse.get("account")
        or company.default_inventory_account
    )

    require(
        bool(inventory),
        "Inventory account is not configured."
    )

    settings = frappe.get_cached_doc(api.SETTINGS)

    fields = automatic_draft.ACCOUNTING_FIELDS[
        request.company
    ]

    expense = settings.get(fields[0])
    center = settings.get(fields[1])

    require(
        expense and center,
        "Replacement accounting settings incomplete."
    )

    from .order_delivery import prepare_draft
    result = completion.complete_replacement(
        request.name
    )

    entry = frappe.get_doc(
        "Stock Entry", result["stock_entry"]
    )

    evidence = combined_posting.verify_posting(
        entry,
        row.replacement_item,
        row.replacement_warehouse,
        -flt(row.replacement_qty),
        expense,
        inventory,
        center
    )

    delivery_note = prepare_draft(invoice, request)
    frappe.db.set_value(
        api.DOCTYPE,
        request.name,
        {
            "stock_correction_route":
                "Replacement Issue Only",
            "original_stock_restored_qty": 0,
            "original_stock_restored_value": 0,
            "stock_accounting_currency": "ZMW",
            "replacement_stock_issued_value":
                evidence["value"],
            "net_stock_expense_change":
                evidence["value"],
            "stock_posting_evidence": json.dumps({
                "remaining_delivery_note": delivery_note,
                "restoration": None,
                "replacement": evidence,
                "completed_by": frappe.session.user
            }, default=str),
            "financial_status": "Not Assessed"
        }
    )

    return {
        "request": request.name,
        "stock_entry": entry.name,
        "remaining_delivery_note": delivery_note,
        "original_stock_restoration": None,
        "replacement_status": "Completed",
        "net_stock_expense_change": evidence["value"]
    }


@frappe.whitelist(methods=["POST"])
def complete_stock_replacement(
    request_name, expected_modified
):

    require(
        ready(),
        "Unified Stores processing is disabled."
    )

    with atomic_stock.posting_transaction():

        initial = frappe.get_doc(
            api.DOCTYPE, request_name
        )

        initial.check_permission("read")
        initial.check_permission("write")

        submission.require_store_company(initial.company)

        require(
            ready(initial.company),
            "Replacement is disabled for this company."
        )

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

        request.check_permission("read")
        request.check_permission("write")
        invoice.check_permission("read")

        require(
            request.sales_invoice == invoice.name
            and request.company == initial.company,
            "Replacement identity has changed."
        )

        require(
            expected_modified
            and get_datetime(expected_modified)
                == get_datetime(request.modified),
            "Replacement changed. Reload the form and try again."
        )

        submission.require_store_company(request.company)

        require(
            ready(request.company),
            "Company replacement processing is disabled."
        )

        require(
            not frappe.db.count("Accounting Dimension")
            and not invoice.get("project")
            and not any(
                row.get("project")
                for row in invoice.items
            ),
            "Special accounting dimensions require review."
        )

        from .order_delivery import check_open
        check_open(invoice, lock=True)
        route = select_route(request, invoice)
        if flexible_request(request, invoice):
            from .flexible import complete
            return complete(request, invoice, route)
        from .warehouse_choice import check_choice
        check_choice(request, request.items[0], lock=True)

        from . import posting_integrity

        stock_before = posting_integrity.capture_bins(
            request, route
        )

        original = combined_posting.invoice_snapshot(
            invoice.name
        )

        if route == "REPLACEMENT_ISSUE_ONLY":

            result = complete_issue_only(
                request, invoice
            )

        else:

            result = (
                combined_posting.complete_stock_correction(
                    request.name
                )
            )

        require(
            combined_posting.invoice_snapshot(invoice.name)
                == original,
            "Original invoice or ledger changed."
        )

        updated = frappe.get_doc(
            api.DOCTYPE, request.name
        )

        posting_integrity.verify_bins(
            stock_before, updated, route
        )

        require(
            updated.replacement_status == "Completed"
            and updated.completed_by == frappe.session.user,
            "Stores completion could not be verified."
        )

        result.update({
            "route": route,
            "financial_status": updated.financial_status,
            "invoice_modified": False,
            "customer_receipt_modified": False,
            "fulfilment_hold_released": False
        })

        return result
