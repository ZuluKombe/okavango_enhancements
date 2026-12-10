import frappe

from frappe.utils import get_datetime

from . import (
    api,
    stores,
    permissions as security,
    fulfilment_guard
)


def equivalent(first, second):

    if first == second:
        return True

    if first in (None, "") and second in (None, ""):
        return True

    return False


def changed(doc, previous, field):

    first = doc.get(field)
    second = previous.get(field)

    if equivalent(first, second):
        return False

    if (
        doc.meta.get_field(field)
        and doc.meta.get_field(field).fieldtype == "Datetime"
        and first
        and second
    ):

        return get_datetime(first) != get_datetime(second)

    return True


def reject(field):

    frappe.throw(
        "Protected replacement field cannot be changed "
        "through an internal document update: " + field,
        frappe.ValidationError
    )


def protect_invoice(doc, method=None):

    if not doc.name:
        return

    fields = [
        "custom_order_status",
        "custom_actual_delivery_time"
    ]

    previous = frappe.db.get_value(
        "Sales Invoice",
        doc.name,
        fields,
        as_dict=True
    )

    if not previous:
        return

    if any(
        changed(doc, previous, field)
        for field in fields
    ):

        fulfilment_guard.require_clear([doc.name])


def protect_replacement(doc, method=None):

    if not doc.name:
        return

    protected = set(stores.LOCKED_PARENT_FIELDS)

    protected.update({
        "docstatus",
        "replacement_status",
        "fulfilment_status",
        "fulfilment_manifest",
        "stock_posting_evidence",
        "stock_entry",
        "original_stock_restoration",
        "completed_by",
        "completed_on",
        "fulfilment_released_by",
        "fulfilment_released_on",
        "fulfilment_release_evidence",
        "fulfilment_handover_by",
        "fulfilment_handover_on",
        "fulfilment_handover_reference"
    })

    fields = sorted(
        field for field in protected
        if field == "docstatus"
        or (
            doc.meta.has_field(field)
            and doc.meta.get_field(field).fieldtype
                not in ("Table", "Table MultiSelect")
        )
    )

    previous = frappe.db.get_value(
        api.DOCTYPE,
        doc.name,
        fields,
        as_dict=True
    )

    if not previous:
        return

    for field in fields:

        if changed(doc, previous, field):
            reject(field)


def protect_stock_entry(doc, method=None):

    if not doc.name:
        return

    links = [
        security.STOCK_LINK,
        security.RESTORATION_LINK
    ]

    fields = links + [
        "docstatus",
        "sales_invoice_no",
        "company",
        "stock_entry_type",
        "purpose"
    ]

    previous = frappe.db.get_value(
        "Stock Entry",
        doc.name,
        fields,
        as_dict=True
    )

    if not previous:
        return

    managed = any(
        previous.get(field) or doc.get(field)
        for field in links
    )

    if not managed:
        return

    for field in fields:

        if changed(doc, previous, field):
            reject(field)
