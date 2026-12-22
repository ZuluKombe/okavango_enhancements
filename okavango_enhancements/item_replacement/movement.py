from collections import defaultdict

import frappe
from .delivery_time import time_requires_review
from frappe import _
from frappe.utils import cint, flt


def ledger_entries(voucher_type, voucher_names):

    if not voucher_names:
        return []

    return frappe.get_all(
        "Stock Ledger Entry",
        filters={
            "voucher_type": voucher_type,
            "voucher_no": [
                "in", list(voucher_names)
            ],
            "is_cancelled": 0,
        },
        fields=[
            "voucher_no",
            "voucher_detail_no",
            "item_code",
            "warehouse",
            "actual_qty",
            "stock_value_difference",
        ],
        limit_page_length=0,
    )


def get_delivery_evidence(invoice):

    meta = frappe.get_meta("Delivery Note Item")

    fields = [
        "name",
        "parent",
        "item_code",
        "qty",
        "stock_qty",
        "warehouse",
    ]

    optional_fields = [
        "against_sales_invoice",
        "si_detail",
        "against_sales_order",
        "so_detail",
    ]

    fields.extend([
        field for field in optional_fields
        if meta.has_field(field)
    ])

    found = {}

    def collect(filters):

        filters = {
            **filters,
            "docstatus": 1,
        }

        for row in frappe.get_all(
            "Delivery Note Item",
            filters=filters,
            fields=fields,
            limit_page_length=0,
        ):
            found[row.name] = row

    if meta.has_field("against_sales_invoice"):
        collect({
            "against_sales_invoice": invoice.name
        })

    row_ids = [
        row.name for row in invoice.items
    ]

    if row_ids and meta.has_field("si_detail"):
        collect({
            "si_detail": ["in", row_ids]
        })

    direct_details = sorted({
        row.get("dn_detail")
        for row in invoice.items
        if row.get("dn_detail")
    })

    if direct_details:
        collect({
            "name": ["in", direct_details]
        })

    direct_notes = sorted({
        row.get("delivery_note")
        for row in invoice.items
        if row.get("delivery_note")
    })

    if direct_notes:
        collect({
            "parent": ["in", direct_notes]
        })

    order_details = sorted({
        row.get("so_detail")
        for row in invoice.items
        if row.get("so_detail")
    })

    if order_details and meta.has_field("so_detail"):
        collect({
            "so_detail": ["in", order_details]
        })

    return list(found.values())


