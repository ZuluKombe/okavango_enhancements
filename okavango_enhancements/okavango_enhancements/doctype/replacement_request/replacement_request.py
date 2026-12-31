"""Kitchen requests. Never post stock from this controller."""
from collections import Counter
from math import isfinite

import frappe
from frappe.model.document import Document
from frappe.utils import cint, flt

OFL = "Okavango Foods Limited"
ROLE = "Replacement Kitchen"
REQUEST = "Replacement Request"
LINK = "custom_kitchen_replacement_request"
DIRECTION = "custom_repack_direction"
FORWARD = "Consume original and receive substitute"
REVERSE = "Consume substitute and receive original"


def require(test, message):
    if not test:
        frappe.throw(message)


def invoice_doc(name, lock=False):
    inv = frappe.get_doc("Sales Invoice", name, for_update=lock)
    inv.check_permission("read")
    require(inv.company == OFL and inv.docstatus == 1 and not inv.is_return,
            "Choose a submitted OFL sales invoice that is not a return.")
    return inv


def values(row):
    return dict(invoice_row=row.name, item_code=row.item_code, item_name=row.item_name,
                qty=row.qty, uom=row.uom, warehouse=row.warehouse,
                original_stock_uom=row.stock_uom,
                bundle_parent_row=row.get("bundle_parent_row"),
                bundle_item=row.get("bundle_item"))


def source_rows(inv):
    """Use the submitted transaction's packed snapshot, never today's Product Bundle."""
    parents = {r.name: r for r in inv.items}
    require(len(parents) == len(inv.items), "Duplicate invoice row identity.")
    packed = {}
    parent_positions = {r.name: i for i, r in enumerate(inv.items, 1)}
    seen = set(parents)
    for row in inv.get("packed_items") or []:
        parent_name = row.get("parent_detail_docname")
        require(parent_name in parents and row.name and row.name not in seen,
                "Invalid packed component identity. Ask Stores to review.")
        seen.add(row.name)
        parent = parents[parent_name]
        require(row.item_code and row.warehouse and row.get("uom")
                and isfinite(flt(row.qty)) and flt(row.qty) > 0,
                "Incomplete packed component snapshot. Ask Stores to review.")
        require((not row.get("stock_uom") or row.get("stock_uom") == row.uom)
                and (row.get("stock_qty") in (None, "") or flt(row.stock_qty, 9) == flt(row.qty, 9))
                and (row.get("conversion_factor") in (None, "") or flt(row.conversion_factor, 9) == 1),
                "Unsupported packed item unit conversion. Ask Stores to review.")
        # Packed Item.qty is a stock quantity. Unsupported UOMs are rejected
        # against the item master before any selected component is restored.
        component = frappe._dict(name=row.name, item_code=row.item_code,
            item_name=row.get("item_name") or row.item_code,
            qty=row.qty, stock_qty=row.qty, uom=row.uom, stock_uom=row.uom,
            conversion_factor=1, warehouse=row.warehouse,
            bundle_parent_row=parent_name,
            bundle_item=f"{parent.item_code} (line {parent.get('idx') or parent_positions[parent_name]})")
        packed.setdefault(parent_name, []).append(component)
    result = []
    for row in inv.items:
        result.extend(packed.get(row.name) or [row])
    return result


def packed_key(row):
    return (row.get("bundle_parent_row"), row.item_code, row.warehouse)


