"""Multi-line posting and replay. Only called inside the existing locked workflows."""
from collections import defaultdict
import json
from decimal import Decimal

import frappe
from frappe.utils import cint, flt, now_datetime, today

from . import admission, api, movement, order_delivery, selection, stock_correction, submission
from .posting_integrity import number, bin_position

require = submission.require
ISSUE = "REPLACEMENT_ISSUE_ONLY"
RESTORE = "RESTORE_ORIGINAL_AND_ISSUE_REPLACEMENT"
LABEL = {ISSUE: "Replacement Issue Only", RESTORE: "Restore Original and Issue Replacement"}


def plans(request, invoice, replay=False, residual=None):
    amounts = selection.allocations(request, invoice)
    route = RESTORE if cint(invoice.update_stock) else ISSUE
    require(cint(request.invoice_update_stock) == cint(invoice.update_stock)
            and not invoice.get("smart_invoice_no") and not invoice.get("custom_smart_invoice_no")
            and admission.loyalty_clear(invoice), "Invoice terms changed. Refer to Finance.")
    states = {}
    for row in request.items:
        key = row.original_invoice_item
        physical = row.original_physical_stock_state
        require(row.dispatch_state == "NOT_DISPATCHED" and row.physical_verification_evidence
                and physical in ("PRESENT", "UNAVAILABLE")
                and states.setdefault(key, physical) == physical
                and number(row.verified_qty) == number(row.replacement_qty) > 0
                and row.replacement_item != row.original_item and row.replacement_warehouse,
                "Verify every split and use consistent original stock evidence.")
        if route == RESTORE:
            require(row.replacement_warehouse == row.original_warehouse,
                    "Restoration must use the original warehouse for each line.")
        admission.validate_substitute(row)
    evidence = movement.inspect_invoice(invoice.name, residual_request=(residual or request) if replay else None)
    charges = selection.service_ids(invoice)
    seen = set()
    result = {}
    for line in evidence["items"]:
        key = line["invoice_item_row"]
        require(key not in seen, "Duplicate original stock evidence.")
        seen.add(key)
        if key in charges:
            require(key not in amounts and line["review_flags"] == ["NON_STOCK_ITEM"]
                    and not line["invoice_ledger_entries"] and not line["delivery_ledger_entries"],
                    "Unexpected service line evidence.")
            continue
        plan = stock_correction.plan_row(evidence, line, "NOT_DISPATCHED",
                                         states.get(key, "PRESENT"),
                                         float(amounts.get(key, line["invoice_qty"])))
        require(plan["route"] == route, "Original movement requires review: " + plan["route"])
        if key in amounts:
            plan["original_invoice_item"] = key
            result[key] = plan
    require(seen == {r.name for r in invoice.items} and set(result) == set(amounts),
            "Missing invoice stock evidence.")
    return route, result


def receipt_rows(invoice, selected):
    from .restoration import original_accounting
    rows = []
    for key, plan in selected.items():
        account = original_accounting(invoice, plan)
        rows.append(dict(item_code=plan["original_item"], qty=plan["restore_qty"],
                         uom=plan["stock_uom"], stock_uom=plan["stock_uom"],
                         conversion_factor=1, transfer_qty=plan["restore_qty"],
                         t_warehouse=plan["warehouse"], expense_account=account["expense_account"],
                         cost_center=account["cost_center"], basic_rate=plan["historical_unit_cost"],
                         set_basic_rate_manually=1))
    return rows


def verify_receipt_rows(doc, expected):
    require(doc.stock_entry_type == doc.purpose == "Material Receipt"
            and not doc.get("additional_costs") and not number(doc.get("total_additional_costs"))
            and len(doc.items) == len(expected) > 0, "Unexpected restoration structure.")
    for row, spec in zip(doc.items, expected):
        require(not row.s_warehouse and all(
            abs(number(row.get(k)) - value) < 0.000001 if isinstance(value, (float, int))
            else row.get(k) == value for k, value in spec.items()
        ), "Original restoration quantity, rate or allocation differs.")