def inspect_invoice(invoice_name, row_ids=None, *, residual_request=None):

    # Internal read-only service.
    # Not exposed as a whitelisted API.

    invoice = frappe.get_doc(
        "Sales Invoice", invoice_name
    )

    if invoice.docstatus not in (0, 1):
        frappe.throw(_("Cancelled invoice."))

    if cint(invoice.is_return):
        frappe.throw(_("Return invoices are not eligible."))

    originals = {
        row.name: row
        for row in invoice.items
    }

    selected = (
        list(originals)
        if row_ids is None
        else list(row_ids)
    )

    if not selected or not set(selected).issubset(originals):
        frappe.throw(_("Invalid invoice item selection."))

    invoice_sle = ledger_entries(
        "Sales Invoice", [invoice.name]
    )

    invoice_sle_by_row = defaultdict(list)

    for entry in invoice_sle:
        invoice_sle_by_row[
            entry.voucher_detail_no
        ].append(entry)

    delivery_rows = get_delivery_evidence(invoice)
    from . import order_delivery
    if residual_request is not None:
        order_delivery.require(residual_request.sales_invoice == invoice.name,
                               "Replacement invoice mismatch.")
        approved = order_delivery.verify_residual(invoice, residual_request)
        delivery_rows = [r for r in delivery_rows if r.parent != approved]
    else:
        order_delivery.check_open(invoice)

    delivery_names = sorted({
        row.parent
        for row in delivery_rows
    })

    delivery_sle = ledger_entries(
        "Delivery Note", delivery_names
    )

    delivery_sle_by_row = defaultdict(list)

    for entry in delivery_sle:
        delivery_sle_by_row[
            entry.voucher_detail_no
        ].append(entry)

    delivery_returns = []

    if delivery_names:

        delivery_returns = frappe.get_all(
            "Delivery Note",
            filters={
                "return_against": [
                    "in", delivery_names
                ],
                "docstatus": 1,
                "is_return": 1,
            },
            fields=["name", "return_against"],
            limit_page_length=0,
        )

    credit_notes = frappe.get_all(
        "Sales Invoice",
        filters={
            "return_against": invoice.name,
            "docstatus": 1,
            "is_return": 1,
        },
        fields=[
            "name",
            "update_stock",
            "grand_total",
            "outstanding_amount",
        ],
        limit_page_length=0,
    )

    item_codes = sorted({
        originals[row_id].item_code
        for row_id in selected
    })

    item_meta = {
        item.name: item
        for item in frappe.get_all(
            "Item",
            filters={
                "name": ["in", item_codes]
            },
            fields=[
                "name",
                "is_stock_item",
                "disabled",
                "stock_uom",
                "has_batch_no",
                "has_serial_no",
            ],
            limit_page_length=0,
        )
    }

    bundle_codes = set(
        frappe.get_all(
            "Product Bundle",
            filters={
                "new_item_code": [
                    "in", item_codes
                ]
            },
            pluck="new_item_code",
            limit_page_length=0,
        )
    )

    unmatched_invoice_sle = [
        entry for entry in invoice_sle
        if entry.voucher_detail_no not in originals
    ]

    results = []

    for row_id in selected:

        row = originals[row_id]

        item = item_meta.get(row.item_code)

        direct_sle = invoice_sle_by_row.get(
            row_id, []
        )

        linked_deliveries = []
        ambiguous_deliveries = []

        for delivery in delivery_rows:

            direct_match = (
                delivery.get("si_detail") == row_id
                or (
                    row.get("dn_detail")
                    and delivery.name == row.dn_detail
                )
            )

            indirect_match = (
                (
                    row.get("so_detail")
                    and delivery.get("so_detail")
                    == row.so_detail
                )
                or (
                    delivery.item_code == row.item_code
                    and (
                        delivery.get("against_sales_invoice")
                        == invoice.name
                        or delivery.parent
                        == row.get("delivery_note")
                    )
                )
            )

            if direct_match:
                linked_deliveries.append(delivery)

            elif indirect_match:
                ambiguous_deliveries.append(delivery)

        linked_sle = []

        for delivery in linked_deliveries:
            linked_sle.extend(
                delivery_sle_by_row.get(
                    delivery.name, []
                )
            )

        invoice_out = sum(
            -flt(entry.actual_qty)
            for entry in direct_sle
            if flt(entry.actual_qty) < 0
        )

        delivery_out = sum(
            -flt(entry.actual_qty)
            for entry in linked_sle
            if flt(entry.actual_qty) < 0
        )

        billed_stock_qty = flt(row.stock_qty)

        if invoice_out > 0 and delivery_out > 0:
            movement = "BOTH_INVOICE_AND_DELIVERY"

        elif invoice_out > 0:
            movement = "INVOICE_STOCK_DEDUCTED"

        elif delivery_out > 0:
            movement = "DELIVERY_STOCK_DEDUCTED"

        else:
            movement = "NO_DIRECT_STOCK_DEDUCTION"

        flags = []

        if not item:
            flags.append("ITEM_MASTER_MISSING")

        elif not cint(item.is_stock_item):
            flags.append("NON_STOCK_ITEM")

        if row.item_code in bundle_codes:
            flags.append("PRODUCT_BUNDLE")

        if item and (
            cint(item.has_batch_no)
            or cint(item.has_serial_no)
        ):
            flags.append("BATCH_OR_SERIAL_ITEM")


        if ambiguous_deliveries:
            flags.append("AMBIGUOUS_DELIVERY_LINK")

        if linked_deliveries:
            flags.append("SUBMITTED_DELIVERY_EXISTS")

        if row.get("delivery_note") or row.get("dn_detail"):
            flags.append("INVOICE_DELIVERY_REFERENCE_EXISTS")

        if credit_notes:
            flags.append("EXISTING_CREDIT_NOTE")

        if delivery_returns:
            flags.append("EXISTING_DELIVERY_RETURN")

        if unmatched_invoice_sle:
            flags.append("UNMATCHED_INVOICE_LEDGER_ROWS")

        if any(
            entry.item_code != row.item_code
            for entry in direct_sle + linked_sle
        ):
            flags.append("LEDGER_ITEM_MISMATCH")

        if any(
            flt(entry.actual_qty) > 0
            for entry in direct_sle + linked_sle
        ):
            flags.append("POSITIVE_STOCK_MOVEMENT")

        if invoice_out > 0 and delivery_out > 0:
            flags.append("MULTIPLE_STOCK_DEDUCTION_PATHS")

        total_out = invoice_out + delivery_out

        if total_out > billed_stock_qty + 0.000001:
            flags.append("STOCK_DEDUCTION_EXCEEDS_INVOICE")

        if (
            invoice.docstatus == 1
            and cint(invoice.update_stock)
            and item
            and cint(item.is_stock_item)
            and not total_out
        ):
            flags.append("EXPECTED_STOCK_LEDGER_MISSING")

        if (
            invoice.docstatus == 0
            and total_out > 0
        ):
            flags.append("DRAFT_WITH_STOCK_MOVEMENT")

        if time_requires_review(invoice.company, invoice.get("custom_actual_delivery_time")):
            flags.append("ACTUAL_DELIVERY_TIME_RECORDED")

        results.append({
            "invoice_item_row": row_id,
            "item_code": row.item_code,
            "invoice_qty": flt(row.qty),
            "invoice_uom": row.uom,
            "stock_qty": billed_stock_qty,
            "stock_uom": row.stock_uom,
            "conversion_factor": flt(
                row.conversion_factor
            ),
            "invoice_warehouse": row.warehouse,
            "invoice_stock_deducted": invoice_out,
            "delivery_stock_deducted": delivery_out,
            "total_stock_deducted": total_out,
            "movement_state": movement,
            "invoice_ledger_entries": direct_sle,
            "delivery_ledger_entries": linked_sle,
            "linked_delivery_notes": sorted({
                entry.parent
                for entry in linked_deliveries
            }),
            "ambiguous_delivery_notes": sorted({
                entry.parent
                for entry in ambiguous_deliveries
            }),
            "review_flags": flags,
            "manual_review_required": bool(flags),

            # Ledger evidence cannot establish
            # whether physical dispatch occurred.
            "physical_dispatch_confirmed": False,

            # Detection must never authorise posting.
            "posting_authorised": False,
        })

    return {
        "sales_invoice": invoice.name,
        "company": invoice.company,
        "docstatus": cint(invoice.docstatus),
        "invoice_status": invoice.status,
        "update_stock": cint(invoice.update_stock),
        "is_pos": cint(invoice.is_pos),
        "currency": invoice.currency,
        "grand_total": flt(invoice.grand_total),
        "outstanding_amount": flt(
            invoice.outstanding_amount
        ),
        "actual_delivery_time": invoice.get(
            "custom_actual_delivery_time"
        ),
        "order_status": invoice.get(
            "custom_order_status"
        ),
        "smart_invoice_reference_present": bool(
            invoice.get("custom_smart_invoice_no")
        ),
        "credit_notes": credit_notes,
        "delivery_returns": delivery_returns,
        "items": results,
        "stock_posting_enabled": False,
        "financial_posting_enabled": False,
    }