def check_packed_evidence(inv, selected, sources, *, verify_saved=False, lock=False):
    """Prove the full original quantity for each selected packed component group.

    Some ERPNext versions use the parent SI detail in SLE; others use Packed
    Item detail. Both resolve to exactly one parent/item/warehouse group.
    Ambiguous, missing, positive, or excess movements fail closed.
    """
    packed = [r for r in selected if r.get("bundle_parent_row")]
    if not packed:
        return
    require(cint(inv.get("update_stock")), "Combo replacement requires a stock-posted invoice.")
    require(inv.docstatus == 1 and inv.company == OFL and not inv.is_return,
            "Original combo invoice is no longer eligible.")
    source = {r.name: r for r in sources}
    expected = Counter()
    referenced = {}
    targets = set()
    for r in packed:
        src = source.get(r.invoice_row)
        require(src and src.get("bundle_parent_row") and
                packed_key(r) == packed_key(src), "Packed component changed. Reload or review the request.")
        if verify_saved:
            require(r.item_code == r.original_item == src.item_code
                    and r.original_stock_uom == src.stock_uom
                    and r.uom == src.uom and flt(r.qty, 9) == flt(src.qty, 9)
                    and flt(r.original_stock_qty, 9) == flt(r.replace_qty, 9) > 0,
                    "Saved packed replacement no longer matches the submitted invoice.")
        original = stock_item(src.item_code)
        substitute = stock_item(r.replacement_item)
        require(original.stock_uom == src.stock_uom
                and substitute.stock_uom == r.replacement_uom,
                "Packed component stock UOM changed or is unsupported.")
        require(not any(item.get("has_serial_no") or item.get("has_batch_no")
                        for item in (original, substitute)),
                "Serialized or batched combo replacements require Stores review.")
        targets.add(packed_key(src))

    for src in sources:
        if not src.get("bundle_parent_row"):
            continue
        key = packed_key(src)
        if key in targets:
            expected[key] += flt(src.stock_qty)
            referenced[src.name] = key

    actual = Counter()
    entries = frappe.db.sql("""
        SELECT voucher_detail_no, item_code, warehouse, actual_qty
        FROM `tabStock Ledger Entry`
        WHERE voucher_type='Sales Invoice' AND voucher_no=%s
          AND company=%s AND is_cancelled=0
    """ + (" FOR UPDATE" if lock or verify_saved else ""), (inv.name, inv.company), as_dict=True)
    for row in entries:
        detail = row.voucher_detail_no
        key = referenced.get(detail, (detail, row.item_code, row.warehouse))
        if key not in targets:
            continue
        require((row.item_code, row.warehouse) == key[1:],
                "Stock ledger component link does not match the packed snapshot.")
        qty = flt(row.actual_qty)
        require(isfinite(qty) and qty < 0,
                "Ambiguous original combo stock movement. Ask Stores to review.")
        actual[key] += -qty
    for key in targets:
        require(flt(actual[key], 9) == flt(expected[key], 9) > 0,
                f"Original combo stock deduction cannot be verified for {key[1]} in {key[2]}.")
    if verify_saved:
        used = Counter()
        for r in packed:
            used[r.invoice_row] += flt(r.original_stock_qty)
            require(flt(used[r.invoice_row], 9) <= flt(source[r.invoice_row].stock_qty, 9),
                    "Saved packed allocation exceeds the original component quantity.")



