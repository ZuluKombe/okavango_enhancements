import json

import frappe
from .delivery_time import time_requires_review
from .admission import loyalty_clear

from frappe.utils import cint, flt, now_datetime, get_datetime

from . import (
    api, stores_action, submission,
    combined_posting, atomic_stock,
    stock_correction, restoration,
    automatic_draft,
    permissions as security
)

require = submission.require

FULFILMENT_READY = True

DISPATCH_ROLE = "Okavango Replacement Dispatch"


def ready(company=None):

    return (
        FULFILMENT_READY
        and stores_action.ready(company)
    )


def require_dispatch_actor(company):

    user = frappe.session.user

    if (
        user in ("Guest", None)
        or (
            user != "Administrator"
            and DISPATCH_ROLE not in frappe.get_roles(user)
        )
        or company not in security.allowed_companies(user)
    ):

        frappe.throw(
            "Authorised company Dispatch employee required.",
            frappe.PermissionError
        )



# OKAVANGO_REQUESTER_HANDOVER_V1

def handover_access(user=None):

    user = user or frappe.session.user

    if user == "Administrator":
        return security.allowed_companies(user), True, True

    if user in ("Guest", None):
        return set(), False, False

    companies = security.allowed_companies(user)

    if not companies:
        return set(), False, False

    roles = set(frappe.get_roles(user))

    return (
        companies,
        security.has_replacement_customer_care(user),
        DISPATCH_ROLE in roles
    )


def can_confirm_handover(request, user=None):

    user = user or frappe.session.user

    companies, customer_care, dispatch = handover_access(user)

    if request.company not in companies:
        return False

    if (
        not cint(request.customer_confirmed)
        or not str(request.confirmation_reference or "").strip()
        or not request.requested_by
        or not request.confirmed_by
    ):
        return False

    stores_actors = (
        request.physically_verified_by,
        request.completed_by,
        request.fulfilment_released_by
    )

    if not all(stores_actors) or user in stores_actors:
        return False

    if (
        customer_care
        and request.requested_by == user
        and request.confirmed_by == user
    ):
        return True

    return bool(
        dispatch
        and user != request.requested_by
        and user != request.confirmed_by
    )


def require_handover_actor(request):

    if not can_confirm_handover(request):

        frappe.throw(
            "Handover requires the authorised customer-confirmed "
            "requester or an independent Dispatch employee.",
            frappe.PermissionError
        )


def validate_evidence(value):

    evidence = str(value or "").strip()

    require(
        8 <= len(evidence) <= 1000,
        "Provide a clear supporting reference "
        "between 8 and 1000 characters."
    )

    return evidence


def verify_recorded_posting(actual, recorded):

    require(
        isinstance(recorded, dict),
        "Recorded posting evidence missing."
    )

    require(
        abs(
            flt(actual["value"])
            - flt(recorded.get("value"))
        ) < 0.005,
        "Recorded stock valuation has changed."
    )

    for field in [
        "stock_ledger_entries",
        "gl_entries"
    ]:

        require(
            bool(recorded.get(field))
            and set(actual[field])
                == set(recorded[field]),
            "Recorded ledger references have changed."
        )


def validate_stock_entry(
    name, request, link, entry_type, purpose,
    check_read=True, expected_lines=1
):

    require(
        bool(name),
        "Required Stock Entry missing."
    )

    entry = frappe.get_doc(
        "Stock Entry",
        name,
        for_update=True
    )

    if check_read:
        entry.check_permission("read")

    require(
        entry.docstatus == 1
        and entry.company == request.company
        and entry.sales_invoice_no == request.sales_invoice
        and entry.get(link) == request.name
        and entry.stock_entry_type == entry_type
        and entry.purpose == purpose
        and len(entry.items) == expected_lines,
        "Stock Entry identity or status mismatch."
    )

    return entry


