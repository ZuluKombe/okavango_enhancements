import frappe

from frappe.utils import cint, flt, today, nowtime, now_datetime

from . import api, planner, submission, automatic_draft, atomic_stock


def complete_replacement(request_name):

    # Internal service only.
    # Not exposed as a public API yet.

    submission.require(
        planner.POSTING_READY,
        "Controlled replacement posting is not enabled."
    )

    with atomic_stock.posting_transaction():

        result = submission.preflight(request_name)

        submission.require_stock_clear(result)

        request = frappe.get_doc(
            api.DOCTYPE,
            request_name,
            for_update=True
        )

        invoice = frappe.get_doc(
            "Sales Invoice",
            request.sales_invoice,
            for_update=True
        )

        entry = frappe.get_doc(
            "Stock Entry",
            result["stock_entry"],
            for_update=True
        )

        submission.require(
            request.physically_verified_by
                == frappe.session.user,
            "The Stores verifier must complete this action."
        )

        submission.require(
            request.financial_status == "Not Assessed",
            "Unexpected replacement financial status."
        )

        # Initial controlled route:
        # Single-item, full-quantity replacements only.

        submission.require(
            len(invoice.items) == 1
            and len(request.items) == 1,
            "Multi-item replacement requires further review."
        )

        submission.require(
            flt(request.items[0].qty_to_replace)
                == flt(invoice.items[0].qty),
            "Partial replacement requires further review."
        )

        submission.require(
            not cint(invoice.update_stock)
            and not invoice.get("loyalty_program")
            and not invoice.get("custom_smart_invoice_no"),
            "Original invoice requires a separate correction route."
        )

        # Additional stock commitments must be clear.

        meta = frappe.get_meta("Bin")

        commitment_fields = [
            field for field in [
                "reserved_qty_for_production",
                "reserved_qty_for_sub_contract",
                "reserved_qty_for_production_plan",
                "reserved_stock"
            ]
            if meta.has_field(field)
        ]

        for position in result["stock_positions"]:

            if not commitment_fields:
                continue

            commitments = frappe.db.get_value(
                "Bin",
                {
                    "item_code": position["item_code"],
                    "warehouse": position["warehouse"]
                },
                commitment_fields,
                as_dict=True
            ) or {}

            submission.require(
                not any(
                    flt(commitments.get(field)) > 0
                    for field in commitment_fields
                ),
                "Additional stock commitments require review."
            )

        entry.flags.ignore_permissions = False

        entry.check_permission("write")
        entry.check_permission("submit")

        entry.posting_date = today()
        entry.posting_time = nowtime()

        context = frappe._dict({
            "entry": entry,
            "request": request.name,
            "user": frappe.session.user
        })

        previous = frappe.flags.get(
            "okavango_managed_submit_context"
        )

        frappe.flags.okavango_managed_submit_context = context

        try:
            entry.submit()
        finally:
            frappe.flags.okavango_managed_submit_context = previous

        entry.reload()

        submission.require(
            entry.docstatus == 1,
            "Replacement Stock Entry was not submitted."
        )

        # Complete stock processing only.
        # Preserve the original customer bill and legacy status.

        frappe.db.set_value(
            api.DOCTYPE,
            request.name,
            {
                "replacement_status": "Completed",
                "completed_by": frappe.session.user,
                "completed_on": now_datetime(),
            }
        )

        return {
            "request": request.name,
            "stock_entry": entry.name,
            "stock_entry_docstatus": entry.docstatus,
            "replacement_status": "Completed",
            "financial_status": "Not Assessed",
            "fulfilment_hold_released": False,
            "customer_receipt_modified": False
        }