def check_direct_evidence(inv, selected, sources, *, verify_saved=False, lock=False):
    """A restoration requires actual original stock deduction, also for direct items."""
    direct = [r for r in selected if not r.get("bundle_parent_row")]
    if not direct:
        return
    require(cint(inv.get("update_stock")),
            "Direct item replacement requires a stock-posted invoice.")
    require(inv.docstatus == 1 and inv.company == OFL and not inv.is_return,
            "Original invoice is no longer eligible.")
    source = {r.name: r for r in sources}
    expected = {}
    allocated = Counter()
    for r in direct:
        src = source.get(r.invoice_row)
        require(src and not src.get("bundle_parent_row"),
                "Original direct invoice row changed. Reload the request.")
        key = (src.name, src.item_code, src.warehouse)
        expected[key] = flt(src.stock_qty)
        if verify_saved:
            require(r.item_code == r.original_item == src.item_code
                    and r.warehouse == src.warehouse
                    and r.original_stock_uom == src.stock_uom
                    and r.uom == src.uom and flt(r.qty, 9) == flt(src.qty, 9)
                    and flt(r.original_stock_qty, 9) == flt(flt(r.replace_qty) * flt(src.conversion_factor), 9) > 0,
                    "Saved direct replacement no longer matches the submitted invoice.")
            allocated[key] += flt(r.original_stock_qty)
            require(flt(allocated[key], 9) <= flt(expected[key], 9),
                    "Saved direct allocation exceeds the original quantity.")
    actual = Counter()
    detail_ids = {key[0] for key in expected}
    entries = frappe.db.sql("""
        SELECT voucher_detail_no, item_code, warehouse, actual_qty
        FROM `tabStock Ledger Entry`
        WHERE voucher_type='Sales Invoice' AND voucher_no=%s
          AND company=%s AND is_cancelled=0
    """ + (" FOR UPDATE" if lock or verify_saved else ""), (inv.name, inv.company), as_dict=True)
    for entry in entries:
        if entry.voucher_detail_no not in detail_ids:
            continue
        key = (entry.voucher_detail_no, entry.item_code, entry.warehouse)
        require(key in expected, "Direct stock ledger detail does not match the invoice row.")
        qty = flt(entry.actual_qty)
        require(isfinite(qty) and qty < 0, "Ambiguous original direct stock movement.")
        actual[key] += -qty
    for key, qty in expected.items():
        require(isfinite(qty) and flt(actual[key], 9) == flt(qty, 9) > 0,
                f"Original direct stock deduction cannot be verified for {key[1]} in {key[2]}.")



@frappe.whitelist()
def invoice_lines(sales_invoice):
    require(frappe.has_permission(REQUEST, "create"), "Kitchen request access required.")
    return [values(row) for row in source_rows(invoice_doc(sales_invoice))]


def positive(qty, unit):
    qty = flt(qty)
    require(isfinite(qty) and qty > 0, "Enter a positive quantity.")
    if frappe.db.get_value("UOM", unit, "must_be_whole_number"):
        require(qty.is_integer(), f"Use whole units for {unit}.")
    return qty


def stock_item(code):
    item = frappe.get_cached_doc("Item", code)
    require(item.is_stock_item and not item.disabled and not item.has_variants,
            f"{code} must be an enabled stock item.")
    return item


def validate_lines(rows, inv, *, lock=False):
    sources = source_rows(inv)
    source = {r.name: r for r in sources}
    require({r.invoice_row for r in rows} == set(source),
            "Invoice rows changed. Choose the invoice again.")
    chosen = []
    allocated = Counter()
    allocated_stock = Counter()
    for row in rows:
        src = source[row.invoice_row]
        row.update(values(src))
        row.original_item = row.original_stock_qty = row.replacement_uom = None
        row.replace_item = cint(row.replace_item)
        if not row.replace_item:
            require(not row.replacement_item and not row.replace_qty and not row.replacement_qty,
                    "Tick Replace or clear the unused replacement fields.")
            continue
        require(row.replacement_item and row.replacement_item != src.item_code,
                "Choose a different substitute for each selected line.")
        if not src.get("bundle_parent_row"):
            item = frappe.get_cached_doc("Item", src.item_code)
            require(item.is_stock_item,
                    "Non-stock invoice row has no eligible packed snapshot. Ask Stores to review.")
        original = stock_item(src.item_code)
        substitute = stock_item(row.replacement_item)
        require(original.stock_uom == src.stock_uom and src.warehouse,
                "Check the invoice warehouse and original stock UOM.")
        require(positive(row.replace_qty, src.uom) <= src.qty,
                "Quantity exceeds the original invoice line.")
        row.original_item = src.item_code
        row.original_stock_qty = positive(flt(flt(row.replace_qty) * flt(src.conversion_factor), 9), src.stock_uom)
        require(row.original_stock_qty <= flt(src.stock_qty), "Stock quantity exceeds invoice.")
        allocated[row.invoice_row] += flt(row.replace_qty)
        allocated_stock[row.invoice_row] += row.original_stock_qty
        require(flt(allocated[row.invoice_row], 9) <= flt(src.qty, 9),
                f"Combined replacement quantity exceeds invoice quantity for {src.item_code}.")
        require(flt(allocated_stock[row.invoice_row], 9) <= flt(src.stock_qty, 9),
                f"Combined stock quantity exceeds invoice quantity for {src.item_code}.")
        row.replacement_uom = substitute.stock_uom
        positive(row.replacement_qty, row.replacement_uom)
        chosen.append(row)
    require(chosen, "Select at least one item to replace.")
    check_packed_evidence(inv, chosen, sources, lock=lock)
    check_direct_evidence(inv, chosen, sources, lock=lock)
    require(not {r.item_code for r in chosen}.intersection(r.replacement_item for r in chosen),
            "An item cannot be both consumed and produced in the same Repack.")


