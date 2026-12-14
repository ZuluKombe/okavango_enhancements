"""Run as a standalone process. No database, user or stock changes."""
import json
import sys
import unittest
from unittest.mock import patch
from types import SimpleNamespace as Obj

if __name__ == "__main__":
    import check_selection as fixtures
    fixtures.setup()
    import sandbox_app.order_delivery as rules
    from sandbox_app import selection
    from check_selection import Record as R


class Flow(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.frappe
        self.f.db.sql = lambda *a, **k: []
        self.f.db.get_value = lambda *a, **k: 1
        self.f.db.exists = lambda *a, **k: False
        self.f.flags = R()
        self.inv = R(name="008937", company="Okavango Foods Limited", docstatus=1,
                     customer="Test", is_return=0, update_stock=0, custom_actual_delivery_time=None,
                     custom_order_status="Ordered", items=[])
        self.so = R(name="SO", company=self.inv.company, customer="Test", status="Completed",
                    docstatus=1, skip_delivery_note=1, per_billed=100, per_delivered=0, items=[])
        self.note = R(company=self.inv.company, customer="Test", is_return=0, items=[],
                      name="DN", docstatus=1)
        for k, code, wh, qty in (("1","Platter","Pastry",2), ("2","Drink","Chiller",2),
                                 ("3","Salsa","Pastry",1)):
            data = dict(item_code=code, warehouse=wh, qty=qty, stock_qty=qty, uom="Each",
                        stock_uom="Each", conversion_factor=1, delivered_qty=0)
            self.inv.items.append(R(name=k, sales_order="SO", so_detail="s"+k, **data))
            self.so.items.append(R(name="s"+k, **data))
            self.note.items.append(R(name="d"+k, si_detail=k, so_detail="s"+k,
                                     against_sales_invoice="008937", against_sales_order="SO", **data))
        self.note.items[0].qty = self.note.items[0].stock_qty = 1
        self.req = R(sales_invoice="008937", name="REP", items=[R(original_invoice_item="1",
            original_item="Platter", original_qty=2, original_warehouse="Pastry", original_uom="Each",
            qty_to_replace=1)], stock_posting_evidence=json.dumps({"remaining_delivery_note":"DN"}))
        self.f.get_doc = lambda dt, key, **kw: self.so if dt == "Sales Order" else self.note
        self.entries = [R(voucher_no="DN", voucher_detail_no=r.name, item_code=r.item_code,
                          warehouse=r.warehouse, actual_qty=-r.qty, stock_value_difference=-10)
                        for r in self.note.items]
        fixtures.movement.ledger_entries = lambda *a: self.entries
        self.expected = {"1":1,"2":2,"3":1}

    def test_order_and_residual(self):
        rules.check_open(self.inv)
        self.assertEqual(rules.remainder(self.inv, self.req), self.expected)
        rules.validate_rows(self.note, self.inv, self.expected)
        self.assertEqual(self.inv.items[0].qty, 2)

    def test_invoice_time_on_remaining_note(self):
        self.inv.custom_actual_delivery_time = "2026-12-11 09:00:00"
        rules.validate_rows(self.note, self.inv, self.expected)
        self.inv.custom_order_status = "Picked Up"
        with self.assertRaises(ValueError):
            rules.validate_rows(self.note, self.inv, self.expected)

    def test_empty_remaining(self):
        self.inv.items = self.inv.items[:1]
        self.req.items[0].qty_to_replace = 2
        self.assertIsNone(rules.prepare_draft(self.inv, self.req))

    def test_foreign_row(self):
        self.inv.items[1].so_detail = "s1"
        with self.assertRaises(ValueError):
            rules.check_open(self.inv)

    def test_invalid_order(self):
        for field, bad in (("customer", "Other"), ("company", "Other"), ("skip_delivery_note",0),
                           ("per_billed",70), ("per_delivered",1), ("docstatus",2)):
            with patch.object(self.so, field, bad), self.assertRaises(ValueError):
                rules.check_open(self.inv)

    def test_existing_documents(self):
        for table in ("Sales Invoice Item", "Stock Reservation Entry", "Delivery Note Item"):
            self.f.db.sql = lambda sql, *a, **k: [("x",)] if table in sql else []
            with self.assertRaises(ValueError):
                rules.check_open(self.inv)

    def test_altered_draft(self):
        for field, bad in (("warehouse","Other"),("qty",2),("si_detail","2"),
                           ("item_code","Substitute"),("stock_qty",3),("so_detail","s2")):
            with patch.object(self.note.items[0],field,bad), self.assertRaises(ValueError):
                rules.validate_rows(self.note, self.inv, self.expected)

    def test_ledger(self):
        rules.verify_ledger(self.note)
        self.entries.pop()
        with self.assertRaises(ValueError):
            rules.verify_ledger(self.note)

    def test_duplicate_deduction(self):
        self.entries.append(self.entries[0])
        with self.assertRaises(ValueError):
            rules.verify_ledger(self.note)

    def test_release(self):
        with patch.object(rules,"linked_notes", return_value={"DN"}):
            self.assertEqual(rules.verify_residual(self.inv,self.req), "DN")
            self.note.docstatus = 0
            with self.assertRaises(ValueError):
                rules.verify_residual(self.inv,self.req)

    def test_competing_note(self):
        with patch.object(rules,"linked_notes", return_value={"DN","DN2"}), self.assertRaises(ValueError):
            rules.verify_residual(self.inv,self.req)

    def test_mapped_draft(self):
        mod = "erpnext.accounts.doctype.sales_invoice.sales_invoice"
        self.note.docstatus = 0
        for line in self.note.items:
            line.rate = line.base_rate = 5
        self.note.items[0].qty = self.note.items[0].stock_qty = 2
        self.note.check_permission = self.note.run_method = lambda *a: None
        self.note.insert = lambda: self.assertIs(self.f.flags.replacement_remaining_draft, self.note)
        with patch.dict(sys.modules,{mod: Obj(make_delivery_note=lambda name: self.note)}),                 patch.object(rules,"linked_notes",return_value={"DN"}):
            self.assertEqual(rules.prepare_draft(self.inv,self.req), "DN")
            self.assertEqual([r.qty for r in self.note.items], [1,2,1])
            self.assertIsNone(self.f.flags.replacement_remaining_draft)

    def test_submit_guard(self):
        from sandbox_app import api, submission
        self.inv.check_permission = self.req.check_permission = lambda perm: None
        self.f.session = R(user="Stores")
        self.f.db.exists = lambda *args: True
        self.req.__dict__.update(company=self.inv.company, customer="Test", docstatus=0,
            replacement_status="Completed", fulfilment_status="Not Released",
            stock_correction_route="Replacement Issue Only", confirmed_by="Agent", stock_entry="SE")
        self.f.get_doc = lambda dt, key, **kw: {
            "Sales Order": self.so, "Sales Invoice": self.inv, api.DOCTYPE: self.req}[dt]
        active = [R(name="REP", sales_invoice="008937")]
        with patch.object(submission, "require_store_company", create=True), \
                patch.object(api, "feature_enabled", return_value=True), \
                patch.object(rules, "linked_notes", return_value={"DN"}):
            rules.guard_note(self.note, "before_submit", active)
            rules.guard_note(self.note, "on_submit", active)
            self.f.session.user = "Agent"
            with self.assertRaises(ValueError):
                rules.guard_note(self.note, "before_submit", active)
            self.f.session.user = "Stores"
            self.note.name = "another"
            with self.assertRaises(ValueError):
                rules.guard_note(self.note, "before_submit", active)

    def test_partial_order(self):
        self.so.items[0].delivered_qty = 1
        with self.assertRaises(ValueError):
            rules.check_open(self.inv)


if __name__ == "__main__":
    unittest.main()
