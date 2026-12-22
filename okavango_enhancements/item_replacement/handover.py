# OKAVANGO_REQUESTER_HANDOVER_V1
import json
from copy import deepcopy

import frappe
from .delivery_time import time_requires_review

from frappe.utils import now_datetime, get_datetime

from . import (
    api, fulfilment, atomic_stock,
    combined_posting, permissions as security
)

require = fulfilment.require

HANDOVER_READY = True
INVOICE_SYNC_READY = True

HANDOVER_MODES = {
    "Dispatched",
    "Picked Up"
}


def ready(company=None):

    return (
        HANDOVER_READY
        and INVOICE_SYNC_READY
        and fulfilment.ready(company)
    )


def validate_mode(mode):

    require(
        isinstance(mode, str)
        and mode in HANDOVER_MODES,
        "Select Dispatched or Picked Up."
    )

    return mode


def load_ready_request(request_name):

    require(
        ready(),
        "Dispatch handover is disabled."
    )

    user = frappe.session.user

    companies, customer_care, dispatch = (
        fulfilment.handover_access(user)
    )

    if not companies or not (customer_care or dispatch):

        frappe.throw(
            "Authorised handover employee required.",
            frappe.PermissionError
        )

    # Retrieve only the identity needed for
    # company authorisation before loading documents.

    identity = frappe.db.get_value(
        api.DOCTYPE,
        request_name,
        [
            "company", "sales_invoice",
            "customer_confirmed", "confirmation_reference",
            "requested_by", "confirmed_by",
            "physically_verified_by", "completed_by",
            "fulfilment_released_by"
        ],
        as_dict=True
    )

    if (
        not identity
        or identity.company
            not in security.allowed_companies(user)
    ):

        frappe.throw(
            "Replacement is not available for this user.",
            frappe.PermissionError
        )

    require(
        ready(identity.company),
        "Company Dispatch processing is disabled."
    )

    fulfilment.require_handover_actor(identity)

    # Use the same lock order as Stores posting.

    invoice = frappe.get_doc(
        "Sales Invoice",
        identity.sales_invoice,
        for_update=True
    )

    request = frappe.get_doc(
        api.DOCTYPE,
        request_name,
        for_update=True
    )

    require(
        request.company == identity.company
        and request.sales_invoice == invoice.name
        and invoice.company == request.company,
        "Replacement identity has changed."
    )

    fulfilment.require_handover_actor(request)

    require(
        ready(request.company),
        "Company Dispatch processing is disabled."
    )

    require(
        request.replacement_status == "Completed"
        and request.fulfilment_status == "Ready for Dispatch"
        and request.fulfilment_manifest
        and request.fulfilment_released_on
        and request.fulfilment_released_by
            == request.completed_by
        and request.fulfilment_release_evidence,
        "Replacement is not ready for handover."
    )

    require(
        not request.fulfilment_handover_by
        and not request.fulfilment_handover_on
        and not request.fulfilment_handover_reference,
        "Handover has already been recorded."
    )

    return request, invoice


def verify_manifest(request, invoice):

    fulfilment.require_handover_actor(request)

    try:

        recorded = json.loads(
            request.fulfilment_manifest
        )

    except (ValueError, TypeError):

        frappe.throw(
            "Invalid fulfilment manifest."
        )

    require(
        isinstance(recorded, dict),
        "Invalid fulfilment manifest."
    )

    actual = fulfilment.build_manifest(
        request,
        invoice,
        dispatch_verification=True
    )

    actual.update({
        "released_by":
            request.fulfilment_released_by,
        "released_on":
            str(request.fulfilment_released_on)
    })

    require(
        actual == recorded,
        "Fulfilment manifest or posting evidence "
        "has changed. Refer to Stores."
    )

    return actual


def operational_manifest(manifest):

    # Return an explicit allowlist of operational
    # fields, never the full replacement document,
    # original bill, GL entries or inventory costs.

    return {
        "replacement_request":
            manifest["replacement_request"],
        "sales_invoice":
            manifest["sales_invoice"],
        "company":
            manifest["company"],
        "customer":
            manifest["customer"],
        "items": [
            {
                "item_code": row["item_code"],
                "qty": row["qty"],
                "uom": row["uom"],
                "warehouse": row["warehouse"]
            }
            for row in manifest["items"]
        ],
        "stock_entry":
            manifest["stock_entry"],
        "released_by":
            manifest["released_by"],
        "released_on":
            manifest["released_on"],
        "stock_posting_completed": True,
        "additional_stock_posting_required": False
    }


def get_dispatch_manifest(request_name):

    # Internal service only.
    # No general access to protected documents.

    request, invoice = load_ready_request(
        request_name
    )

    manifest = verify_manifest(
        request, invoice
    )

    return {
        "request": request.name,
        "modified": str(request.modified),
        "fulfilment_status":
            request.fulfilment_status,
        "manifest":
            operational_manifest(manifest)
    }