def check_delivery(invoice):
    # Caller locks the invoice. Check direct and reverse links, including
    # deliveries created from a shared order row before invoicing.
    state = frappe.db.sql("""
        SELECT custom_order_status FROM `tabSales Invoice`
        WHERE name=%s FOR UPDATE
    """, (invoice,))
    require(state and (state[0][0] or "").strip().lower() not in
            {"delivered", "dispatched", "collected", "partially delivered"},
            "Invoice already dispatched or delivered. Ask Stores to review.")
    direct = frappe.db.sql("""
        SELECT name FROM `tabDelivery Note Item`
        WHERE against_sales_invoice=%s AND docstatus=1 AND qty>0
        LIMIT 1 FOR UPDATE
    """, (invoice,))
    require(not direct, "Submitted delivery exists for this invoice. Review with Stores.")
    for link in ("d.si_detail=i.name", "d.parent=i.delivery_note",
                 "d.so_detail=i.so_detail AND i.so_detail!=''"):
        found = frappe.db.sql(f"""
            SELECT d.name FROM `tabSales Invoice Item` i
            JOIN `tabDelivery Note Item` d ON {link}
            WHERE i.parent=%s AND d.docstatus=1 AND d.qty>0
            LIMIT 1 FOR UPDATE
        """, (invoice,))
        require(not found, "Submitted delivery linked to this invoice or order line. Review with Stores.")


def signature(row):
    return (row.invoice_row, flt(row.replace_qty, 9),
            row.replacement_item, flt(row.replacement_qty, 9))


def check_previous(doc):
    # Parent invoice is locked first. Use current reads even under REPEATABLE READ.
    check_delivery(doc.sales_invoice)
    previous = frappe.db.sql("""
        SELECT p.name, r.invoice_row, r.replace_qty, r.replacement_item, r.replacement_qty
        FROM `tabReplacement Request` p
        JOIN `tabReplacement Request Line` r ON p.name=r.parent
        WHERE p.sales_invoice=%s AND p.docstatus=1 AND p.name!=%s AND r.replace_item=1
        FOR UPDATE
    """, (doc.sales_invoice, doc.name), as_dict=True)
    used = Counter()
    groups = {}
    for row in previous:
        used[row.invoice_row] += flt(row.replace_qty)
        groups.setdefault(row.name, Counter())[signature(row)] += 1
    selected = Counter(signature(row) for row in doc.items if row.replace_item)
    require(selected not in groups.values(),
            "An identical submitted Replacement Request exists. Review the existing request.")
    for r in doc.items:
        if r.replace_item:
            if r.get("bundle_parent_row"):
                require(not used[r.bundle_parent_row],
                        "A previous request covers the bundle parent. Ask Stores to review.")
            used[r.invoice_row] += flt(r.replace_qty)
            require(flt(used[r.invoice_row], 9) <= flt(r.qty, 9),
                    f"Previous requests already cover this quantity of {r.item_code}.")
    if frappe.db.exists("DocType", "Okavango Item Replacement"):
        require(not frappe.db.exists("Okavango Item Replacement", {
            "sales_invoice": doc.sales_invoice, "docstatus": ["!=", 2],
            "replacement_status": ["not in", ["Rejected", "Cancelled"]]}),
            "This invoice already has a legacy item replacement. Review before proceeding.")