def build_manifest(request, invoice, *, dispatch_verification=False):

    if dispatch_verification:
        require_handover_actor(request)
        require(
            request.fulfilment_status == "Ready for Dispatch",
            "Replacement is not ready for Dispatch."
        )

    require(
        request.docstatus == 0
        and request.replacement_status == "Completed"
        and cint(request.physical_verification_complete)
        and request.completed_by
        and request.completed_on,
        "Stores must complete stock processing first."
    )

    require(
        request.company == invoice.company
        and request.sales_invoice == invoice.name
        and request.customer == invoice.customer
        and invoice.docstatus == 1,
        "Original invoice identity mismatch."
    )

    require(
        invoice.custom_order_status in (
            "Ordered", "Delayed", "Ready"
        )
        and not time_requires_review(invoice.company, invoice.custom_actual_delivery_time),
        "Existing dispatch activity requires review."
    )

    require(
        not invoice.get("custom_smart_invoice_no")
        and loyalty_clear(invoice)
        and not cint(invoice.is_return)
        and not cint(invoice.is_pos),
        "Fiscal or special transaction requires review."
    )

    require(
        request.financial_status == "Not Assessed"
        and not request.credit_note
        and not request.replacement_invoice
        and not request.reconciliation_journal,
        "Existing financial correction requires review."
    )

    require(
        cint(request.customer_confirmed)
        and request.confirmation_reference
        and request.confirmed_by
        and request.confirmed_by != request.completed_by
        and request.physically_verified_by
            == request.completed_by,
        "Independent verification evidence missing."
    )

    from .selection import allocations
    allocations(request, invoice)

    require(
        request.stock_accounting_currency == "ZMW"
        and request.stock_posting_evidence,
        "Stock accounting evidence missing."
    )

    try:

        recorded = json.loads(
            request.stock_posting_evidence
        )

    except (ValueError, TypeError):

        frappe.throw(
            "Invalid stock posting evidence."
        )

    require(
        isinstance(recorded, dict),
        "Invalid stock posting evidence."
    )

    if len(request.items) > 1 or recorded.get("version") == 4:
        from .flexible import manifest
        return manifest(request, invoice, recorded, dispatch_verification)

    row = request.items[0]

    require(
        flt(row.verified_qty) > 0
        and flt(row.verified_qty)
            == flt(row.replacement_qty)
        and row.dispatch_state == "NOT_DISPATCHED"
        and row.physical_verification_evidence,
        "Physical replacement evidence incomplete."
    )

    if not cint(invoice.update_stock):
        from . import movement
        evidence = movement.inspect_invoice(invoice.name, residual_request=request)
        plans = {
            line["invoice_item_row"]: stock_correction.plan_row(
                evidence, line, row.dispatch_state, row.original_physical_stock_state,
                row.qty_to_replace if line["invoice_item_row"] == row.original_invoice_item
                else line["invoice_qty"]
            ) for line in evidence["items"]
        }
        require(set(plans) == {r.name for r in invoice.items} and
                all(p["route"] == "REPLACEMENT_ISSUE_ONLY" for p in plans.values()),
                "Original stock evidence changed. Refer to Stores.")
        plan = plans[row.original_invoice_item]
    else:
        plan = stock_correction.inspect_plan(
            invoice.name, row.original_invoice_item, row.dispatch_state,
            row.original_physical_stock_state, row.qty_to_replace
        )

    route = request.stock_correction_route

    supported = {
        "Replacement Issue Only":
            "REPLACEMENT_ISSUE_ONLY",
        "Restore Original and Issue Replacement":
            "RESTORE_ORIGINAL_AND_ISSUE_REPLACEMENT"
    }

    require(
        route in supported
        and plan["route"] == supported[route],
        "Stock correction route requires review."
    )

    issue = validate_stock_entry(
        request.stock_entry,
        request,
        security.STOCK_LINK,
        "Replacements",
        "Material Issue",
        check_read=not dispatch_verification
    )

    require(
        not issue.get(security.RESTORATION_LINK),
        "Conflicting replacement reference."
    )

    issued_row = issue.items[0]

    require(
        issued_row.item_code == row.replacement_item
        and issued_row.s_warehouse
            == row.replacement_warehouse
        and not issued_row.t_warehouse
        and issued_row.stock_uom == row.replacement_uom
        and flt(issued_row.transfer_qty)
            == flt(row.verified_qty),
        "Posted replacement does not match "
        "the verified physical stock."
    )

    company = frappe.get_doc(
        "Company", request.company
    )

    warehouse = frappe.get_doc(
        "Warehouse", issued_row.s_warehouse
    )

    require(
        warehouse.company == request.company
        and cint(company.enable_perpetual_inventory)
        and company.default_currency == "ZMW",
        "Inventory company configuration mismatch."
    )

    inventory = (
        warehouse.get("account")
        or company.default_inventory_account
    )

    require(
        bool(inventory),
        "Inventory account requires review."
    )

    settings = frappe.get_cached_doc(api.SETTINGS)

    account_fields = (
        automatic_draft.ACCOUNTING_FIELDS[
            request.company
        ]
    )

    expense = settings.get(account_fields[0])
    center = settings.get(account_fields[1])

    require(
        expense and center,
        "Replacement accounting settings missing."
    )

    issued = combined_posting.verify_posting(
        issue,
        row.replacement_item,
        row.replacement_warehouse,
        -flt(row.verified_qty),
        expense,
        inventory,
        center
    )

    verify_recorded_posting(
        issued,
        recorded.get("replacement")
    )

    restored_value = 0
    expected_entries = {issue.name}

    if route == "Restore Original and Issue Replacement":

        receipt = validate_stock_entry(
            request.original_stock_restoration,
            request,
            security.RESTORATION_LINK,
            "Material Receipt",
            "Material Receipt",
            check_read=not dispatch_verification
        )

        require(
            not receipt.get(security.STOCK_LINK),
            "Conflicting restoration reference."
        )

        accounting = restoration.original_accounting(
            invoice, plan
        )

        receipt_row = receipt.items[0]

        require(
            receipt_row.item_code == row.original_item
            and receipt_row.t_warehouse == plan["warehouse"]
            and not receipt_row.s_warehouse
            and flt(receipt_row.transfer_qty)
                == flt(plan["restore_qty"]),
            "Restored stock does not match "
            "the original invoice deduction."
        )

        restored = combined_posting.verify_posting(
            receipt,
            row.original_item,
            plan["warehouse"],
            flt(plan["restore_qty"]),
            accounting["inventory_account"],
            accounting["expense_account"],
            accounting["cost_center"]
        )

        verify_recorded_posting(
            restored,
            recorded.get("restoration")
        )

        restored_value = restored["value"]

        require(
            abs(
                restored_value
                - flt(plan["historical_stock_value"])
            ) < 0.005,
            "Original stock valuation requires review."
        )

        expected_entries.add(receipt.name)

    else:

        require(
            not request.original_stock_restoration
            and not recorded.get("restoration")
            and not flt(request.original_stock_restored_qty),
            "Unexpected restoration transaction."
        )

    actual_entries = set(
        frappe.get_all(
            "Stock Entry",
            filters={
                "sales_invoice_no": invoice.name,
                "docstatus": ["!=", 2]
            },
            pluck="name",
            limit_page_length=0
        )
    )

    require(
        actual_entries == expected_entries,
        "Unexpected linked stock transactions."
    )

    require(
        abs(
            restored_value
            - flt(request.original_stock_restored_value)
        ) < 0.005
        and abs(
            issued["value"]
            - flt(request.replacement_stock_issued_value)
        ) < 0.005
        and abs(
            issued["value"]
            - restored_value
            - flt(request.net_stock_expense_change)
        ) < 0.005,
        "Recorded stock accounting totals do not match."
    )

    from .selection import remaining_items
    remaining = remaining_items(request, invoice)

    return {
        **({"remaining_delivery_note": recorded["remaining_delivery_note"]}
           if recorded.get("remaining_delivery_note") else {}),
        "manifest_version": 2 if remaining else 1,
        "replacement_request": request.name,
        "sales_invoice": invoice.name,
        "company": request.company,
        "customer": request.customer,
        "items": remaining + [{
            "item_code": row.replacement_item,
            "qty": flt(row.verified_qty),
            "uom": row.replacement_uom,
            "warehouse": row.replacement_warehouse
        }],
        "stock_entry": issue.name,
        "original_stock_restoration":
            request.original_stock_restoration or None,
        "stock_completed_by": request.completed_by,
        "stock_completed_on": str(request.completed_on),
        "stock_posting_completed": True,
        "additional_stock_posting_required": False
    }


