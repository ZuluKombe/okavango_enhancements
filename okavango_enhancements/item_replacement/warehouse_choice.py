"""Stores owns the replacement source. No warehouse is inferred from Item defaults."""
import math
import frappe
from frappe.utils import cint, flt


def require(ok, message):
    if not ok:
        frappe.throw(message)


def available(bin_row):
    if not bin_row:
        return 0
    actual, reserved, rate, value = (
        flt(bin_row.get(field)) for field in
        ("actual_qty", "reserved_qty", "valuation_rate", "stock_value")
    )
    if not all(math.isfinite(x) for x in (actual, reserved, rate, value)):
        return 0
    if rate <= 0 or value <= 0:
        return 0
    # V4.3: ordinary sales reservations are advisory.
    return max(0, actual)


def check_candidate(item, qty, invoice, original, allocated=None):
    # No stock levels or warehouse identities returned to Customer Care.
    # Restoration retains the existing same-warehouse accounting control.
    only = original.warehouse if cint(invoice.update_stock) else None
    bins = frappe.db.sql("""
        SELECT b.warehouse, b.actual_qty, b.reserved_qty, b.valuation_rate, b.stock_value
          FROM `tabBin` b JOIN `tabWarehouse` w ON w.name=b.warehouse
         WHERE w.company=%s AND w.disabled=0 AND w.is_group=0 AND b.item_code=%s
           AND (%s IS NULL OR b.warehouse=%s) ORDER BY b.warehouse
    """, (invoice.company, item.name, only, only), as_dict=True)
    choices = [b["warehouse"] for b in bins
               if available(b) >= qty + (allocated or {}).get((item.name, b["warehouse"]), 0)]
    if not choices and allocated is not None:
        return None
    require(choices, "No eligible warehouse has sufficient actual replacement stock.")
    return original.warehouse if original.warehouse in choices else choices[0]


def check_choice(doc, row, lock=False):
    from .stores import validate_warehouse
    name = row.replacement_warehouse
    require(name, "Stores must select the replacement warehouse.")
    validate_warehouse(name, doc.company)
    require(not cint(doc.invoice_update_stock) or name == row.original_warehouse,
            "For a restoration, choose the original warehouse.")
    bins = frappe.db.sql("""
        SELECT actual_qty, reserved_qty, valuation_rate, stock_value
        FROM `tabBin` WHERE item_code=%s AND warehouse=%s
    """ + (" FOR UPDATE" if lock else ""), (row.replacement_item, name), as_dict=True)
    qty = flt(row.replacement_qty)
    require(len(bins) == 1 and math.isfinite(qty) and qty > 0 and available(bins[0]) >= qty,
            "Insufficient actual, valued stock in the selected warehouse. Choose another eligible warehouse.")
    return available(bins[0])


def verify_line(entry, row, account, center, index=0, count=1):
    require(len(entry.items) == count and not entry.get("additional_costs")
            and not entry.get("to_warehouse") and account and center,
            "Unexpected draft structure or missing accounting settings.")
    line = entry.items[index]
    require(line.item_code == row.replacement_item and not line.t_warehouse
            and line.uom == line.stock_uom == row.replacement_uom
            and flt(line.conversion_factor) == 1
            and flt(line.qty) == flt(line.transfer_qty) == flt(row.replacement_qty)
            and line.expense_account == account and line.cost_center == center
            and not cint(line.get("set_basic_rate_manually"))
            and not cint(line.get("allow_zero_valuation_rate")),
            "Draft item, quantity or accounting details require review.")
    return line


def controlled_save(doc, key):
    previous = frappe.flags.get(key)
    setattr(frappe.flags, key, doc)
    try:
        doc.save()
    finally:
        setattr(frappe.flags, key, previous)