def audit(entry, company, receipt=False):
    """Match each stock movement by child ID, including repeated SKUs and merged GL rows."""
    from .combined_posting import ledger
    require(entry.docstatus == 1 and entry.company == company.name
            and not entry.get("additional_costs") and not number(entry.get("total_additional_costs")),
            "Unexpected stock document.")
    sign = 1 if receipt else -1
    rows = {r.name: r for r in entry.items}
    seen, stock, gl = set(), [], []
    expected, observed = defaultdict(float), defaultdict(float)
    total = 0
    for s in ledger("Stock Ledger Entry", "Stock Entry", entry.name):
        key = s.voucher_detail_no
        r = rows.get(key)
        qty = number(s.actual_qty)
        value = sign * number(s.stock_value_difference)
        require(r and key not in seen and not cint(s.is_cancelled) and s.company == company.name
                and r.item_code == s.item_code and s.warehouse == (r.t_warehouse if receipt else r.s_warehouse)
                and abs(qty - sign * number(r.transfer_qty)) < 0.000001 and value > 0,
                "Missing, duplicate or incorrect Stock Ledger row.")
        if receipt:
            require(abs(value - number(r.basic_rate) * qty) < 0.01,
                    "Restored value differs from historical cost.")
        seen.add(key)
        account = frappe.get_cached_doc("Warehouse", s.warehouse).get("account") or company.default_inventory_account
        require(account and account != r.expense_account, "Invalid stock account.")
        expected[account, None] += sign * value
        expected[r.expense_account, r.cost_center] -= sign * value
        stock.append([s.name, key, s.item_code, s.warehouse, qty, sign * value])
        total += value
    require(seen == set(rows) and total > 0, "Incomplete stock movement.")
    accounts = {account for account, center in expected if center is None}
    for g in ledger("GL Entry", "Stock Entry", entry.name):
        debit, credit = number(g.debit), number(g.credit)
        key = g.account, None if g.account in accounts else g.cost_center
        require(not cint(g.is_cancelled) and g.company == company.name and key in expected
                and min(debit, credit) == 0 and (debit - credit) * expected[key] > 0,
                "Unexpected ledger account, cost centre or direction.")
        observed[key] += debit - credit
        gl.append([g.name, g.account, g.cost_center, debit, credit])
    require(expected.keys() == observed.keys()
            and all(abs(expected[k] - observed[k]) < 0.005 for k in expected)
            and abs(sum(observed.values())) < 0.005, "Stock and accounting amounts differ.")
    return dict(entry=entry.name, value=flt(total, 2), stock=sorted(stock), gl=sorted(gl))


def quantities(request):
    demand = defaultdict(Decimal)
    for row in request.items:
        demand[row.replacement_item, row.replacement_warehouse] += Decimal(str(row.replacement_qty))
    return demand


def verify_balances(before, evidence):
    delta = defaultdict(lambda: [0.0, 0.0])
    for doc in evidence:
        for _, _, code, warehouse, qty, value in doc["stock"]:
            change = delta[code, warehouse]
            change[0] += qty
            change[1] += value
    require(set(delta) == set(before), "Unexpected stock balance scope.")
    for key, (qty, value) in delta.items():
        new, old = bin_position(*key), before[key]
        require(abs(new["actual_qty"] - old["actual_qty"] - qty) < 0.000001
                and abs(new["stock_value"] - old["stock_value"] - value) < 0.01
                and all(new[k] >= 0 for k in ("actual_qty", "valuation_rate", "stock_value"))
                and all(new[k] == old[k] for k in old if k.startswith("reserved")),
                "Unexpected warehouse quantity, valuation or reservation movement.")


def settings_for(request):
    from .automatic_draft import ACCOUNTING_FIELDS
    settings = frappe.get_cached_doc(api.SETTINGS)
    expense, center = [settings.get(k) for k in ACCOUNTING_FIELDS[request.company]]
    require(expense and center, "Configure replacement accounting first.")
    return expense, center


def posted_names(invoice, issue, receipt, prior):
    from .history import references
    expected = {issue.name} | references(prior)
    if receipt:
        expected.add(receipt.name)
    actual = frappe.get_all("Stock Entry", filters={"sales_invoice_no": invoice.name,
                            "docstatus": ["!=", 2]}, pluck="name", limit_page_length=0)
    require(set(actual) == expected, "Unexpected linked Stock Entry.")


