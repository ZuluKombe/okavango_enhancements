import json

from contextlib import contextmanager

import frappe

from frappe.utils import cint, flt, today, nowtime, now_datetime

from . import (
    api, planner, stock_correction,
    submission, combined_preflight,
    atomic_stock, permissions as security
)

require = submission.require

CONTEXT = "okavango_combined_posting_context"


def ready(company):

    return (
        api.DRAFT_FLOW_READY
        and planner.POSTING_READY
        and stock_correction.CORRECTION_READY
        and api.feature_enabled(company)
    )


@contextmanager
def entry_context(entry, prepared, phase):

    previous = frappe.flags.get(CONTEXT)

    require(
        not previous,
        "Nested stock posting is not permitted."
    )

    frappe.flags[CONTEXT] = frappe._dict({
        "entry": entry,
        "prepared": prepared,
        "phase": phase,
        "user": frappe.session.user
    })

    try:

        yield

    finally:

        frappe.flags[CONTEXT] = previous


def matching_context(doc, phase):

    context = frappe.flags.get(CONTEXT)

    if (
        not context
        or context.get("entry") is not doc
        or context.get("phase") != phase
        or context.get("user") != frappe.session.user
        or not ready(doc.company)
    ):

        return None

    prepared = context.prepared

    if (
        doc.company != prepared["company"]
        or doc.sales_invoice_no != prepared["invoice"]
    ):

        return None

    return context


def receipt_permission(doc, user, permission_type):

    # Existing company and reverse-link restrictions
    # must already have passed before this is called.

    if (
        user != frappe.session.user
        or permission_type not in ("write", "submit")
    ):

        return False

    context = matching_context(doc, "submit")

    return bool(
        context
        and context.prepared["receipt"] is doc
        and doc.get(security.RESTORATION_LINK)
            == context.prepared["request"]
    )


def verify_receipt(doc, prepared):

    if "receipt_rows" in prepared:
        from .flexible import verify_receipt_rows
        return verify_receipt_rows(doc, prepared["receipt_rows"])
    plan = prepared["restoration_plan"]
    accounting = prepared["original_accounting"]

    require(
        doc.stock_entry_type == "Material Receipt"
        and doc.purpose == "Material Receipt"
        and len(doc.items) == 1,
        "Invalid restoration document."
    )

    row = doc.items[0]

    require(
        row.item_code == plan["original_item"]
        and row.t_warehouse == plan["warehouse"]
        and not row.s_warehouse
        and flt(row.qty) == flt(plan["restore_qty"])
        and row.uom == plan["stock_uom"]
        and row.stock_uom == plan["stock_uom"]
        and flt(row.conversion_factor) == 1
        and flt(row.transfer_qty) == flt(plan["restore_qty"]),
        "Restoration quantity or warehouse changed."
    )

    require(
        row.expense_account == accounting["expense_account"]
        and row.cost_center == accounting["cost_center"]
        and cint(row.set_basic_rate_manually)
        and abs(
            flt(row.basic_rate)
            - flt(plan["historical_unit_cost"])
        ) < 0.000001,
        "Restoration valuation or accounting changed."
    )

    require(
        not doc.get("additional_costs")
        and not flt(doc.get("total_additional_costs")),
        "Unexpected additional restoration costs."
    )


