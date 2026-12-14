"""OFL replacement pilot. Keep normal Delivery Note submission with Stores."""
from decimal import Decimal
import json
import math

import frappe
from .delivery_time import time_requires_review
from frappe.utils import cint, flt


def require(ok, reason):
    if not ok:
        frappe.throw(reason)


def equal(a, b):
    return math.isfinite(flt(a)) and abs(flt(a) - flt(b)) < 0.000001


def remainder(invoice, request):
    from .selection import allocations, service_ids
    amounts = allocations(request, invoice)
    result = {}
    charges = service_ids(invoice)
    for line in invoice.items:
        if line.name in charges:
            continue
        qty = Decimal(str(line.qty)) - amounts.get(line.name, 0)
        require(qty >= 0, "Quantity exceeds the selected invoice line.")
        if qty:
            result[line.name] = float(qty)
    return result


def linked_notes(invoice, lock=False):
    conditions = []
    params = []
    for field, values in (
        ("against_sales_invoice", [invoice.name]),
        ("si_detail", [r.name for r in invoice.items]),
        ("against_sales_order", [r.get("sales_order") for r in invoice.items]),
        ("so_detail", [r.get("so_detail") for r in invoice.items]),
    ):
        keys = sorted(set(filter(None, values)))
        if keys:
            conditions.append(field + " IN (" + ",".join(["%s"] * len(keys)) + ")")
            params.extend(keys)
    sql = ("SELECT parent FROM `tabDelivery Note Item` WHERE docstatus != 2 AND ("
           + " OR ".join(conditions) + ") ORDER BY parent, name")
    return {r[0] for r in frappe.db.sql(sql + (" FOR UPDATE" if lock else ""), tuple(params))}


def verify_order(invoice, delivered=None, lock=False):
    """Accept only a fully billed, one-invoice order with a unique line mapping."""
    linked = [r for r in invoice.items if r.get("sales_order") or r.get("so_detail")]
    if not linked:
        return
    orders = {r.get("sales_order") for r in linked}
    require(invoice.company == "Okavango Foods Limited" and len(orders) == 1 and all(orders),
            "Multiple or incomplete sales order links require review.")
    order = frappe.get_doc("Sales Order", next(iter(orders)), for_update=lock)
    require(order.docstatus == 1 and order.company == invoice.company
            and order.customer == invoice.customer and order.status == "Completed"
            and cint(order.skip_delivery_note) and equal(order.per_billed, 100),
            "Check the submitted, fully billed Sales Order and Skip Delivery Note setting.")
    require(delivered or equal(order.per_delivered, 0), "Order delivery already recorded.")
    source = {r.name: r for r in order.items}
    require(len(source) == len(linked) and set(source) == {r.get("so_detail") for r in linked},
            "Split, duplicate or missing Sales Order rows require review.")
    for r in linked:
        o = source[r.so_detail]
        require(o.item_code == r.item_code and o.warehouse == r.warehouse
                and o.uom == r.uom and equal(o.qty, r.qty)
                and equal(o.stock_qty, r.stock_qty) and not cint(o.get("delivered_by_supplier")),
                "Sales Order item, warehouse or quantity differs from invoice.")
        expected = (delivered or {}).get(r.name, 0)
        require(equal(o.delivered_qty, expected) or
                (delivered and equal(o.delivered_qty, 0) and cint(order.skip_delivery_note)),
                "Sales Order delivered quantity requires review.")
    suffix = " FOR UPDATE" if lock else ""
    keys = sorted(source)
    marks = ",".join(["%s"] * len(keys))
    other = frappe.db.sql(
        "SELECT name FROM `tabSales Invoice Item` WHERE docstatus != 2 AND parent != %s "
        "AND (sales_order = %s OR so_detail IN (" + marks + ")) LIMIT 1" + suffix,
        (invoice.name, order.name, *keys))
    require(not other, "Another invoice references this Sales Order.")
    reservations = frappe.db.sql(
        "SELECT name FROM `tabStock Reservation Entry` WHERE docstatus != 2 "
        "AND voucher_no IN (%s,%s) LIMIT 1" + suffix, (order.name, invoice.name))
    require(not reservations, "Review the existing stock reservation with Stores.")