def complete(request, invoice, route):
    from . import combined_posting as post, combined_preflight, completion, permissions, stock_issue, stores, withdrawal
    require(post.ready(request.company) and not request.stock_posting_evidence
            and request.fulfilment_status == "Not Released", "Posting state changed.")
    company = frappe.get_doc("Company", invoice.company)
    require(company.default_currency == invoice.currency == "ZMW" and cint(company.enable_perpetual_inventory),
            "Check inventory accounting.")
    expected_route, selected = plans(request, invoice)
    if route == RESTORE:
        require(frappe.db.get_value("Stock Entry Type", "Material Receipt", "purpose") == "Material Receipt",
                "Material Receipt type is unavailable.")
    require(route == expected_route, "Stock route changed.")
    from . import history
    prior = history.before(invoice, request, lock=True)
    for old in prior:
        verify_previous(old, invoice)
    draft = withdrawal.get_linked_draft(request)
    require(not draft or route == ISSUE, "Unexpected issue draft.")
    expense, center = settings_for(request)
    specs = receipt_rows(invoice, selected) if route == RESTORE else []
    demand = quantities(request)
    keys = set(demand) | {(s["item_code"], s["t_warehouse"]) for s in specs}
    before = {}
    for key in sorted(keys):
        stores.validate_warehouse(key[1], request.company)
        pos = before[key] = bin_position(*key)
        require(all(pos[k] >= 0 for k in ("actual_qty", "valuation_rate", "stock_value")),
                "Negative opening stock or valuation.")
        if key in demand:
            require(pos["valuation_rate"] > 0 and pos["stock_value"] > 0,
                    "Positive replacement valuation required.")
            combined_preflight.check_allocation(pos, float(demand[key]))
    original = post.invoice_snapshot(invoice.name)
    receipt = None
    if draft:
        submission.verify_entry_items(request, draft, expense, center)
        completion.complete_replacement(request.name)
        issue = frappe.get_doc("Stock Entry", draft.name)
    else:
        issue = stock_issue.build_draft(invoice, [
            dict(item_code=r.replacement_item, warehouse=r.replacement_warehouse, qty=flt(r.replacement_qty))
            for r in request.items], expense, center)
        issue.set(permissions.STOCK_LINK, request.name)
        if specs:
            receipt = frappe.new_doc("Stock Entry")
            receipt.update({"company": invoice.company, "stock_entry_type": "Material Receipt",
                            "purpose": "Material Receipt", "posting_date": today(),
                            "sales_invoice_no": invoice.name, permissions.RESTORATION_LINK: request.name,
                            "remarks": f"Original stock restoration for {request.name}"})
            for spec in specs:
                receipt.append("items", dict(spec))
        prepared = dict(company=invoice.company, invoice=invoice.name, request=request.name,
                        receipt=receipt, issue=issue, receipt_rows=specs,
                        replacement_expense_account=expense, replacement_cost_center=center)
        if receipt:
            post.insert_and_submit(receipt, prepared, "original_stock_restoration", permissions.RESTORATION_LINK)
        post.insert_and_submit(issue, prepared, "stock_entry", permissions.STOCK_LINK)
    submission.verify_entry_items(request, issue, expense, center)
    posted_names(invoice, issue, receipt, prior)
    require(issue.sales_invoice_no == invoice.name and issue.get(permissions.STOCK_LINK) == request.name
            and not issue.get(permissions.RESTORATION_LINK) and issue.purpose == "Material Issue"
            and issue.stock_entry_type == "Replacements", "Issue link changed.")
    issued = audit(issue, company)
    restored = None
    if receipt:
        require(receipt.sales_invoice_no == invoice.name
                and receipt.get(permissions.RESTORATION_LINK) == request.name
                and not receipt.get(permissions.STOCK_LINK), "Receipt link changed.")
        verify_receipt_rows(receipt, specs)
        restored = audit(receipt, company, True)
    verify_balances(before, [issued] + ([restored] if restored else []))
    note = None
    if route == ISSUE:
        note = (history.revise(invoice, prior, request) if prior
                else order_delivery.prepare_draft(invoice, request))
    require(post.invoice_snapshot(invoice.name) == original, "Invoice or accounting changed.")
    restored_value = restored["value"] if restored else 0
    net = flt(issued["value"] - restored_value, 2)
    units = {s["uom"] for s in specs}
    evidence = dict(version=4, prior=[d.name for d in prior], remaining_delivery_note=note, replacement=issued,
                    restoration=restored, completed_by=frappe.session.user,
                    restored_lines=[[k, p["restore_qty"], p.get("stock_uom")] for k, p in selected.items()] if specs else [])
    frappe.db.set_value(api.DOCTYPE, request.name, dict(
        replacement_status="Completed", completed_by=frappe.session.user, completed_on=now_datetime(),
        stock_correction_route=LABEL[route], stock_accounting_currency="ZMW",
        original_stock_restored_qty=sum(s["qty"] for s in specs) if len(units) == 1 else 0,
        original_stock_restored_uom=next(iter(units)) if len(units) == 1 else None,
        original_stock_restored_value=restored_value, replacement_stock_issued_value=issued["value"],
        net_stock_expense_change=net, stock_posting_evidence=json.dumps(evidence, allow_nan=False)))
    saved = frappe.get_doc(api.DOCTYPE, request.name)
    require(saved.replacement_status == "Completed" and saved.stock_entry == issue.name
            and saved.completed_by == frappe.session.user
            and (saved.original_stock_restoration or None) == (receipt.name if receipt else None)
            and json.loads(saved.stock_posting_evidence) == evidence, "Posting evidence was not saved.")
    return dict(request=request.name, replacement_status="Completed", route=route, stock_entry=issue.name,
                original_stock_restoration=saved.original_stock_restoration, remaining_delivery_note=note,
                net_stock_expense_change=net, financial_status=saved.financial_status,
                invoice_modified=False, customer_receipt_modified=False, fulfilment_hold_released=False)


