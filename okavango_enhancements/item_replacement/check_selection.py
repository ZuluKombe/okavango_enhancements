"""Run with python check_selection.py. In-memory fixtures only, no site writes."""
import importlib
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj


class Record(Obj):
    def get(self, key, default=None):
        return getattr(self, key, default)

    def precision(self, key):
        return 3


def require(ok, message):
    if not ok:
        raise ValueError(message)


def module(name, **attrs):
    mod = types.ModuleType(name)
    vars(mod).update(attrs)
    sys.modules[name] = mod
    return mod


def setup():
    global app, frappe, movement, selection, stock, admission, restoration, api
    app = module("sandbox_app", __path__=[str(Path(__file__).parent)])
    frappe = module("frappe", db=Obj(), **{"_": lambda x: x})
    frappe.whitelist = lambda **kw: lambda f: f
    frappe.throw = lambda message, *args: require(False, message)
    module("frappe.utils", cint=lambda x: int(x or 0), today=None, now_datetime=None,
           flt=lambda x, *p: round(float(x or 0), *p) if p else float(x or 0))
    for n in ("stores", "permissions", "submission", "movement"):
        setattr(app, n, module("sandbox_app." + n, require=require))
    movement = app.movement
    selection, stock, admission, restoration, api = [
        importlib.import_module("sandbox_app." + name) for name in
        ("selection", "stock_correction", "admission", "restoration", "api")
    ]


