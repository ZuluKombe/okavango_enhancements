import frappe
from .delivery_time import time_requires_review

from frappe.utils import cint, get_datetime, now_datetime

from . import (
    api, submission, atomic_stock,
    combined_posting, fulfilment_guard,
    permissions as security
)

require = submission.require

WITHDRAWAL_READY = True


def ready():

    # Withdrawal is a recovery operation.
    # Its own gate is independent of new request creation.

    return WITHDRAWAL_READY


def require_actor(request):

    request.check_permission("read")
    request.check_permission("write")

    submission.require_store_company(request.company)

    require(
        frappe.session.user not in (
            request.requested_by,
            request.confirmed_by
        ),
        "Independent Stores withdrawal required."
    )


def validate_pending(request, invoice):

    require_actor(request)

    require(
        request.docstatus == 0
        and request.replacement_status == "Pending Stores",
        "Only pending Stores requests may be withdrawn."
    )

    require(
        request.sales_invoice == invoice.name
        and request.company == invoice.company
        and request.customer == invoice.customer
        and invoice.docstatus == 1,
        "Original invoice identity requires review."
    )

    require(
        invoice.custom_order_status in (
            "Ordered", "Delayed", "Ready"
        )
        and not time_requires_review(invoice.company, invoice.custom_actual_delivery_time),
        "Existing dispatch activity requires review."
    )

    require(
        request.fulfilment_status == "Not Released"
        and not request.fulfilment_manifest
        and not request.fulfilment_released_by
        and not request.fulfilment_handover_by,
        "Released replacements cannot be withdrawn."
    )

    require(
        not request.completed_by
        and not request.completed_on
        and not request.stock_posting_evidence
        and not request.original_stock_restoration
        and not request.delivery_note
        and not request.credit_note
        and not request.replacement_invoice
        and not request.reconciliation_journal
        and request.financial_status == "Not Assessed",
        "Existing stock or financial activity requires review."
    )

    require(
        not request.withdrawn_by
        and not request.withdrawn_on
        and not request.withdrawal_reason,
        "Replacement already withdrawn."
    )

    require(
        all(
            row.dispatch_state not in (
                "DISPATCHED",
                "PARTIALLY_DISPATCHED"
            )
            for row in request.items
        ),
        "Physical handover requires separate review."
    )


def get_linked_draft(request):

    # Current database read, not a cached list.

    rows = frappe.db.sql(
        """
        SELECT name
        FROM `tabStock Entry`
        WHERE
            (
                sales_invoice_no = %s
                AND docstatus != 2
            )
            OR custom_okavango_replacement_request = %s
            OR custom_okavango_restoration_request = %s
        ORDER BY name
        FOR UPDATE
        """,
        (
            request.sales_invoice,
            request.name,
            request.name
        )
    )

    expected = (
        {request.stock_entry}
        if request.stock_entry
        else set()
    )

    from . import history
    invoice = frappe.get_doc("Sales Invoice", request.sales_invoice)
    prior = history.before(invoice, request, lock=True)
    require(
        {row[0] for row in rows} == expected | history.references(prior),
        "Unexpected linked stock transactions."
    )

    if not request.stock_entry:
        return None

    entry = frappe.get_doc(
        "Stock Entry",
        request.stock_entry,
        for_update=True
    )

    entry.check_permission("read")

    require(
        entry.docstatus == 0
        and entry.company == request.company
        and entry.stock_entry_type == "Replacements"
        and entry.purpose == "Material Issue"
        and entry.sales_invoice_no == request.sales_invoice
        and entry.get(security.STOCK_LINK) == request.name
        and not entry.get(security.RESTORATION_LINK),
        "Only the original unsubmitted managed draft "
        "may be retired."
    )

    verify_no_ledger(entry.name)

    return entry


def verify_no_ledger(entry_name):

    for dt in [
        "Stock Ledger Entry",
        "GL Entry",
        "Payment Ledger Entry"
    ]:

        rows = frappe.db.sql(
            f"""
            SELECT name
            FROM `tab{dt}`
            WHERE voucher_type = %s
              AND voucher_no = %s
            FOR UPDATE
            """,
            ("Stock Entry", entry_name)
        )

        require(
            not rows,
            "Existing ledger activity prevents withdrawal."
        )


@frappe.whitelist(methods=["GET"])
def can_withdraw(request_name):

    if not ready():
        return {"allowed": False}

    try:

        request = frappe.get_doc(
            api.DOCTYPE, request_name
        )

        require_actor(request)

        invoice = frappe.get_doc(
            "Sales Invoice", request.sales_invoice
        )

        invoice.check_permission("read")

        validate_pending(request, invoice)

        return {"allowed": True}

    except (
        frappe.PermissionError,
        frappe.ValidationError,
        frappe.DoesNotExistError
    ):

        frappe.clear_messages()

        return {"allowed": False}


@frappe.whitelist(methods=["POST"])
def withdraw_replacement(
    request_name,
    expected_modified,
    reason,
    no_physical_handover=0
):

    require(ready(), "Replacement withdrawal is disabled.")

    require(
        isinstance(reason, str)
        and 8 <= len(reason.strip()) <= 1000,
        "Provide a withdrawal reason of 8 to 1000 characters."
    )

    require(
        cint(no_physical_handover) == 1,
        "Confirm that no replacement stock was handed over."
    )

    with atomic_stock.posting_transaction():

        initial = frappe.get_doc(
            api.DOCTYPE, request_name
        )

        require_actor(initial)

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

        invoice.check_permission("read")

        require(
            expected_modified
            and get_datetime(expected_modified)
                == get_datetime(request.modified),
            "Replacement changed. Reload the form."
        )

        validate_pending(request, invoice)

        entry = get_linked_draft(request)

        original = combined_posting.invoice_snapshot(
            invoice.name
        )

        if entry:

            # Retain the managed reverse link and parent reference.
            # Remove only the active invoice reference.

            frappe.db.set_value(
                "Stock Entry",
                entry.name,
                "sales_invoice_no",
                None
            )

        frappe.db.set_value(
            api.DOCTYPE,
            request.name,
            {
                "replacement_status": "Cancelled",
                "withdrawn_by": frappe.session.user,
                "withdrawn_on": now_datetime(),
                "withdrawal_reason": reason.strip(),
                "withdrawal_no_handover_confirmed": 1
            }
        )

        updated = frappe.get_doc(
            api.DOCTYPE, request.name
        )

        require(
            updated.docstatus == 0
            and updated.replacement_status == "Cancelled"
            and updated.withdrawn_by == frappe.session.user
            and updated.withdrawn_on
            and updated.withdrawal_reason == reason.strip()
            and cint(updated.withdrawal_no_handover_confirmed)
            and updated.stock_entry == request.stock_entry,
            "Withdrawal audit verification failed."
        )

        if entry:

            retired = frappe.get_doc(
                "Stock Entry", entry.name
            )

            require(
                retired.docstatus == 0
                and not retired.sales_invoice_no
                and retired.get(security.STOCK_LINK)
                    == updated.name,
                "Managed draft retirement could not be verified."
            )

            verify_no_ledger(retired.name)

        require(
            combined_posting.invoice_snapshot(invoice.name)
                == original,
            "Original invoice or ledger changed."
        )

        require(
            all(r.name != request.name for r in fulfilment_guard.active_requests([invoice.name])),
            "Original invoice still has an active replacement."
        )

        return {
            "request": updated.name,
            "replacement_status": "Cancelled",
            "retired_stock_entry": updated.stock_entry,
            "invoice_modified": False,
            "stock_posting_performed": False,
            "fulfilment_hold_released": True
        }
