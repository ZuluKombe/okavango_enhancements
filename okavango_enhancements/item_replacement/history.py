"""Serial follow-ups on the same submitted invoice. The invoice lock protects writes."""
from types import SimpleNamespace
import json
import frappe
from . import selection
from .submission import require


def active(invoice, lock=False):
    names = frappe.db.sql("""
        SELECT name FROM `tabOkavango Item Replacement`
        WHERE sales_invoice=%s AND docstatus!=2
          AND replacement_status NOT IN ('Rejected','Cancelled')
        ORDER BY creation, name
    """ + (" FOR UPDATE" if lock else ""), (invoice.name,))
    return [frappe.get_doc("Okavango Item Replacement", key[0], for_update=lock) for key in names]


def combined(docs):
    return SimpleNamespace(items=[r for d in docs for r in d.items])


def references(docs):
    return {v for d in docs for v in (d.stock_entry, d.original_stock_restoration) if v}


def validate(invoice, docs):
    seen = []
    for d in docs:
        require(d.company == invoice.company and d.customer == invoice.customer
                and d.sales_invoice == invoice.name and d.docstatus == 0
                and d.replacement_status == "Completed" and d.stock_entry
                and d.fulfilment_status == "Not Released" and not d.fulfilment_manifest
                and not d.fulfilment_released_by and not d.fulfilment_handover_by
                and d.financial_status == "Not Assessed" and not d.credit_note
                and not d.replacement_invoice and not d.reconciliation_journal
                and d.confirmed_by and d.confirmed_by != d.completed_by
                and d.completed_by == d.physically_verified_by and d.physical_verification_complete,
                "Finish the pending request first. Released or financially adjusted orders require review.")
        data = json.loads(d.stock_posting_evidence or "{}")
        require(data.get("version") == 4 and data.get("prior") == seen,
                "Earlier replacement is outside this V4 sequence. Refer to Stores.")
        seen.append(d.name)
    if docs:
        selection.allocations(combined(docs), invoice)


def before(invoice, request, lock=False):
    docs = active(invoice, lock)
    require(docs and docs[-1].name == request.name, "Use the latest replacement for this invoice.")
    validate(invoice, docs[:-1])
    selection.allocations(combined(docs[:-1]+[request]), invoice)
    return docs[:-1]


def draft_exception(invoice, names, lock):
    """Only the exact, untouched residual draft of a prior completed V4 request qualifies."""
    from . import order_delivery as od
    docs = active(invoice, lock)
    if docs and docs[-1].replacement_status == "Pending Stores":
        docs = docs[:-1]
    if not docs:
        return False
    validate(invoice, docs)
    name = od.recorded_note(docs[-1])
    if names != {name}:
        return False
    note = frappe.get_doc("Delivery Note", name, for_update=lock)
    require(note.docstatus == 0, "Delivery already submitted. Use the returns process.")
    od.validate_rows(note, invoice, od.remainder(invoice, combined(docs)))
    return True


def revise(invoice, docs, request):
    from . import order_delivery as od
    name = od.recorded_note(docs[-1])
    note = frappe.get_doc("Delivery Note", name, for_update=True)
    note.check_permission("write")
    note.check_permission("submit")
    require(note.docstatus == 0 and od.linked_notes(invoice, True) == {name},
            "Original draft Delivery Note changed.")
    od.validate_rows(note, invoice, od.remainder(invoice, combined(docs)))
    remaining = od.remainder(invoice, combined(docs + [request]))
    require(remaining, "A follow-up cannot empty an existing Delivery Note. Refer to Stores.")
    for line in list(note.items):
        if line.si_detail not in remaining:
            note.remove(line)
        else:
            line.qty = remaining[line.si_detail]
            line.stock_qty = line.qty * line.conversion_factor
            line.amount = line.qty * line.rate
            line.base_amount = line.qty * line.base_rate
    for i, line in enumerate(note.items, 1):
        line.idx = i
    note.run_method("calculate_taxes_and_totals")
    od.validate_rows(note, invoice, remaining)
    previous = frappe.flags.get("replacement_remaining_draft")
    frappe.flags.replacement_remaining_draft = note
    try:
        note.save()
    finally:
        frappe.flags.replacement_remaining_draft = previous
    note.reload()
    od.validate_rows(note, invoice, remaining)
    return note.name