def pairs(req):
    for row in req.items:
        if not row.replace_item:
            continue
        original = (row.item_code, row.original_stock_qty, row.original_stock_uom)
        substitute = (row.replacement_item, row.replacement_qty, row.replacement_uom)
        yield False, original, row.warehouse
        yield True, substitute, row.warehouse


def repack_groups(req):
    """One finished row per invoice line; retain independent substitute rows."""
    groups = {}
    for row in req.items:
        if row.replace_item:
            groups.setdefault(row.invoice_row, []).append(row)
    for rows in groups.values():
        first = rows[0]
        target = (False, (first.item_code,
                  flt(sum(flt(r.original_stock_qty) for r in rows), 9),
                  first.original_stock_uom), first.warehouse)
        sources = [(True, (r.replacement_item, r.replacement_qty,
                    r.replacement_uom), r.warehouse) for r in rows]
        yield [target] + sources


def repack_rows(req):
    for group in repack_groups(req):
        yield from group


def proposed_warehouse(item, company, invoice_warehouse):
    """A provisional location per product. Stores can change each independently."""
    for default in item.get("item_defaults") or []:
        if default.company != company or not default.default_warehouse:
            continue
        warehouse = frappe.db.get_value("Warehouse", default.default_warehouse,
                                        ["company", "disabled", "is_group"], as_dict=True)
        if warehouse and warehouse.company == company and not warehouse.disabled and not warehouse.is_group:
            return default.default_warehouse
    return invoice_warehouse


def create_repack(req):
    require(frappe.get_meta("Stock Entry").has_field(LINK) and
            frappe.get_meta("Stock Entry").has_field(DIRECTION), "Run the Repack setup first.")
    require(frappe.db.get_value("Stock Entry Type", "Repack", "purpose") == "Repack",
            "Repack Stock Entry Type is required.")
    require(not frappe.db.exists("Stock Entry", {LINK: req.name}), "Repack already exists.")
    draft = frappe.new_doc("Stock Entry")
    draft.set("items", [])
    draft.company = req.company
    draft.stock_entry_type = draft.purpose = "Repack"
    draft.set(LINK, req.name)
    draft.set(DIRECTION, REVERSE)
    draft.from_warehouse = draft.to_warehouse = None
    draft.remarks = f"Kitchen request {req.name} / invoice {req.sales_invoice}. {req.reason}"
    for r in req.items:
        if r.replace_item:
            draft.remarks += (f"\nOriginal {r.item_code} ({r.original_stock_qty} {r.original_stock_uom})"
                              f" / substitute {r.replacement_item} ({r.replacement_qty} {r.replacement_uom})")
            if r.get("bundle_parent_row"):
                draft.remarks += f" / bundle {r.bundle_item}, component {r.invoice_row}"
    for consumed, (code, qty, unit), wh in repack_rows(req):
        item = stock_item(code)
        wh = proposed_warehouse(item, req.company, wh) if consumed else wh
        # Leave accounting dimensions empty for StockEntry.validate_item to resolve
        # from each item's ERPNext defaults. Never copy the sample voucher's rates.
        draft.append("items", dict(item_code=code, item_name=item.item_name,
            expense_account=None, cost_center=None,
            description=item.description or item.item_name, qty=qty, transfer_qty=qty,
            uom=unit, stock_uom=unit, conversion_factor=1, is_finished_item=int(not consumed),
            s_warehouse=wh if consumed else None, t_warehouse=None if consumed else wh))
    # Only this server-built draft may be inserted for Kitchen. Run standard ERP validations.
    old = frappe.flags.get("kitchen_repack_insert")
    frappe.flags.kitchen_repack_insert = draft
    try:
        draft.insert(ignore_permissions=True)
        require(draft.docstatus == 0 and draft.get(LINK) == req.name, "Expected a linked draft.")
        req.db_set("repack_entry", draft.name, update_modified=False)
    finally:
        frappe.flags.kitchen_repack_insert = old