def verify_previous(request, invoice):
    recorded = json.loads(request.stock_posting_evidence)
    route, selected = plans(request, invoice)
    verify_documents(request, invoice, recorded, False, route, selected)


def verify_documents(request, invoice, recorded, dispatch, route, selected):
    from . import fulfilment, permissions
    require(recorded.get("version") == 4 and recorded.get("completed_by") == request.completed_by
            and request.stock_correction_route == LABEL[route], "Invalid posting evidence.")
    company = frappe.get_doc("Company", invoice.company)
    issue = fulfilment.validate_stock_entry(request.stock_entry, request, permissions.STOCK_LINK,
                                             "Replacements", "Material Issue", not dispatch, len(request.items))
    submission.verify_entry_items(request, issue, *settings_for(request))
    issued = audit(issue, company)
    receipt = restored = None
    if route == RESTORE:
        require(recorded.get("restored_lines") == [
            [k, p["restore_qty"], p["stock_uom"]] for k, p in selected.items()
        ], "Recorded restoration allocation changed.")
        receipt = fulfilment.validate_stock_entry(request.original_stock_restoration, request,
                    permissions.RESTORATION_LINK, "Material Receipt", "Material Receipt", not dispatch, len(selected))
        verify_receipt_rows(receipt, receipt_rows(invoice, selected))
        restored = audit(receipt, company, True)
    else:
        require(not request.original_stock_restoration, "Unexpected original receipt.")
    value = restored["value"] if restored else 0
    require(issued == recorded["replacement"] and restored == recorded["restoration"]
            and abs(value - number(request.original_stock_restored_value)) < 0.005
            and abs(issued["value"] - number(request.replacement_stock_issued_value)) < 0.005
            and abs(issued["value"] - value - number(request.net_stock_expense_change)) < 0.005,
            "Stock or accounting evidence changed.")
    return issue, receipt


def manifest(request, invoice, recorded, dispatch):
    from . import history
    prior = history.before(invoice, request, lock=True)
    require(recorded.get("prior") == [d.name for d in prior], "Request sequence changed.")
    request._prior_flexible = prior
    route, selected = plans(request, invoice, replay=True)
    issue, receipt = verify_documents(request, invoice, recorded, dispatch, route, selected)
    posted_names(invoice, issue, receipt, prior)
    for old in prior:
        old_data = json.loads(old.stock_posting_evidence)
        old_route, old_selected = plans(old, invoice, replay=True, residual=request)
        verify_documents(old, invoice, old_data, dispatch, old_route, old_selected)
    all_rows = history.combined(prior + [request])
    items = selection.remaining_items(all_rows, invoice)
    items.extend(dict(item_code=r.replacement_item, qty=flt(r.verified_qty), uom=r.replacement_uom,
                      warehouse=r.replacement_warehouse) for r in all_rows.items)
    return dict(manifest_version=4, prior_requests=[d.name for d in prior], remaining_delivery_note=recorded.get("remaining_delivery_note"),
                replacement_request=request.name, sales_invoice=invoice.name, company=request.company,
                customer=request.customer, items=items, stock_entry=issue.name,
                original_stock_restoration=request.original_stock_restoration or None,
                stock_completed_by=request.completed_by, stock_completed_on=str(request.completed_on),
                stock_posting_completed=True, additional_stock_posting_required=False)
