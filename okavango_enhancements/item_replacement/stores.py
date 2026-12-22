import math
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, flt


STORES_ROLES = {
    "Stores Officer",
    "Stores Inspector",
}

LOCKED_PARENT_FIELDS = (
    "sales_invoice",
    "company",
    "customer",
    "invoice_update_stock",
    "requested_by",
    "customer_confirmed",
    "confirmed_by",
    "confirmed_on",
    "confirmation_reference",
    "replacement_reason",
    "replacement_status",
    "completed_by",
    "completed_on",
    "stock_entry",
    "delivery_note",
    "credit_note",
    "replacement_invoice",
    "financial_status",
    "finance_remarks",
    "reconciliation_journal",
    "stock_correction_route",
    "original_stock_restoration",
    "original_stock_restored_qty",
    "original_stock_restored_uom",
    "stock_accounting_currency",
    "original_stock_restored_value",
    "replacement_stock_issued_value",
    "net_stock_expense_change",
    "stock_posting_evidence",
)

LOCKED_ITEM_FIELDS = (
    "original_invoice_item",
    "original_item",
    "original_warehouse",
    "original_qty",
    "original_uom",
    "qty_to_replace",
    "replacement_item",
    "replacement_qty",
    "replacement_uom",
    "original_unit_cost",
    "replacement_unit_cost",
    "cost_variance",
)


def require_stores_role():
    from .permissions import has_replacement_stores

    if not has_replacement_stores():
        frappe.throw(
            _("Only authorised Stores users "
              "can verify replacement drafts."),
            frappe.PermissionError,
        )


def validate_warehouse(warehouse_name, company):
    warehouse = frappe.get_doc(
        "Warehouse", warehouse_name
    )

    warehouse.check_permission("read")

    if warehouse.company != company:
        frappe.throw(
            _("Replacement warehouse must belong "
              "to the invoice company.")
        )

    if cint(warehouse.is_group):
        frappe.throw(
            _("Group warehouses cannot be used.")
        )

    if cint(warehouse.disabled):
        frappe.throw(
            _("Disabled warehouses cannot be used.")
        )

    return warehouse


def validate_store_draft(doc):

    from .submission import require_store_company

    require_store_company(doc.company)

    doc.check_permission("write")

    previous = doc.get_doc_before_save()

    if not previous:
        frappe.throw(
            _("Previous replacement record was not found.")
        )

    if doc.docstatus != 0 or previous.docstatus != 0:
        frappe.throw(
            _("Only draft replacements can be verified.")
        )

    if previous.replacement_status != "Pending Stores":
        frappe.throw(
            _("Replacement is not pending Stores.")
        )

    from datetime import datetime

    for field in LOCKED_PARENT_FIELDS:

        if field == "confirmed_on":

            incoming = doc.get(field)
            stored = previous.get(field)

            if isinstance(incoming, str):
                try:
                    incoming = (
                        datetime.fromisoformat(incoming)
                        if len(incoming) >= 19
                        else None
                    )
                except ValueError:
                    incoming = None

            if (
                isinstance(incoming, datetime)
                and isinstance(stored, datetime)
                and incoming.tzinfo is None
                and stored.tzinfo is None
            ):

                same_timestamp = incoming == stored

                same_second = (
                    incoming.microsecond == 0
                    and incoming ==
                        stored.replace(microsecond=0)
                )

                if same_timestamp or same_second:

                    # Preserve the original database
                    # timestamp, including microseconds.
                    doc.set(field, stored)
                    continue

        if doc.get(field) != previous.get(field):
            frappe.throw(
                _("Confirmed field cannot be changed: {0}")
                .format(field)
            )

    old_rows = {
        row.name: row for row in previous.items
    }

    current_names = [row.name for row in doc.items]

    if (
        len(current_names) != len(old_rows)
        or set(current_names) != set(old_rows)
    ):
        frappe.throw(
            _("Confirmed replacement rows cannot "
              "be added or removed by Stores.")
        )

    warehouse_cache = {}
    stock_cache = {}
    verified_totals = defaultdict(float)

    for row in doc.items:
        old = old_rows[row.name]
        if row.idx != old.idx:
            frappe.throw(_("Replacement line order is fixed."))
        if (doc.stock_entry and (row.replacement_warehouse or "") != (old.replacement_warehouse or "")
                and frappe.flags.get("okavango_source_request") is not doc):
            frappe.throw(_("Use Save Source Warehouse on the linked draft Stock Entry."))

        for field in LOCKED_ITEM_FIELDS:
            if row.get(field) != old.get(field):
                frappe.throw(
                    _("Row {0}: Confirmed field cannot "
                      "be changed: {1}")
                    .format(row.idx, field)
                )

        try:
            verified = float(row.verified_qty or 0)
        except (ValueError, TypeError):
            frappe.throw(
                _("Invalid verified quantity.")
            )

        if (
            not math.isfinite(verified)
            or verified < 0
            or verified > flt(row.replacement_qty)
        ):
            frappe.throw(
                _("Row {0}: Verified quantity cannot "
                  "exceed the agreed replacement quantity.")
                .format(row.idx)
            )

        row.verified_qty = verified

        item = frappe.get_doc(
            "Item", row.replacement_item
        )

        if (
            cint(item.disabled)
            or not cint(item.is_stock_item)
            or not cint(item.is_sales_item)
            or item.stock_uom != row.replacement_uom
        ):
            frappe.throw(
                _("Row {0}: Replacement item or "
                  "unit of measure is no longer valid.")
                .format(row.idx)
            )

        if cint(frappe.db.get_value(
            "UOM", item.stock_uom, "must_be_whole_number"
        )) and not verified.is_integer():
            frappe.throw(
                _("Row {0}: Quantity must be a whole number.")
                .format(row.idx)
            )

        if not row.replacement_warehouse:
            row.available_stock = 0

            if verified > 0:
                frappe.throw(
                    _("Row {0}: Select a replacement warehouse.")
                    .format(row.idx)
                )

            continue

        warehouse_name = row.replacement_warehouse

        if warehouse_name not in warehouse_cache:
            warehouse_cache[warehouse_name] = (
                validate_warehouse(
                    warehouse_name, doc.company
                )
            )

        key = (row.replacement_item, warehouse_name)

        from .warehouse_choice import check_choice
        stock_cache[key] = check_choice(doc, row)

        row.available_stock = stock_cache[key]

        verified_totals[key] += verified

    for key, total in verified_totals.items():
        if total > 0 and total > stock_cache[key]:
            frappe.throw(
                _("Insufficient system stock for {0} "
                  "in {1}. Verified: {2}; Stock: {3}.")
                .format(
                    key[0],
                    key[1],
                    total,
                    stock_cache[key],
                )
            )


# Protected dispatch accountability fields.
LOCKED_PARENT_FIELDS += ('fulfilment_status', 'fulfilment_released_by', 'fulfilment_released_on', 'fulfilment_release_evidence', 'fulfilment_handover_by', 'fulfilment_handover_on', 'fulfilment_handover_reference', 'fulfilment_manifest')


LOCKED_PARENT_FIELDS += ('withdrawn_by', 'withdrawn_on', 'withdrawal_reason', 'withdrawal_no_handover_confirmed')