class ReplacementRequest(Document):
    def _save(self, *args, **kwargs):
        # Frappe locks the request row during check_if_latest, before validate.
        # Serialize submissions on the invoice first so another submission
        # cannot hold its own request row while waiting for the invoice lock.
        if self.docstatus == 1:
            invoice_doc(self.sales_invoice, lock=True)
        return super()._save(*args, **kwargs)

    def validate(self):
        inv = invoice_doc(self.sales_invoice, lock=self.docstatus == 1)
        self.company = inv.company
        self.repack_entry = None
        self.submitted_by = frappe.session.user if self.docstatus == 1 else None
        self.reason = (self.reason or "").strip()
        require(self.reason, "Enter a reason.")
        validate_lines(self.items, inv, lock=self.docstatus == 1)
        if self.docstatus == 1:
            check_previous(self)

    def on_submit(self):
        create_repack(self)

    def before_cancel(self):
        require(not frappe.db.exists("Stock Entry", {LINK: self.name, "docstatus": ["!=", 2]}),
                "Stores must delete the unposted draft or cancel the posted Repack first.")


def seed_rates(doc, method=None):
    """Flag multiple outputs before ERPNext validates Repack finished goods."""
    if not doc.get(LINK) or len(doc.items) <= 2:
        return
    for row in doc.items:
        row.set_basic_rate_manually = int(bool(row.t_warehouse))


def reconcile_pairs(doc, req, *, verify_only=False):
    """Run after StockEntry.validate has priced each outgoing stock quantity."""
    require(doc.get(DIRECTION) == REVERSE,
            "Kitchen Repacks must consume substitutes and receive originals. Refresh and correct the draft first.")
    expected = list(repack_rows(req))
    require(len(expected) == len(doc.items), "Missing or extra Kitchen Repack rows.")
    if len(doc.items) > 2:
        require(not doc.get("additional_costs") and not doc.get("total_additional_costs"),
            "Kitchen Repack pairs require zero additional costs.")
    for row, (out, (code, qty, unit), warehouse) in zip(doc.items, expected):
        require(row.item_code == code and row.stock_uom == unit
                and flt(row.transfer_qty, 9) == flt(qty, 9) > 0
                and bool(row.s_warehouse) == out and bool(row.t_warehouse) != out
                and bool(row.is_finished_item) != out and not row.get("is_scrap_item")
                and not row.get("additional_cost"),
                "Keep Kitchen items in request order with the requested stock quantities and direction.")
        if out:
            require(not cint(row.get("set_basic_rate_manually"))
                    and not cint(row.get("allow_zero_valuation_rate")),
                    "Outgoing Kitchen stock must use ERPNext valuation.")
        else:
            require(row.t_warehouse == warehouse,
                    "Original receiving warehouse must match the invoice warehouse.")
    if len(doc.items) == 2:
        return  # Keep native single-output valuation.
    paired = []
    offset = 0
    for group in repack_groups(req):
        target = doc.items[offset]
        sources = doc.items[offset + 1:offset + len(group)]
        offset += len(group)
        costs = []
        for source in sources:
            cost = flt(source.basic_amount, source.precision("basic_amount"))
            require(isfinite(cost) and cost > 0 and isfinite(flt(source.basic_rate))
                    and flt(source.basic_rate) > 0,
                    f"Missing outgoing value for {source.item_code}. Review with Stores.")
            costs.append(cost)
        cost = flt(sum(costs), target.precision("basic_amount"))
        rate = cost / flt(target.transfer_qty)
        if not verify_only:
            target.set_basic_rate_manually = 1
            target.basic_rate = rate
            target.basic_amount = flt(rate * flt(target.transfer_qty), target.precision("basic_amount"))
        paired.append((sources, costs, target, cost, rate))
    if not verify_only:
        doc.update_valuation_rate()
        doc.set_total_incoming_outgoing_value()
        doc.set_total_amount()
    for sources, costs, target, cost, rate in paired:
        require(target.set_basic_rate_manually and flt(target.basic_rate, 9) == flt(rate, 9)
                and flt(target.valuation_rate, 9) == flt(rate, 9)
                and all(source.amount == value for source, value in zip(sources, costs))
                and target.amount == target.basic_amount == cost,
                f"Unbalanced Kitchen Repack group for {target.item_code}.")
    precision = doc.precision("value_difference")
    total = flt(sum(group[3] for group in paired), precision)
    require(flt(doc.total_incoming_value, precision) == flt(doc.total_outgoing_value, precision) == total
            and flt(doc.value_difference, precision) == 0,
            "Kitchen Repack values must balance before posting.")


