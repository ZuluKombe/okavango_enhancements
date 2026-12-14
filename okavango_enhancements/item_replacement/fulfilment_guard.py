import frappe

from frappe import _
from frappe.utils import cint


REQUEST = "Okavango Item Replacement"

DISPATCH_STATES = {
    "Picked Up",
    "Dispatched",
    "Returned/Rejected"
}


def active_requests(invoice_names):

    names = sorted(set(filter(None, invoice_names)))

    if not names:
        return []

    placeholders = ", ".join(["%s"] * len(names))

    # Serialise checks against replacement initiation.
    frappe.db.sql(
        f"""
        SELECT name
        FROM `tabSales Invoice`
        WHERE name IN ({placeholders})
        ORDER BY name
        FOR UPDATE
        """,
        tuple(names)
    )

    return frappe.db.sql(
        f"""
        SELECT name, sales_invoice, replacement_status
        FROM `tabOkavango Item Replacement`
        WHERE sales_invoice IN ({placeholders})
          AND docstatus != 2
          AND COALESCE(replacement_status, '')
              NOT IN ('Rejected', 'Cancelled')
        FOR UPDATE
        """,
        tuple(names),
        as_dict=True
    )


def require_clear(invoice_names):

    requests = active_requests(invoice_names)

    if not requests:
        return

    frappe.throw(
        _(
            "A replacement request exists for this invoice. "
            "Complete the controlled replacement and "
            "fulfilment correction process before "
            "continuing this transaction."
        )
    )


def protect_invoice(doc, method=None):

    if method == "validate":

        if doc.is_new() or cint(doc.docstatus) != 0:
            return

    elif method == "before_update_after_submit":

        old = doc.get_doc_before_save()

        if not old:
            old = frappe.db.get_value(
                "Sales Invoice",
                doc.name,
                [
                    "custom_order_status",
                    "custom_actual_delivery_time"
                ],
                as_dict=True
            )

        old = old or {}

        status_changed = (
            doc.get("custom_order_status")
            != old.get("custom_order_status")
        )

        delivery_changed = (
            str(doc.get("custom_actual_delivery_time") or "")
            != str(old.get("custom_actual_delivery_time") or "")
        )

        dispatch_attempt = status_changed

        if not dispatch_attempt and not delivery_changed:
            return

    elif method not in (
        "before_submit",
        "before_cancel",
        "on_trash"
    ):
        return

    names = {doc.name}

    if (
        cint(doc.get("is_return"))
        and cint(doc.get("update_stock"))
        and doc.get("return_against")
    ):
        names.add(doc.return_against)

    require_clear(names)


def invoice_names_for_delivery(doc):

    names = set()
    invoice_rows = set()
    sales_order_rows = set()
    sales_orders = set()

    for row in doc.get("items") or []:

        if row.get("against_sales_invoice"):
            names.add(row.against_sales_invoice)

        if row.get("si_detail"):
            invoice_rows.add(row.si_detail)

        if row.get("so_detail"):
            sales_order_rows.add(row.so_detail)

        elif row.get("against_sales_order"):
            sales_orders.add(row.against_sales_order)

    meta = frappe.get_meta("Sales Invoice Item")

    lookups = [
        ("name", invoice_rows),
        ("so_detail", sales_order_rows),
        ("sales_order", sales_orders),
        ("delivery_note", {doc.name} if doc.name else set()),
        (
            "dn_detail",
            {
                row.name
                for row in doc.get("items") or []
                if row.name
            }
        )
    ]

    for field, values in lookups:

        if not values:
            continue

        if field != "name" and not meta.has_field(field):
            continue

        parents = frappe.get_all(
            "Sales Invoice Item",
            filters={
                field: ["in", sorted(values)],
                "parenttype": "Sales Invoice"
            },
            pluck="parent",
            limit_page_length=0
        )

        names.update(parents)

    return names


def protect_delivery(doc, method=None):

    if method == "before_save" and frappe.flags.get("replacement_remaining_draft") is doc:
        return
    names = invoice_names_for_delivery(doc)
    old = doc.get_doc_before_save()
    if old:
        names.update(invoice_names_for_delivery(old))
    active = active_requests(names)
    if not active:
        return
    from .order_delivery import guard_note, recorded_note
    if method in ("before_cancel", "on_trash"):
        for item in active:
            request = frappe.get_doc(REQUEST, item.name)
            if recorded_note(request) == doc.name:
                frappe.throw(_("Resolve the linked replacement before removing this Delivery Note."))
        return
    guard_note(doc, method, active)


def protect_unmanaged_stock_issue(doc, method=None):
    if doc.get("custom_okavango_restoration_request"):

        from .combined_posting import allow_managed_event

        if allow_managed_event(doc, "before_submit"):
            return


    # Managed entries have their own submission guard.
    if doc.get("custom_okavango_replacement_request"):
        return

    if doc.get("sales_invoice_no"):

        require_clear({
            doc.sales_invoice_no
        })