def allow_managed_event(doc, method):

    context = frappe.flags.get(CONTEXT)

    if not context or context.get("entry") is not doc:

        return False

    phase = context.get("phase")

    if phase == "insert":

        if (
            method not in ("before_insert", "validate")
            or not doc.is_new()
            or doc.docstatus != 0
        ):
            return False

    elif phase == "submit":

        if (
            method not in ("validate", "before_submit")
            or doc.is_new()
            or doc.docstatus != 1
        ):
            return False

    else:

        return False

    if not matching_context(doc, phase):

        return False

    prepared = context.prepared

    request = frappe.get_doc(
        api.DOCTYPE, prepared["request"]
    )

    submission.require_store_company(doc.company)

    require(
        request.company == doc.company
        and request.sales_invoice == doc.sales_invoice_no
        and request.replacement_status == "Pending Stores"
        and request.docstatus == 0
        and cint(request.physical_verification_complete)
        and request.physically_verified_by == frappe.session.user
        and request.confirmed_by != frappe.session.user,
        "Invalid controlled stock posting context."
    )

    if prepared["receipt"] is doc:

        link = security.RESTORATION_LINK
        reverse = "original_stock_restoration"

        require(
            not doc.get(security.STOCK_LINK),
            "Conflicting Stock Entry references."
        )

        verify_receipt(doc, prepared)

    elif prepared["issue"] is doc:

        link = security.STOCK_LINK
        reverse = "stock_entry"

        require(
            doc.stock_entry_type == "Replacements"
            and doc.purpose == "Material Issue"
            and not doc.get(security.RESTORATION_LINK)
            and not doc.get("additional_costs"),
            "Invalid replacement Stock Entry."
        )

        submission.verify_entry_items(
            request,
            doc,
            prepared["replacement_expense_account"],
            prepared["replacement_cost_center"]
        )

    else:

        return False

    require(
        doc.get(link) == request.name,
        "Replacement reference changed."
    )

    if phase == "insert":

        require(
            not request.get(reverse),
            "Existing Stock Entry reference."
        )

    else:

        require(
            request.get(reverse) == doc.name
            and frappe.db.get_value(
                "Stock Entry", doc.name, link
            ) == request.name,
            "Stock Entry reverse reference mismatch."
        )

    return True


def ledger(dt, voucher_type, name):

    return frappe.get_all(
        dt,
        filters={
            "voucher_type": voucher_type,
            "voucher_no": name
        },
        fields=["*"],
        order_by="name",
        limit_page_length=0
    )


def invoice_snapshot(name):

    return {
        "invoice": frappe.get_doc(
            "Sales Invoice", name
        ).as_dict(),
        "gl": ledger("GL Entry", "Sales Invoice", name),
        "sle": ledger(
            "Stock Ledger Entry", "Sales Invoice", name
        ),
        "ple": ledger(
            "Payment Ledger Entry", "Sales Invoice", name
        )
    }


def _verify_posting_base(
    entry, item, warehouse, qty,
    debit_account, credit_account, center
):

    require(
        entry.docstatus == 1,
        "Stock Entry was not submitted."
    )

    sle = ledger(
        "Stock Ledger Entry", "Stock Entry", entry.name
    )

    require(
        bool(sle) and all(
            row.item_code == item
            and row.warehouse == warehouse
            and not cint(row.is_cancelled)
            for row in sle
        ),
        "Unexpected Stock Ledger movement."
    )

    require(
        abs(
            sum(flt(row.actual_qty) for row in sle) - qty
        ) < 0.000001,
        "Posted stock quantity does not match."
    )

    value = abs(sum(
        flt(row.stock_value_difference)
        for row in sle
    ))

    gl = ledger("GL Entry", "Stock Entry", entry.name)

    require(
        value > 0
        and bool(gl)
        and all(
            row.company == entry.company
            and not cint(row.is_cancelled)
            for row in gl
        ),
        "Stock accounting evidence is invalid."
    )

    require(
        {row.account for row in gl if flt(row.debit) > 0}
            == {debit_account}
        and
        {row.account for row in gl if flt(row.credit) > 0}
            == {credit_account},
        "Unexpected inventory accounting accounts."
    )

    require(
        abs(sum(flt(row.debit) for row in gl) - value) < 0.005
        and abs(sum(flt(row.credit) for row in gl) - value) < 0.005,
        "Stock Ledger and General Ledger values differ."
    )

    expense_rows = [
        row for row in gl
        if frappe.db.get_value(
            "Account", row.account, "root_type"
        ) == "Expense"
    ]

    require(
        bool(expense_rows)
        and all(row.cost_center == center for row in expense_rows),
        "Stock expense cost center mismatch."
    )

    return {
        "value": value,
        "stock_ledger_entries": [row.name for row in sle],
        "gl_entries": [row.name for row in gl]
    }


def insert_and_submit(doc, prepared, reverse, link):

    # Check ordinary creation permissions first.
    # The narrowly scoped internal insertion is needed
    # because the reverse reference cannot exist until
    # the Stock Entry receives its permanent name.

    reference = doc.get(link)

    doc.set(link, None)

    try:

        doc.check_permission("create")

    finally:

        doc.set(link, reference)

    doc.posting_date = today()
    doc.posting_time = nowtime()

    with entry_context(doc, prepared, "insert"):

        doc.insert(ignore_permissions=True)

    doc.flags.ignore_permissions = False

    require(
        doc.docstatus == 0,
        "Unexpected Stock Entry status."
    )

    frappe.db.set_value(
        api.DOCTYPE,
        prepared["request"],
        reverse,
        doc.name
    )

    with entry_context(doc, prepared, "submit"):

        doc.check_permission("write")
        doc.check_permission("submit")

        doc.submit()

    doc.reload()

    require(doc.docstatus == 1, "Stock submission failed.")

    return doc


