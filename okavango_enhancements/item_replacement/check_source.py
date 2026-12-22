"""Standalone tests using the V2 in-memory Frappe fixtures."""
import unittest
from contextlib import nullcontext
from unittest.mock import Mock

if __name__ == "__main__":
    import check_selection as fixture
    fixture.setup()
    from check_selection import Record as R
    import frappe.utils as utils
    utils.get_datetime = lambda v: v
    import sandbox_app as app
    from sandbox_app import warehouse_choice as wc, api
    fixture.module("sandbox_app.order_delivery", check_open=Mock())


class Source(unittest.TestCase):
    def setUp(self):
        f = fixture.frappe
        f.session = R(user="Stores")
        f.flags = R()
        self.bin = dict(actual_qty=10, reserved_qty=3, valuation_rate=2, stock_value=20, warehouse="Cold")
        f.db.sql = Mock(return_value=[self.bin])
        f.get_cached_doc = lambda *args: {"expense": "E", "cost": "C"}
        self.inv = R(name="SI", company="OFL", customer="X", docstatus=1, is_return=0,
                     update_stock=0, check_permission=Mock())
        self.row = R(replacement_warehouse=None, replacement_item="B", replacement_uom="Nos",
                     replacement_qty=1, original_warehouse="Cold")
        self.req = R(name="REP", docstatus=0, customer="X", customer_confirmed=1,
                     sales_invoice="SI", company="OFL", replacement_status="Pending Stores",
                     stock_entry="STE", confirmed_by="Care", physical_verification_complete=0,
                     invoice_update_stock=0, items=[self.row], check_permission=Mock(),
                     reload=Mock(), save=Mock())
        self.line = R(s_warehouse="Pastry", valuation_rate=2, item_code="B", t_warehouse=None,
                      conversion_factor=1, qty=1, transfer_qty=1, expense_account="E",
                      cost_center="C", uom="Nos", stock_uom="Nos")
        self.doc = R(name="STE", docstatus=0, sales_invoice_no="SI", link="REP",
                     company="OFL", modified="now", items=[self.line], check_permission=Mock(),
                     save=Mock(side_effect=self.price))
        f.get_doc = lambda dt, name, **kwargs: {"STE":self.doc,"SI":self.inv,"REP":self.req}[name]
        app.stores.validate_warehouse = Mock()
        app.automatic_draft = R(LINK_FIELD="link", ACCOUNTING_FIELDS={"OFL": ("expense","cost")})
        app.withdrawal = R(get_linked_draft=Mock(return_value=self.doc))
        app.atomic_stock = R(posting_transaction=nullcontext)
        app.submission.require_store_company = Mock()
        api.feature_enabled = lambda _: True
        api.DRAFT_FLOW_READY = True

    def price(self):
        self.assertIs(fixture.frappe.flags.okavango_source_entry,self.doc)
        self.assertEqual(self.line.valuation_rate,0)
        self.line.valuation_rate = 4

    def run_save(self):
        return wc.save_source("STE","Cold","now")

    def test_two_sources(self):
        from copy import deepcopy
        self.req.items.append(deepcopy(self.row))
        self.doc.items.append(deepcopy(self.line))
        wc.save_source("STE", expected_modified="now", sources=["Cold", "Pastry"])
        self.assertEqual([r.replacement_warehouse for r in self.req.items], ["Cold", "Pastry"])
        self.assertEqual([r.s_warehouse for r in self.doc.items], ["Cold", "Pastry"])

    def test_joint_shortage(self):
        from copy import deepcopy
        self.req.items.append(deepcopy(self.row))
        self.doc.items.append(deepcopy(self.line))
        self.bin.update(actual_qty=1, reserved_qty=3)
        with self.assertRaises(ValueError):
            wc.save_source("STE", expected_modified="now", sources=["Cold", "Cold"])
        self.doc.save.assert_not_called()

    def test_save(self):
        self.assertEqual(self.run_save(),"REP")
        self.assertEqual(self.line.s_warehouse,"Cold")
        self.assertEqual(self.row.replacement_warehouse,"Cold")
        self.assertEqual(self.row.verified_qty,0)
        self.assertIn("FOR UPDATE",fixture.frappe.db.sql.call_args.args[0])
        self.assertIsNone(fixture.frappe.flags.okavango_source_entry)
        self.assertIsNone(fixture.frappe.flags.okavango_source_request)

    def test_confirm_same(self):
        self.line.s_warehouse = "Cold"
        self.run_save()
        self.doc.save.assert_not_called()
        self.req.save.assert_called_once()

    def test_invalid(self):
        for obj, field, bad in [(self.doc,"sales_invoice_no",None),(self.doc,"modified","later"),
                                (self.req,"confirmed_by","Stores"),(self.req,"physical_verification_complete",1),
                                (self.req,"stock_entry","OTHER"),(self.line,"qty",2),
                                (self.line,"expense_account","other"),(self.line,"item_code","A"),
                                (self.line,"t_warehouse","Cold"),(self.inv,"update_stock",1)]:
            with self.subTest(field=field):
                saved = getattr(obj,field)
                setattr(obj,field,bad)
                with self.assertRaises(ValueError):
                    self.run_save()
                setattr(obj,field,saved)
        self.doc.save.assert_not_called()

    def test_reserved(self):
        self.bin.update(actual_qty=2700,reserved_qty=40705)
        self.assertEqual(self.run_save(), "REP")

    def test_actual_shortage(self):
        self.bin.update(actual_qty=0, reserved_qty=40705)
        with self.assertRaises(ValueError):
            self.run_save()

    def test_reserved_candidate(self):
        self.bin.update(actual_qty=10, reserved_qty=100)
        self.assertEqual(
            wc.check_candidate(
                R(name="B"), 10, self.inv, R(warehouse="Cold")
            ),
            "Cold"
        )

    def test_no_permission(self):
        app.submission.require_store_company.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            self.run_save()

    def test_failure_cleanup(self):
        self.doc.save.side_effect = ValueError
        with self.assertRaises(ValueError):
            self.run_save()
        self.assertIsNone(fixture.frappe.flags.okavango_source_entry)
        self.req.save.assert_not_called()

    def test_candidate(self):
        self.assertEqual(wc.check_candidate(R(name="B"),1,self.inv,R(warehouse="Other")),"Cold")
        self.bin.update(valuation_rate=0)
        with self.assertRaises(ValueError):
            wc.check_candidate(R(name="B"),1,self.inv,R(warehouse="Cold"))


if __name__ == "__main__":
    unittest.main()