def check_open(invoice, lock=False):
    verify_order(invoice, lock=lock)
    names = linked_notes(invoice, lock)
    if names:
        from .history import draft_exception
        require(not cint(invoice.update_stock) and draft_exception(invoice, names, lock),
                "A draft or submitted Delivery Note requires review.")
    require(all(not r.get("delivery_note") and not r.get("dn_detail")
                and not cint(r.get("delivered_by_supplier"))
                and equal(r.get("delivered_qty"), 0) for r in invoice.items),
            "Delivery activity already exists on an invoice row.")


def validate_rows(note, invoice, expected):
    require(not cint(invoice.update_stock) and invoice.docstatus == 1
            and not cint(invoice.is_return) and not cint(note.is_return)
            and note.company == invoice.company and note.customer == invoice.customer
            and not note.get("packed_items") and not note.get("return_against")
            and not note.get("is_subcontracted") and not note.get("amended_from")
            and not time_requires_review(invoice.company, invoice.custom_actual_delivery_time)
            and invoice.custom_order_status in ("Ordered", "Delayed", "Ready"),
            "Delivery Note identity or dispatch state requires review.")
    lines = {r.name: r for r in invoice.items}
    require(expected and len(note.items) == len(expected)
            and {r.get("si_detail") for r in note.items} == set(expected),
            "Delivery Note must contain exactly the remaining original lines.")
    for row in note.items:
        original = lines[row.si_detail]
        qty = expected[row.si_detail]
        require(row.against_sales_invoice == invoice.name
                and (row.get("against_sales_order") or "") == (original.get("sales_order") or "")
                and (row.get("so_detail") or "") == (original.get("so_detail") or "")
                and row.item_code == original.item_code and row.warehouse == original.warehouse
                and row.uom == original.uom and row.stock_uom == original.stock_uom
                and flt(row.qty) == qty and qty > 0
                and equal(row.conversion_factor, original.conversion_factor)
                and equal(row.stock_qty, qty * flt(original.conversion_factor))
                and not row.get("target_warehouse") and not row.get("batch_no")
                and not row.get("serial_no") and not row.get("serial_and_batch_bundle"),
                "Delivery Note lines must match the approved remaining quantities and warehouses.")


def prepare_draft(invoice, request):
    expected = remainder(invoice, request)
    if not expected:
        return None
    from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_delivery_note
    note = make_delivery_note(invoice.name)
    note.check_permission("create")
    note.check_permission("submit")
    from .selection import service_ids
    ids = {line.name for line in invoice.items}
    mapped = {line.si_detail for line in note.items}
    require(ids - service_ids(invoice) <= mapped <= ids and len(note.items) == len(mapped),
            "Incomplete mapped Delivery Note.")
    for line in list(note.items):
        if line.si_detail not in expected:
            note.remove(line)
            continue
        line.qty = expected[line.si_detail]
        line.stock_qty = line.qty * flt(line.conversion_factor)
        line.amount = line.qty * flt(line.rate)
        line.base_amount = line.qty * flt(line.base_rate)
    for index, line in enumerate(note.items, 1):
        line.idx = index
    note.run_method("calculate_taxes_and_totals")
    note.remarks = f"Remaining original goods for replacement {request.name}. Substitute issued separately."
    validate_rows(note, invoice, expected)
    previous = frappe.flags.get("replacement_remaining_draft")
    frappe.flags.replacement_remaining_draft = note
    try:
        note.insert()
    finally:
        frappe.flags.replacement_remaining_draft = previous
    validate_rows(note, invoice, expected)
    require(note.docstatus == 0, "Stores must submit the remaining Delivery Note separately.")
    require(linked_notes(invoice, True) == {note.name}, "Conflicting draft Delivery Note.")
    return note.name


