"""One selected Sales Invoice Item per request. Never identify a row by SKU."""
import math
from decimal import Decimal

import frappe
from frappe.utils import flt

from .submission import require


def find_line(invoice, key):
    matches = [line for line in invoice.items if key and line.name == key]
    require(len(matches) == 1, "Select a line from this invoice.")
    return matches[0]


def validate_quantity(line, quantity):
    qty = flt(quantity)
    require(qty == flt(qty, line.precision("qty")),
            "Use the original invoice quantity precision.")
    factor = flt(line.conversion_factor)
    require(
        all(math.isfinite(n) and n > 0 for n in (qty, factor, flt(line.qty)))
        and qty <= flt(line.qty),
        "Enter a positive quantity up to the selected line quantity."
    )
    for unit, amount in (
        (line.uom, Decimal(str(qty))),
        (line.stock_uom, Decimal(str(qty)) * Decimal(str(factor))),
    ):
        require(bool(unit), "Original unit of measure is missing.")
        if frappe.db.get_value("UOM", unit, "must_be_whole_number"):
            require(amount == amount.to_integral_value(),
                    f"Original quantity must be a whole number in {unit}.")
    return qty


def selected(request, invoice):
    require(len(request.items) == 1, "Select one invoice line per request.")
    return original_for(request.items[0], invoice)


def original_for(detail, invoice):
    line = find_line(invoice, detail.original_invoice_item)
    require(
        line.item_code == detail.original_item
        and line.uom == detail.original_uom
        and line.warehouse == detail.original_warehouse
        and flt(line.qty) == flt(detail.original_qty),
        "Original invoice line changed. Reload the invoice."
    )
    validate_quantity(line, detail.qty_to_replace)
    return line


def remaining_items(request, invoice):
    amounts = allocations(request, invoice)
    result = []
    charges = service_ids(invoice)
    for line in invoice.items:
        if line.name in charges:
            continue
        qty = Decimal(str(line.qty))
        qty -= amounts.get(line.name, 0)
        if qty > 0:
            result.append(dict(item_code=line.item_code, qty=float(qty),
                               uom=line.uom, warehouse=line.warehouse))
    return result


def allocations(request, invoice):
    """Each split consumes its share in invoice UOM, independent of substitute UOM."""
    require(bool(request.items), "Select at least one replacement.")
    amounts = {}
    for detail in request.items:
        line = original_for(detail, invoice)
        total = amounts.get(line.name, Decimal(0)) + Decimal(str(detail.qty_to_replace))
        require(total <= Decimal(str(line.qty)),
                f"Combined replacement exceeds invoiced quantity for {line.item_code}.")
        amounts[line.name] = total
    return amounts


def service_ids(invoice):
    """Leave simple non-stock service charges on the bill and out of stock documents."""
    return {line.name for line in invoice.items
            if not line.get("warehouse") and not line.get("sales_order")
            and not line.get("so_detail") and not line.get("delivery_note")
            and not line.get("dn_detail") and not line.get("delivered_by_supplier")
            and not frappe.get_cached_doc("Item", line.item_code).is_stock_item
            and not frappe.db.exists("Product Bundle", {"new_item_code": line.item_code})}