def check_combined_stock(doc):
    """Check current actual valued stock, grouped by item and source warehouse."""
    totals = Counter()
    for row in doc.items:
        if not row.s_warehouse:
            continue
        qty = flt(row.transfer_qty)
        require(isfinite(qty) and qty > 0, "Invalid outgoing stock quantity.")
        totals[(row.item_code, row.s_warehouse)] += qty
    for (code, warehouse), qty in sorted(totals.items()):
        bins = frappe.db.sql("""
            SELECT b.actual_qty, b.valuation_rate, b.stock_value
            FROM `tabBin` b JOIN `tabWarehouse` w ON w.name=b.warehouse
            WHERE b.item_code=%s AND b.warehouse=%s AND w.company=%s
              AND w.disabled=0 AND w.is_group=0 FOR UPDATE
        """, (code, warehouse, doc.company), as_dict=True)
        require(len(bins) == 1, f"No eligible stock bin for {code} in {warehouse}.")
        actual, rate, value = (flt(bins[0].get(k)) for k in
                               ("actual_qty", "valuation_rate", "stock_value"))
        require(all(isfinite(x) for x in (actual, rate, value, qty))
                and rate > 0 and value > 0 and flt(actual, 9) >= flt(qty, 9),
                f"Insufficient actual valued stock for combined quantity of {code} in {warehouse}.")


def guard_repack(doc, method=None):
    old = doc.get_doc_before_save()
    ref = doc.get(LINK)
    if old and old.get(LINK):
        require(old.get(LINK) == ref, "Cannot remove the Kitchen request.")
    if not ref:
        return
    require(doc.company == OFL and doc.purpose == doc.stock_entry_type == "Repack",
            "Kitchen requests require an OFL Repack.")
    if frappe.flags.get("kitchen_repack_insert") is doc:
        require(doc.docstatus == 0, "Only a draft can be created.")
        if method == "validate":
            reconcile_pairs(doc, frappe.get_doc(REQUEST, ref))
        return
    require(not doc.is_new(), "Create linked Repacks through Kitchen requests only.")
    if method in ("on_trash", "before_cancel"):
        return
    # Use the same parent-first lock order as request submission. The
    # submitted request's invoice link is immutable; check it again after
    # locking to fail closed if the initial read was stale.
    invoice_name = frappe.db.get_value(REQUEST, ref, "sales_invoice")
    require(invoice_name, "Invalid or inactive Kitchen request.")
    require(frappe.db.get_value("Sales Invoice", invoice_name, "docstatus", for_update=True) == 1,
            "Invoice is no longer submitted.")
    req = frappe.get_doc(REQUEST, ref, for_update=True)
    require(req.sales_invoice == invoice_name and req.docstatus == 1 and req.repack_entry == doc.name and req.company == doc.company,
            "Invalid or inactive Kitchen request.")
    if method == "validate":
        reconcile_pairs(doc, req)
    if method != "before_submit":
        return
    require(frappe.session.user not in (req.owner, req.submitted_by), "A different Stores user must post the Repack.")
    require(set(frappe.get_roles()).intersection({"Stock User", "Stock Manager", "Stores Officer", "Stores Inspector", "Okavango Replacement Stores"}),
            "Stores stock access required.")
    require(frappe.db.get_value("Sales Invoice", req.sales_invoice, "docstatus", for_update=True) == 1,
            "Invoice is no longer submitted.")
    check_delivery(req.sales_invoice)
    invoice = frappe.get_doc("Sales Invoice", req.sales_invoice, for_update=True)
    selected = [r for r in req.items if r.replace_item]
    sources = source_rows(invoice)
    check_packed_evidence(invoice, selected, sources, verify_saved=True)
    check_direct_evidence(invoice, selected, sources, verify_saved=True)
    require(doc.get_doc_before_save() and doc.get_doc_before_save().get(DIRECTION) == doc.get(DIRECTION),
            "Save the corrected Kitchen draft and review it before posting.")
    reconcile_pairs(doc, req, verify_only=True)
    expected = Counter((out, code, flt(qty, 9), unit)
                       for out, (code, qty, unit), wh in repack_rows(req))
    actual = Counter()
    for r in doc.items:
        require(bool(r.s_warehouse) != bool(r.t_warehouse) and not r.is_scrap_item
                and bool(r.is_finished_item) == bool(r.t_warehouse),
                "Use source-only input and target-only finished goods.")
        actual[(bool(r.s_warehouse), r.item_code, flt(r.transfer_qty, 9), r.stock_uom)] += 1
    require(not doc.work_order and not doc.from_bom, "Use a Repack without a Work Order or BOM.")
    require(actual == expected, "Repack rows must match the selected direction and request quantities.")
    check_combined_stock(doc)


