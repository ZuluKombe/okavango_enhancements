import math

import frappe
from frappe import _
from frappe.utils import cint, now_datetime


SETTINGS = "Okavango Item Replacement Settings"
DOCTYPE = "Okavango Item Replacement"

CUSTOMER_CARE_ROLES = {
    "Customer Care Agent",
    "Customer Care Shift Supervisor",
}

COMPANY_FIELDS = {
    "Okavango Foods Limited": "enable_for_ofl",
    "Okavango Catering Limited": "enable_for_ocl",
}

# Temporary development interlock.
# Do not remove until dispatch and accounting
# safeguards have been implemented and tested.
DRAFT_FLOW_READY = True


def feature_enabled(company):
    settings = frappe.get_cached_doc(SETTINGS)
    company_field = COMPANY_FIELDS.get(company)

    return bool(
        company_field
        and cint(settings.enable_item_replacement)
        and cint(settings.get(company_field))
    )


def authorised_customer_care():
    from .permissions import has_replacement_customer_care

    return has_replacement_customer_care()


def require_customer_care():
    if not authorised_customer_care():
        frappe.throw(
            _("Only authorised Customer Care users "
              "can initiate replacements."),
            frappe.PermissionError,
        )


def positive_qty(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        frappe.throw(_("Invalid replacement quantity."))

    if not math.isfinite(number) or number <= 0:
        frappe.throw(
            _("Replacement quantities must be positive.")
        )

    return number


def get_invoice(invoice_name, for_update=False):
    invoice = frappe.get_doc(
        "Sales Invoice",
        invoice_name,
        for_update=for_update,
    )

    invoice.check_permission("read")

    from .permissions import require_customer_care_company

    require_customer_care_company(invoice.company)

    if invoice.docstatus not in (0, 1):
        frappe.throw(_("Cancelled invoices are not eligible."))

    if cint(invoice.is_return):
        frappe.throw(
            _("Credit notes and return invoices "
              "are not eligible.")
        )

    return invoice


@frappe.whitelist()
def can_request_replacement(sales_invoice):

    if not DRAFT_FLOW_READY:
        return {"allowed": False, "reason": "The replacement workflow is disabled."}

    if not authorised_customer_care():
        return {"allowed": False, "reason": "An authorised Customer Care account is required."}

    from . import admission

    try:

        invoice = get_invoice(sales_invoice)

        if not feature_enabled(invoice.company):
            return {"allowed": False, "reason": "Replacement is disabled for this company."}

        from . import history, selection
        from .order_delivery import remainder
        previous = history.active(invoice)
        try:
            history.validate(invoice, previous)
            left = remainder(invoice, history.combined(previous)) if previous else {}
            if previous and not left:
                frappe.throw(_("All original products have been replaced."))
            route = admission.validate_invoice(invoice, previous=previous)
            charges = selection.service_ids(invoice)
            available = {r.name: r.qty for r in invoice.items if r.name not in charges}
        except frappe.ValidationError as exc:
            frappe.clear_messages()
            return {"allowed": False, "reason": str(exc)[:240]}

        return {
            "allowed": True,
            "remaining": left if previous else available,
            "stock_route": route
        }

    except (
        frappe.ValidationError,
        frappe.PermissionError,
        frappe.DoesNotExistError
    ):

        frappe.clear_messages()

        return {"allowed": False, "reason": "Check invoice access, company permissions and invoice type."}



@frappe.whitelist(methods=["POST"])
def create_draft(
    sales_invoice,
    items,
    reason,
    customer_confirmed=0,
    confirmation_reference=None,
    unchanged_bill=0,
):
    if not DRAFT_FLOW_READY:
        frappe.throw(
            _("Replacement draft creation is not yet enabled.")
        )

    require_customer_care()

    if cint(customer_confirmed) != 1:
        frappe.throw(
            _("Customer acceptance must be confirmed.")
        )

    reason = str(reason or "").strip()
    evidence = str(confirmation_reference or "").strip()

    if not reason:
        frappe.throw(_("A replacement reason is required."))

    if not evidence:
        frappe.throw(
            _("Customer confirmation evidence is required.")
        )

    # Verify access before acquiring a transaction lock.
    get_invoice(sales_invoice)

    invoice = get_invoice(
        sales_invoice, for_update=True
    )

    if not feature_enabled(invoice.company):
        frappe.throw(
            _("Item Replacement is disabled for this company.")
        )

    from . import admission, atomic_stock

    from .order_delivery import check_open
    check_open(invoice, lock=True)
    from . import history, selection
    previous = history.active(invoice, lock=True)
    history.validate(invoice, previous)

    rows = (
        frappe.parse_json(items)
        if isinstance(items, str)
        else items
    )

    if not isinstance(rows, list) or not rows:
        frappe.throw(
            _("Select at least one invoice item.")
        )

    if cint(unchanged_bill) != 1:
        frappe.throw(_("Confirm unchanged customer total. Refer price adjustments to Finance."))
    evidence = "Customer accepted unchanged invoice total. " + evidence

    charges = selection.service_ids(invoice)
    original_rows = {
        row.name: row for row in invoice.items if row.name not in charges
    }

    route = admission.validate_invoice(invoice, previous=previous)

    replacement = frappe.new_doc(DOCTYPE)

    replacement.sales_invoice = invoice.name
    replacement.company = invoice.company
    replacement.customer = invoice.customer
    replacement.invoice_update_stock = cint(
        invoice.update_stock
    )

    replacement.requested_by = frappe.session.user
    replacement.confirmed_by = frappe.session.user
    replacement.confirmed_on = now_datetime()
    replacement.customer_confirmed = 1
    replacement.confirmation_reference = evidence
    replacement.replacement_reason = reason
    replacement.replacement_status = "Pending Stores"

    for row in rows:
        if not isinstance(row, dict):
            frappe.throw(_("Invalid replacement row."))

        row_id = row.get("original_invoice_item")

        if row_id not in original_rows:
            frappe.throw(
                _("Selected item does not belong "
                  "to this invoice.")
            )

        original = original_rows[row_id]

        qty = positive_qty(row.get("qty_to_replace"))

        if qty > float(original.qty):
            frappe.throw(
                _("Replacement quantity exceeds "
                  "invoiced quantity.")
            )

        replacement_code = row.get("replacement_item")

        if not replacement_code:
            frappe.throw(_("Select a replacement item."))

        if replacement_code == original.item_code:
            frappe.throw(
                _("Replacement item must differ "
                  "from the original item.")
            )

        replacement_item = frappe.get_doc(
            "Item", replacement_code
        )
        replacement_item.check_permission("read")

        if (
            cint(replacement_item.disabled)
            or not cint(replacement_item.is_stock_item)
            or not cint(replacement_item.is_sales_item)
        ):
            frappe.throw(
                _("Replacement must be an active "
                  "sellable stock item.")
            )

        original_is_stock = frappe.db.get_value(
            "Item",
            original.item_code,
            "is_stock_item",
        )

        if not cint(original_is_stock):
            frappe.throw(
                _("Non-stock and bundled invoice items "
                  "require separate handling.")
            )

        replacement_qty = positive_qty(
            row.get("replacement_qty")
        )

        replacement.append("items", {
            "original_invoice_item": original.name,
            "original_item": original.item_code,
            "original_warehouse": original.warehouse,
            "original_qty": original.qty,
            "original_uom": original.uom,
            "qty_to_replace": qty,
            "replacement_item": replacement_item.name,
            "replacement_qty": replacement_qty,
            "replacement_uom": replacement_item.stock_uom,
        })

    admission.validate_selection(replacement, invoice)
    if previous:
        from .order_delivery import remainder
        left = remainder(invoice, history.combined(previous + [replacement]))
        if not cint(invoice.update_stock) and not left:
            frappe.throw(_("A follow-up cannot empty the existing Delivery Note. Refer to Stores."))

    # Controlled creation path only.
    # No payment, invoice or stock posting takes place.
    with atomic_stock.posting_transaction():
        frappe.flags.okavango_replacement_creation = True

        try:
            replacement.insert(ignore_permissions=True)
            # Read back field precision before creating any linked stock document.
            replacement.reload()
            admission.validate_selection(replacement, invoice)
            selection.allocations(history.combined(previous + [replacement]), invoice)
            if len(rows) != len(replacement.items) or any(
                saved.original_invoice_item != raw.get("original_invoice_item")
                or saved.replacement_item != raw.get("replacement_item")
                or float(saved.qty_to_replace) != positive_qty(raw.get("qty_to_replace"))
                or float(saved.replacement_qty) != positive_qty(raw.get("replacement_qty"))
                for raw, saved in zip(rows, replacement.items)
            ):
                frappe.throw(_("Saved quantities differ. Check unit precision and try again."))

            from .automatic_draft import create_linked_draft

            if previous:
                draft_note = "Awaiting stock allocation by Stores."
            else:
                draft_note = create_linked_draft(replacement, invoice)
        finally:
            frappe.flags.okavango_replacement_creation = False

        if route == "REPLACEMENT_ISSUE_ONLY" and draft_note == "Awaiting stock allocation by Stores.":
            if replacement.stock_entry or replacement.original_stock_restoration:
                frappe.throw(_("Unexpected stock documents."))
        else:
            admission.verify_created(replacement, route)

    return {
        "name": replacement.name,
        "docstatus": replacement.docstatus,
        "status": replacement.replacement_status,
        "stock_entry": replacement.stock_entry,
        "draft_note": draft_note,

    }