def release_for_dispatch(
    request_name,
    expected_modified,
    release_evidence
):

    # Internal service only.
    # No independent commit, no invoice modification,
    # and no additional stock posting.

    require(
        ready(),
        "Fulfilment release is disabled."
    )

    evidence = validate_evidence(
        release_evidence
    )

    with atomic_stock.posting_transaction():

        initial = frappe.get_doc(
            api.DOCTYPE, request_name
        )

        initial.check_permission("read")
        initial.check_permission("write")

        submission.require_store_company(
            initial.company
        )

        require(
            ready(initial.company),
            "Company fulfilment release is disabled."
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
            request.company == initial.company
            and request.sales_invoice == invoice.name,
            "Replacement identity has changed."
        )

        submission.require_store_company(
            request.company
        )

        require(
            ready(request.company),
            "Company fulfilment release is disabled."
        )

        require(
            expected_modified
            and get_datetime(expected_modified)
                == get_datetime(request.modified),
            "Replacement changed. Reload the form."
        )

        require(
            request.completed_by == frappe.session.user,
            "The responsible Stores employee "
            "must release the replacement."
        )

        require(
            request.fulfilment_status == "Not Released"
            and not request.fulfilment_manifest
            and not request.fulfilment_released_by
            and not request.fulfilment_handover_by,
            "Replacement has already been released "
            "or requires review."
        )

        original = combined_posting.invoice_snapshot(
            invoice.name
        )

        manifest = build_manifest(
            request, invoice
        )

        released_on = now_datetime()

        manifest.update({
            "released_by": frappe.session.user,
            "released_on": str(released_on)
        })

        frappe.db.set_value(
            api.DOCTYPE,
            request.name,
            {
                "fulfilment_status": "Ready for Dispatch",
                "fulfilment_released_by":
                    frappe.session.user,
                "fulfilment_released_on": released_on,
                "fulfilment_release_evidence": evidence,
                "fulfilment_manifest": json.dumps(
                    manifest,
                    sort_keys=True,
                    default=str
                )
            }
        )

        require(
            combined_posting.invoice_snapshot(
                invoice.name
            ) == original,
            "Original invoice or ledger changed."
        )

        return {
            "request": request.name,
            "fulfilment_status": "Ready for Dispatch",
            "manifest": manifest,
            "invoice_modified": False,
            "stock_posting_performed": False,
            "fulfilment_hold_released": False
        }