def complete_stock_correction(request_name):

    # Internal service. Not whitelisted.
    # Never commits independently.

    require(
        api.DRAFT_FLOW_READY
        and planner.POSTING_READY
        and stock_correction.CORRECTION_READY,
        "Combined stock posting is disabled."
    )

    with atomic_stock.posting_transaction():

        prepared = combined_preflight.prepare_pair(
            request_name
        )

        require(
            ready(prepared["company"]),
            "Company stock correction is disabled."
        )

        receipt = prepared["receipt"]
        issue = prepared["issue"]

        plan = prepared["restoration_plan"]
        accounting = prepared["original_accounting"]

        # First release: same warehouse and no custom
        # accounting dimensions or project allocation.

        require(
            receipt.items[0].t_warehouse
                == issue.items[0].s_warehouse,
            "Cross-warehouse restoration requires review."
        )

        require(
            not frappe.db.count("Accounting Dimension"),
            "Custom accounting dimensions require review."
        )

        original = invoice_snapshot(prepared["invoice"])

        require(
            not original["invoice"].get("project")
            and not any(
                row.get("project")
                for row in original["invoice"]["items"]
            ),
            "Project accounting requires review."
        )

        receipt = insert_and_submit(
            receipt,
            prepared,
            "original_stock_restoration",
            security.RESTORATION_LINK
        )

        restored = verify_posting(
            receipt,
            receipt.items[0].item_code,
            receipt.items[0].t_warehouse,
            flt(receipt.items[0].qty),
            accounting["inventory_account"],
            accounting["expense_account"],
            accounting["cost_center"]
        )

        require(
            abs(
                restored["value"]
                - plan["historical_stock_value"]
            ) < 0.005,
            "Restored historical valuation does not match."
        )

        issue = insert_and_submit(
            issue,
            prepared,
            "stock_entry",
            security.STOCK_LINK
        )

        issued = verify_posting(
            issue,
            issue.items[0].item_code,
            issue.items[0].s_warehouse,
            -flt(issue.items[0].qty),
            prepared["replacement_expense_account"],
            accounting["inventory_account"],
            prepared["replacement_cost_center"]
        )

        require(
            invoice_snapshot(prepared["invoice"]) == original,
            "Original invoice or ledger changed."
        )

        completed_on = now_datetime()

        values = {
            "replacement_status": "Completed",
            "completed_by": frappe.session.user,
            "completed_on": completed_on,
            "stock_correction_route":
                "Restore Original and Issue Replacement",
            "original_stock_restored_qty":
                plan["restore_qty"],
            "original_stock_restored_uom":
                plan["stock_uom"],
            "stock_accounting_currency": "ZMW",
            "original_stock_restored_value":
                restored["value"],
            "replacement_stock_issued_value":
                issued["value"],
            "net_stock_expense_change": flt(
                issued["value"] - restored["value"], 2
            ),
            "stock_posting_evidence": json.dumps({
                "restoration": restored,
                "replacement": issued,
                "original_accounting": accounting,
                "completed_by": frappe.session.user,
                "completed_on": str(completed_on)
            }, default=str)
        }

        frappe.db.set_value(
            api.DOCTYPE,
            request_name,
            values
        )

        # Do not alter financial_status or release fulfilment.
        # Operational stock completion is not fiscal clearance.

        return {
            "request": request_name,
            "original_stock_restoration": receipt.name,
            "stock_entry": issue.name,
            "replacement_status": "Completed",
            "net_stock_expense_change":
                values["net_stock_expense_change"],
            "invoice_modified": False,
            "customer_receipt_modified": False,
            "fulfilment_hold_released": False
        }


def verify_posting(entry, item, warehouse, qty, debit_account, credit_account, center):

    from . import posting_integrity

    evidence = _verify_posting_base(entry, item, warehouse, qty, debit_account, credit_account, center)

    posting_integrity.verify_signed(
        entry,
        qty,
        debit_account,
        credit_account,
        evidence,
        ledger
    )

    return evidence