def verify_operational_change(
    before, after, mode, handed_over_on
):

    validate_mode(mode)

    expected = deepcopy(before)
    old = expected["invoice"]
    current = after["invoice"]

    require(
        current.get("custom_order_status") == mode,
        "Invoice order status was not synchronised."
    )

    old["custom_order_status"] = mode

    if mode == "Picked Up":

        require(
            current.get("custom_actual_delivery_time")
            and get_datetime(
                current["custom_actual_delivery_time"]
            ) == get_datetime(handed_over_on),
            "Collection timestamp was not recorded."
        )

        old["custom_actual_delivery_time"] = (
            current["custom_actual_delivery_time"]
        )

    require(
        current.get("modified_by") == frappe.session.user,
        "Unexpected invoice modification actor."
    )

    for field in ["modified", "modified_by"]:
        old[field] = current.get(field)

    require(
        expected == after,
        "Unexpected invoice or ledger modification."
    )


def sync_invoice_status(
    request, invoice, mode, handed_over_on, original
):

    require(
        ready(request.company),
        "Invoice status synchronisation is disabled."
    )

    fulfilment.require_handover_actor(request)
    validate_mode(mode)

    require(
        request.docstatus == 0
        and request.replacement_status == "Completed"
        and request.fulfilment_status == mode
        and request.fulfilment_handover_by
            == frappe.session.user
        and request.fulfilment_handover_on
        and get_datetime(request.fulfilment_handover_on)
            == get_datetime(handed_over_on)
        and request.fulfilment_handover_reference,
        "Verified handover required."
    )

    require(
        invoice.docstatus == 1
        and request.sales_invoice == invoice.name
        and request.company == invoice.company
        and request.customer == invoice.customer
        and invoice.custom_order_status in (
            "Ordered", "Delayed", "Ready"
        )
        and not time_requires_review(invoice.company, invoice.custom_actual_delivery_time),
        "Original invoice dispatch state requires review."
    )

    require(
        combined_posting.invoice_snapshot(invoice.name)
            == original,
        "Original invoice changed before synchronisation."
    )

    values = {
        "custom_order_status": mode
    }

    # Dispatch is not confirmation of actual delivery.

    if mode == "Picked Up":

        values["custom_actual_delivery_time"] = (
            handed_over_on
        )

    # Narrow operational metadata update only.
    # No invoice resubmission or additional stock posting.

    frappe.db.set_value(
        "Sales Invoice",
        invoice.name,
        values
    )

    updated = combined_posting.invoice_snapshot(
        invoice.name
    )

    verify_operational_change(
        original,
        updated,
        mode,
        handed_over_on
    )

    return {
        "invoice_order_status": mode,
        "actual_delivery_time_recorded": (
            mode == "Picked Up"
        )
    }


def confirm_handover(
    request_name,
    expected_modified,
    mode,
    handover_reference
):

    require(
        ready(),
        "Dispatch handover is disabled."
    )

    mode = validate_mode(mode)

    reference = fulfilment.validate_evidence(
        handover_reference
    )

    with atomic_stock.posting_transaction():

        request, invoice = load_ready_request(
            request_name
        )

        require(
            expected_modified
            and get_datetime(expected_modified)
                == get_datetime(request.modified),
            "Replacement changed. Reload the manifest."
        )

        original = combined_posting.invoice_snapshot(
            invoice.name
        )

        manifest = verify_manifest(
            request, invoice
        )

        handed_over_on = now_datetime()

        frappe.db.set_value(
            api.DOCTYPE,
            request.name,
            {
                "fulfilment_status": mode,
                "fulfilment_handover_by":
                    frappe.session.user,
                "fulfilment_handover_on":
                    handed_over_on,
                "fulfilment_handover_reference":
                    reference
            }
        )

        updated = frappe.get_doc(
            api.DOCTYPE, request.name
        )

        require(
            updated.fulfilment_status == mode
            and updated.fulfilment_handover_by
                == frappe.session.user
            and updated.fulfilment_manifest
                == request.fulfilment_manifest,
            "Handover recording could not be verified."
        )

        synchronised = sync_invoice_status(
            updated,
            invoice,
            mode,
            handed_over_on,
            original
        )

        return {
            "request": request.name,
            "fulfilment_status": mode,
            "handover_by": frappe.session.user,
            "handover_on": str(handed_over_on),
            "manifest":
                operational_manifest(manifest),
            "invoice_modified": True,
            "invoice_billing_modified": False,
            **synchronised,
            "stock_posting_performed": False,
            "fulfilment_hold_released": False
        }