def verify_ledger(note):
    from .movement import ledger_entries
    rows = {row.name: row for row in note.items}
    totals = {key: 0.0 for key in rows}
    for entry in ledger_entries("Delivery Note", [note.name]):
        line = rows.get(entry.voucher_detail_no)
        require(line and entry.voucher_no == note.name and entry.item_code == line.item_code
                and entry.warehouse == line.warehouse and flt(entry.actual_qty) < 0
                and flt(entry.stock_value_difference) <= 0, "Unexpected Delivery Note ledger movement.")
        totals[line.name] -= flt(entry.actual_qty)
    require(all(equal(totals[key], line.stock_qty) and totals[key] > 0
                for key, line in rows.items()), "Delivery Note stock deductions do not match.")


def recorded_note(request):
    data = json.loads(request.stock_posting_evidence or "{}")
    return data.get("remaining_delivery_note")


def verify_residual(invoice, request):
    """Only this exact submitted note may be excluded from the original route check."""
    if cint(invoice.update_stock):
        return None
    from .history import combined
    prior = getattr(request, "_prior_flexible", [])
    expected = remainder(invoice, combined(prior + [request]))
    name = recorded_note(request)
    if not expected:
        require(not name, "Unexpected remaining Delivery Note.")
        check_open(invoice)
        return None
    require(name, "Missing remaining Delivery Note. Refer to Stores.")
    note = frappe.get_doc("Delivery Note", name, for_update=True)
    require(note.docstatus == 1, "Stores must submit the remaining Delivery Note first.")
    require(linked_notes(invoice, True) == {name}, "Unexpected linked Delivery Note.")
    require(not frappe.db.exists("Delivery Note", {"return_against": name, "docstatus": ["!=", 2]}),
            "Delivery Note return requires review.")
    validate_rows(note, invoice, expected)
    verify_order(invoice, delivered=expected, lock=True)
    verify_ledger(note)
    return name


def guard_note(doc, method, active):
    from . import api, submission
    require(bool(active) and method in ("before_save", "before_submit", "on_submit"),
            "This Delivery Note is tied to a replacement. Refer to Stores.")
    item = active[0]
    invoice = frappe.get_doc("Sales Invoice", item.sales_invoice, for_update=True)
    from . import history
    if len(active) > 1:
        docs = history.active(invoice, lock=True)
        history.validate(invoice, docs)
        require({d.name for d in docs} == {a.name for a in active}, "Replacement list changed.")
        request = docs[-1]
    else:
        request = frappe.get_doc(api.DOCTYPE, item.name, for_update=True)
        docs = [request]
    submission.require_store_company(invoice.company)
    invoice.check_permission("read")
    request.check_permission("read")
    require(api.feature_enabled(invoice.company) and request.docstatus == 0
            and request.company == invoice.company and request.customer == invoice.customer
            and request.sales_invoice == invoice.name and request.replacement_status == "Completed"
            and request.fulfilment_status == "Not Released"
            and request.stock_correction_route == "Replacement Issue Only"
            and request.confirmed_by != frappe.session.user
            and request.stock_entry and recorded_note(request) == doc.name,
            "Only the authorised remaining Delivery Note can be submitted by independent Stores staff.")
    require(frappe.db.exists("Stock Entry", {"name": request.stock_entry, "docstatus": 1,
            "custom_okavango_replacement_request": request.name, "sales_invoice_no": invoice.name}),
            "The linked replacement issue must be submitted first.")
    expected = remainder(invoice, history.combined(docs))
    validate_rows(doc, invoice, expected)
    require(linked_notes(invoice, True) == {doc.name}, "Another Delivery Note requires review.")
    verify_order(invoice, delivered=expected if method == "on_submit" else None, lock=True)
    if method == "on_submit":
        verify_ledger(doc)
