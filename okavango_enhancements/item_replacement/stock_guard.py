import frappe
from frappe import _


LINK_FIELD = "custom_okavango_replacement_request"


def is_managed_entry(doc):
    if doc.name and not doc.is_new():

        persisted = frappe.db.get_value(
            "Stock Entry", doc.name, LINK_FIELD
        )

        if persisted:
            return True


    if doc.get(LINK_FIELD):
        return True

    previous = doc.get_doc_before_save()

    return bool(
        previous and previous.get(LINK_FIELD)
    )


def protect_managed_entry(doc, method=None):
    from .combined_posting import allow_managed_event

    if allow_managed_event(doc, method):
        return

    # Restoration entries are locked in this release.
    restoration_field = "custom_okavango_restoration_request"

    restoration = doc.get(restoration_field)

    if doc.name and not doc.is_new():

        restoration = restoration or frappe.db.get_value(
            "Stock Entry", doc.name, restoration_field
        )

    if restoration:

        frappe.throw(
            "Managed original stock restoration is locked "
            "until controlled correction is enabled.",
            frappe.PermissionError
        )


    # Ordinary Stock Entries are not affected.
    if not is_managed_entry(doc):
        return

    from . import api

    if (
        method in ("before_insert", "validate")
        and doc.is_new()
        and doc.docstatus == 0
        and doc.get(LINK_FIELD)
        and doc.stock_entry_type == "Replacements"
        and doc.purpose == "Material Issue"
        and frappe.flags.get(
            "okavango_managed_draft_object"
        ) is doc
        and frappe.flags.get(
            "okavango_replacement_creation"
        )
        and api.DRAFT_FLOW_READY
        and api.feature_enabled(doc.company)
    ):
        return

    if (method == "validate" and not doc.is_new() and doc.docstatus == 0
            and frappe.flags.get("okavango_source_entry") is doc
            and doc.get(LINK_FIELD) and doc.stock_entry_type == "Replacements"
            and doc.purpose == "Material Issue" and api.feature_enabled(doc.company)):
        return

    from . import planner, submission, automatic_draft

    context = frappe.flags.get(
        "okavango_managed_submit_context"
    )

    if (
        method in ("validate", "before_submit")
        and context
        and context.get("entry") is doc
        and context.get("request") == doc.get(LINK_FIELD)
        and context.get("user") == frappe.session.user
        and not doc.is_new()
        and doc.docstatus == 1
        and doc.stock_entry_type == "Replacements"
        and doc.purpose == "Material Issue"
        and planner.POSTING_READY
        and api.DRAFT_FLOW_READY
        and api.feature_enabled(doc.company)
    ):

        request = frappe.get_doc(
            api.DOCTYPE, context.request
        )

        submission.require_store_company(doc.company)

        submission.require(
            request.stock_entry == doc.name
            and request.company == doc.company
            and request.sales_invoice == doc.sales_invoice_no
            and request.replacement_status == "Pending Stores",
            "Invalid controlled replacement submission."
        )

        settings = frappe.get_cached_doc(api.SETTINGS)

        fields = automatic_draft.ACCOUNTING_FIELDS[
            doc.company
        ]

        submission.verify_entry_items(
            request,
            doc,
            settings.get(fields[0]),
            settings.get(fields[1])
        )

        return

    # Temporary fail-closed protection.
    # A controlled replacement service will be connected
    # before managed entries are permitted to post.

    frappe.throw(
        _(
            "This Stock Entry belongs to an Okavango "
            "Item Replacement request. Processing is "
            "locked until the controlled replacement "
            "workflow is enabled."
        ),
        frappe.PermissionError
    )