class SelectionChecks(unittest.TestCase):
    def setUp(self):
        lines = [Record(name=k, qty=q, item_code="A", warehouse="W", uom="Box",
                        stock_uom="Each", conversion_factor=2, cost_center="C",
                        expense_account="COGS") for k, q in (("first", 5), ("second", 10))]
        self.inv = Record(name="SI", items=lines, company="OFL", docstatus=1,
                          currency="ZMW", is_return=0, is_pos=0,
                          custom_order_status="Ready", custom_actual_delivery_time=None)
        self.detail = Record(original_invoice_item="second", qty_to_replace=3,
                             original_qty=10, original_item="A",
                             original_warehouse="W", original_uom="Box")
        self.req = Record(items=[self.detail])
        self.ev = dict(sales_invoice="SI", company="OFL", order_status="Ready",
                       docstatus=1, update_stock=1, items=[])
        for line in lines:
            entry = Record(voucher_detail_no=line.name, voucher_no="SI", item_code="A",
                           warehouse="W", actual_qty=-2*line.qty,
                           stock_value_difference=-8*line.qty)
            self.ev["items"].append(dict(
                invoice_item_row=line.name, invoice_qty=line.qty, stock_qty=2*line.qty,
                invoice_warehouse="W", item_code="A", conversion_factor=2, stock_uom="Each",
                invoice_stock_deducted=2*line.qty, invoice_ledger_entries=[entry],
                movement_state="INVOICE_STOCK_DEDUCTED"))
        movement.inspect_invoice = lambda *args: self.ev
        frappe.db.get_value = lambda *args: 1
        frappe.db.count = lambda *args: 0
        frappe.db.exists = lambda *args: False
        frappe.get_cached_doc = frappe.get_doc = lambda dt, name: Record(
            disabled=0, is_stock_item=1, has_batch_no=0, has_serial_no=0,
            company=self.inv.company, is_group=0, account="Stock", default_currency="ZMW",
            enable_perpetual_inventory=1, root_type="Expense" if name=="COGS" else "Asset",
            account_type="Stock" if name=="Stock" else "")
        self.gl = [Record(name="1", account="COGS", debit=120, credit=0, cost_center="C", company="OFL"),
                   Record(name="2", account="Stock", debit=0, credit=120, cost_center="C", company="OFL")]
        frappe.get_all = lambda *a, **k: self.gl

    def plan(self, qty=3):
        result = stock.plan_row(self.ev, self.ev["items"][-1], "NOT_DISPATCHED", "PRESENT", qty)
        result["original_invoice_item"] = "second"
        return result

    def test_second_duplicate_sku(self):
        self.assertEqual(selection.selected(self.req, self.inv).name, "second")
        self.assertEqual([r["qty"] for r in selection.remaining_items(self.req, self.inv)], [5, 7])
        self.assertEqual(self.inv.items[1].qty, 10)

    def test_full(self):
        self.detail.qty_to_replace = 10
        self.assertEqual([r["qty"] for r in selection.remaining_items(self.req, self.inv)], [5])
        self.assertEqual(self.plan(10)["restore_qty"], 20)

    def test_invalid(self):
        for q in (0, -1, 11, 1.5, 1.00001, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                selection.validate_quantity(self.inv.items[1], q)

    def test_foreign(self):
        with self.assertRaises(ValueError):
            admission.validate_invoice(self.inv, "other", 1)

    def test_route(self):
        self.assertEqual(admission.validate_invoice(self.inv, "second", 3),
                         "RESTORE_ORIGINAL_AND_ISSUE_REPLACEMENT")
        self.assertEqual(self.plan()["restore_qty"], 6)
        self.assertEqual(self.plan()["historical_stock_value"], 24)

    def test_issue_only(self):
        self.ev["update_stock"] = 0
        for row in self.ev["items"]:
            row.update(movement_state="NO_DIRECT_STOCK_DEDUCTION",
                       invoice_ledger_entries=[], invoice_stock_deducted=0)
        self.assertEqual(admission.validate_invoice(self.inv, "second", 3), "REPLACEMENT_ISSUE_ONLY")
        self.assertEqual(self.plan()["restore_qty"], 0)

    def test_ofl_invoice_time(self):
        self.inv.company = self.ev["company"] = "Okavango Foods Limited"
        self.inv.custom_actual_delivery_time = self.ev["actual_delivery_time"] = "2026-12-12 06:00:00"
        self.inv.custom_order_status = self.ev["order_status"] = "Ordered"
        self.test_issue_only()

    def test_dispatch_protected(self):
        self.inv.company = self.ev["company"] = "Okavango Foods Limited"
        self.inv.custom_actual_delivery_time = self.ev["actual_delivery_time"] = "2026-12-12 06:00:00"
        for state in ("Dispatched", "Picked Up", "Delivered"):
            self.inv.custom_order_status = state
            with self.assertRaisesRegex(ValueError, "dispatch review"):
                admission.validate_invoice(self.inv)
        for state in ("DISPATCHED", "PARTIALLY_DISPATCHED", "UNKNOWN"):
            result = stock.plan_row(self.ev, self.ev["items"][0], state, "PRESENT", 1)
            self.assertNotIn(result["route"], admission.SUPPORTED_ROUTES)

    def test_gl(self):
        result = restoration.original_accounting(self.inv, self.plan())
        self.assertEqual(result["historical_value"], 24)
        self.gl[0].debit = 24
        with self.assertRaises(ValueError):
            restoration.original_accounting(self.inv, self.plan())

    def test_wrong_ledger(self):
        self.ev["items"][1]["invoice_ledger_entries"][0].voucher_detail_no = "first"
        with self.assertRaises(ValueError):
            admission.validate_invoice(self.inv)

    def test_existing_controls(self):
        for key, value in (("loyalty_amount", 1), ("is_return", 1),
                           ("custom_order_status", "Delivered"), ("smart_invoice_no", "X")):
            setattr(self.inv, key, value)
            with self.assertRaises(ValueError):
                admission.validate_invoice(self.inv)
            setattr(self.inv, key, None)

    def test_two_selections(self):
        self.req.items *= 2
        with self.assertRaises(ValueError):
            selection.selected(self.req, self.inv)

    def test_original_single_line(self):
        self.inv.items.pop(0)
        self.ev["items"].pop(0)
        self.detail.qty_to_replace = 10
        self.assertEqual(admission.validate_invoice(self.inv), self.plan(10)["route"])
        self.assertEqual(selection.remaining_items(self.req, self.inv), [])


if __name__ == "__main__":
    setup()
    unittest.main()
