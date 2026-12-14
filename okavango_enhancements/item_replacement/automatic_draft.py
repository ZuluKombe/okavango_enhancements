import frappe
from .delivery_time import time_requires_review

from frappe import _
from frappe.utils import cint, flt

from . import api, movement, stock_issue


LINK_FIELD = "custom_okavango_replacement_request"

ACCOUNTING_FIELDS = {
    "Okavango Foods Limited": (
        "ofl_expense_account", "ofl_cost_center"
    ),
    "Okavango Catering Limited": (
        "ocl_expense_account", "ocl_cost_center"
    )
}


def eligible_movement(evidence):

    if evidence["docstatus"] != 1:
        return False

    if time_requires_review(evidence.get("company"), evidence.get("actual_delivery_time")):
        return False

    if evidence.get("order_status") not in (
        "Ordered", "Delayed", "Ready"
    ):
        return False

    rows = evidence.get("items") or []

    return bool(rows) and all(
        row["movement_state"] == "NO_DIRECT_STOCK_DEDUCTION"
        and not row.get("review_flags")
        for row in rows
    )


def prepare_automatic_draft(request, invoice):

    if (
        request.sales_invoice != invoice.name
        or request.company != invoice.company
        or not cint(request.customer_confirmed)
    ):
        frappe.throw(_("Invalid replacement confirmation."))

    evidence = movement.inspect_invoice(
        invoice.name,
        list(dict.fromkeys(row.original_invoice_item for row in request.items))
    )

    if not eligible_movement(evidence):
        return None, "Original transaction requires Stores review."

    if frappe.db.exists(
        "Stock Entry",
        {
            "sales_invoice_no": invoice.name,
            "docstatus": ["!=", 2]
        }
    ):
        return None, "Existing stock movement requires review."

    settings = frappe.get_cached_doc(api.SETTINGS)

    fields = ACCOUNTING_FIELDS.get(invoice.company)

    if not fields:
        frappe.throw(_("Unsupported replacement company."))

    expense_account = settings.get(fields[0])
    cost_center = settings.get(fields[1])

    if not expense_account or not cost_center:
        return None, "Replacement accounting settings incomplete."

    lines = []
    totals = {}

    for row in request.items:

        item = frappe.get_doc("Item", row.replacement_item)

        from .warehouse_choice import check_candidate
        from .selection import original_for
        warehouse = check_candidate(item, flt(row.replacement_qty), invoice,
                                    original_for(row, invoice), totals)
        if not warehouse:
            return None, "Awaiting stock allocation by Stores."

        qty = flt(row.replacement_qty)

        key = (item.name, warehouse)

        totals[key] = totals.get(key, 0) + qty

        lines.append({
            "item_code": item.name,
            "warehouse": warehouse,
            "qty": qty
        })

    for (code, warehouse), qty in totals.items():

        actual = flt(frappe.db.get_value(
            "Bin",
            {
                "item_code": code,
                "warehouse": warehouse
            },
            "actual_qty"
        ))

        if actual < qty:
            return None, "Insufficient stock; pending Stores."

    draft = stock_issue.build_draft(
        invoice, lines, expense_account, cost_center
    )

    draft.set(LINK_FIELD, request.name)

    draft.remarks = (
        f"Replacement Request: {request.name}; "
        f"Sales Invoice: {invoice.name}. "
        "Pending physical verification by Stores."
    )

    return draft, "Stock Entry prepared for Stores."


def create_linked_draft(request, invoice):

    # Internal service; not a public API.

    api.require_customer_care()

    if (
        not api.DRAFT_FLOW_READY
        or not api.feature_enabled(invoice.company)
        or not frappe.flags.get("okavango_replacement_creation")
    ):
        frappe.throw(
            _("Automatic replacement creation is disabled."),
            frappe.PermissionError
        )

    if request.is_new() or request.docstatus != 0:
        frappe.throw(_("A saved replacement request is required."))

    existing = frappe.db.get_value(
        "Stock Entry",
        {LINK_FIELD: request.name},
        "name"
    )

    if existing:
        frappe.throw(_("A linked Stock Entry already exists."))

    draft, message = prepare_automatic_draft(
        request, invoice
    )

    if not draft:
        return message

    # Permit only this specific server-created draft.
    # No submission privilege is granted to Customer Care.

    previous = frappe.flags.get(
        "okavango_managed_draft_object"
    )

    frappe.flags.okavango_managed_draft_object = draft

    try:
        draft.insert(ignore_permissions=True)
    finally:
        frappe.flags.okavango_managed_draft_object = previous

    if draft.docstatus != 0:
        frappe.throw(_("Unexpected Stock Entry submission."))

    frappe.db.set_value(
        request.doctype,
        request.name,
        "stock_entry",
        draft.name
    )

    request.stock_entry = draft.name

    return message