def setup():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
    frappe.only_for("System Manager")
    for key in (LINK, DIRECTION):
        existing = frappe.db.get_value("Custom Field", {"dt": "Stock Entry", "fieldname": key}, "label")
        require(not existing or existing == ("Kitchen Replacement Request" if key == LINK else "Repack Direction"),
                f"Conflicting custom field {key}.")
    if not frappe.db.exists("Role", ROLE):
        frappe.get_doc(dict(doctype="Role", role_name=ROLE, desk_access=1)).insert()
    create_custom_fields({"Stock Entry": [
        dict(fieldname=LINK, label="Kitchen Replacement Request", fieldtype="Link", options=REQUEST,
             read_only=1, no_copy=1, in_standard_filter=1, insert_after="stock_entry_type", depends_on="eval:doc."+LINK),
        dict(fieldname=DIRECTION, label="Repack Direction", fieldtype="Select",
             options="\n"+FORWARD+"\n"+REVERSE, insert_after=LINK, no_copy=1,
             depends_on="eval:doc."+LINK, read_only=1, description="Kitchen drafts consume substitutes and receive originals.")
    ]})
    frappe.clear_cache(doctype="Stock Entry")
    return {"role": ROLE, "direction": "Automatic: consume substitute and receive original", "automatic_posting": False}


def compare_sample():
    """Staging diagnostic. Read the submitted example and resolve today's defaults."""
    frappe.only_for("System Manager")
    ref = frappe.get_doc("Stock Entry", "MAT-STE-2026-19279")
    ref.check_permission("read")
    require(ref.company == OFL and ref.purpose == "Repack" and ref.docstatus == 1,
            "Expected the submitted OFL sample Repack.")
    draft = frappe.new_doc("Stock Entry")
    draft.company = OFL
    draft.purpose = draft.stock_entry_type = "Repack"
    result = []
    for line in ref.items:
        item = stock_item(line.item_code)
        defaults = draft.get_item_details(frappe._dict(
            item_code=line.item_code, company=OFL, qty=line.qty, uom=line.stock_uom,
            project=draft.get("project"), s_warehouse=line.s_warehouse,
            is_finished_item=line.is_finished_item))
        result.append(dict(item=line.item_code, qty=line.qty, uom=line.uom,
                           example_warehouse=line.s_warehouse or line.t_warehouse,
                           configured_item_warehouse=proposed_warehouse(item, OFL, None),
                           example_account=line.expense_account,
                           current_default_account=defaults.get("expense_account"),
                           example_center=line.cost_center,
                           current_default_center=defaults.get("cost_center")))
    return result
