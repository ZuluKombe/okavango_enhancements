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
    detail = request.items[0]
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
    source = selected(request, invoice)
    delta = Decimal(str(request.items[0].qty_to_replace))
    result = []
    for line in invoice.items:
        qty = Decimal(str(line.qty))
        if line.name == source.name:
            qty -= delta
        if qty > 0:
            result.append(dict(item_code=line.item_code, qty=float(qty),
                               uom=line.uom, warehouse=line.warehouse))
    return result