@frappe.whitelist(methods=["POST"])
def save_source(entry_name, warehouse=None, expected_modified=None, sources=None):
    from frappe.utils import get_datetime
    from . import api, atomic_stock, automatic_draft, submission, withdrawal
    from .order_delivery import check_open
    require(all(isinstance(v, str) and v.strip() for v in
                (entry_name, expected_modified)), "Reload and select a source warehouse.")
    with atomic_stock.posting_transaction():
        initial = frappe.get_doc("Stock Entry", entry_name)
        initial.check_permission("write")
        submission.require_store_company(initial.company)
        link = initial.get(automatic_draft.LINK_FIELD)
        require(link and initial.sales_invoice_no, "Missing replacement or invoice link. Review the saved draft.")
        invoice = frappe.get_doc("Sales Invoice", initial.sales_invoice_no, for_update=True)
        invoice.check_permission("read")
        request = frappe.get_doc(api.DOCTYPE, link, for_update=True)
        request.check_permission("read")
        request.check_permission("write")
        require(request.company == initial.company == invoice.company
                and request.customer == invoice.customer and request.sales_invoice == invoice.name
                and invoice.docstatus == 1 and not cint(invoice.is_return)
                and not cint(invoice.update_stock) and not cint(request.invoice_update_stock)
                and request.stock_entry == entry_name and request.docstatus == 0
                and request.replacement_status == "Pending Stores" and bool(request.items)
                and cint(request.customer_confirmed) and request.confirmed_by
                and request.confirmed_by != frappe.session.user
                and not cint(request.physical_verification_complete)
                and api.DRAFT_FLOW_READY and api.feature_enabled(request.company),
                "An independent Stores user and an unverified pending issue are required.")
        check_open(invoice, lock=True)
        entry = withdrawal.get_linked_draft(request)
        entry.check_permission("write")
        require(get_datetime(expected_modified) == get_datetime(entry.modified),
                "Stock Entry changed. Reload and try again.")
        if isinstance(sources, str):
            sources = frappe.parse_json(sources)
        if sources is None and len(request.items) == 1:
            sources = [warehouse]
        count = len(request.items)
        require(isinstance(sources, list) and len(sources) == count
                and all(isinstance(s, str) and s.strip() for s in sources),
                "Choose one source per original draft row.")
        settings = frappe.get_cached_doc(api.SETTINGS)
        account, center = [settings.get(k) for k in automatic_draft.ACCOUNTING_FIELDS[request.company]]
        changed = False
        totals = {}
        for i in sorted(range(count), key=lambda n: (request.items[n].replacement_item, sources[n])):
            row = request.items[i]
            line = verify_line(entry, row, account, center, i, count)
            warehouse = sources[i]
            row.replacement_warehouse = warehouse
            key = row.replacement_item, warehouse
            totals[key] = totals.get(key, 0) + flt(row.replacement_qty)
            require(check_choice(request, row, lock=True) >= totals[key],
                    "Insufficient stock for the combined quantity in this warehouse.")
            if line.s_warehouse != warehouse:
                changed = True
                line.s_warehouse = warehouse
                line.basic_rate = line.valuation_rate = line.basic_amount = line.amount = 0
                line.actual_qty = 0
            row.verified_qty = 0
            row.dispatch_state = row.original_physical_stock_state = "UNKNOWN"
            row.physical_verification_evidence = ""
        if changed:
            if entry.get("from_warehouse"):
                entry.from_warehouse = sources[0] if len(set(sources)) == 1 else None
            controlled_save(entry, "okavango_source_entry")
        saved = withdrawal.get_linked_draft(request)
        for i, row in enumerate(request.items):
            line = verify_line(saved, row, account, center, i, count)
            require(line.s_warehouse == sources[i] and flt(line.valuation_rate) > 0,
                    "Source warehouse or recalculated valuation requires review.")
        controlled_save(request, "okavango_source_request")
        request.reload()
        require([r.replacement_warehouse for r in request.items] == sources
                and not cint(request.physical_verification_complete), "Warehouse sync failed.")
        return request.name
