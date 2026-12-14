"""Standalone V4 fixtures. No connection to an ERP site."""
from copy import deepcopy
import json
import unittest
from unittest.mock import Mock, patch

if __name__ == "__main__":
    import check_selection as base
    base.setup()
    from check_selection import Record as R
    from sandbox_app import flexible as v, history, order_delivery as od, selection
    import sandbox_app as pkg


class Flexible(unittest.TestCase):
    def setUp(self):
        self.f = base.frappe
        self.f.db.get_value = lambda *a: 1
        self.f.db.exists = lambda *a: False
        self.f.get_cached_doc = lambda *a: R(is_stock_item=1, is_sales_item=1, stock_uom="Nos",
                                               disabled=0, has_batch_no=0, has_serial_no=0, account="Stock")
        self.invoice = R(name="SI", company="OFL", customer="C", update_stock=0, items=[
            R(name=key, item_code="Samosa", qty=qty, warehouse="Pastry", uom="Nos",
              stock_uom="Nos", conversion_factor=1) for key, qty in (("a",50), ("b",10))])
        self.req = R(name="REP", company="OFL", customer="C", sales_invoice="SI", docstatus=0,
                     invoice_update_stock=0, items=[], stock_entry="SE", original_stock_restoration=None,
                     replacement_status="Completed", fulfilment_status="Not Released", fulfilment_manifest="",
                     fulfilment_released_by=None, fulfilment_handover_by=None, financial_status="Not Assessed",
                     credit_note=None, replacement_invoice=None, reconciliation_journal=None,
                     confirmed_by="Agent", completed_by="Stores", physically_verified_by="Stores",
                     physical_verification_complete=1, stock_posting_evidence=json.dumps({"version":4,"prior":[]}))
        for k, share, code, qty in [("a",20,"Beef",20),("a",15,"Roll",15),("a",15,"Pie",15),("b",2,"Pie",1)]:
            self.req.items.append(R(original_invoice_item=k, original_item="Samosa", original_warehouse="Pastry",
                original_qty=50 if k=="a" else 10, original_uom="Nos", qty_to_replace=share,
                replacement_item=code, replacement_qty=qty, verified_qty=qty, replacement_uom="Nos",
                replacement_warehouse="Pastry", dispatch_state="NOT_DISPATCHED",
                original_physical_stock_state="PRESENT", physical_verification_evidence="UAT"))
        self.ev = dict(docstatus=1, sales_invoice="SI", update_stock=0, order_status="Ready", items=[
            dict(invoice_item_row=r.name, item_code=r.item_code, invoice_qty=r.qty, stock_qty=r.qty,
                 stock_uom="Nos", conversion_factor=1, invoice_warehouse=r.warehouse,
                 movement_state="NO_DIRECT_STOCK_DEDUCTION") for r in self.invoice.items])
        base.movement.inspect_invoice = lambda *a,**kw:self.ev

    def test_same_sku_distinct_lines(self):
        self.assertEqual(od.remainder(self.invoice,self.req), {"b":8})
        self.assertEqual(selection.remaining_items(self.req,self.invoice)[0]["qty"],8)
        self.assertEqual(v.quantities(self.req)["Pie","Pastry"],16)

    def test_split_overflow(self):
        self.req.items[2].qty_to_replace = 16
        with self.assertRaises(ValueError):
            selection.allocations(self.req,self.invoice)

    def test_multiple_sources(self):
        self.req.items[-1].replacement_warehouse = "Cold"
        self.assertEqual(v.quantities(self.req)["Pie","Cold"],1)
        self.assertEqual(v.plans(self.req,self.invoice)[0],v.ISSUE)

    def test_partial_verification(self):
        self.req.items[-1].verified_qty = 0
        with self.assertRaises(ValueError):
            v.plans(self.req,self.invoice)

    def test_conflicting_states(self):
        self.req.items[1].original_physical_stock_state = "UNAVAILABLE"
        with self.assertRaises(ValueError):
            v.plans(self.req,self.invoice)

    def test_restore_once(self):
        self.invoice.update_stock = self.req.invoice_update_stock = self.ev["update_stock"] = 1
        for line in self.ev["items"]:
            q = line["invoice_qty"]
            line.update(movement_state="INVOICE_STOCK_DEDUCTED", invoice_stock_deducted=q,
                invoice_ledger_entries=[R(voucher_detail_no=line["invoice_item_row"], voucher_no="SI",
                item_code="Samosa", warehouse="Pastry", actual_qty=-q, stock_value_difference=-4*q)])
        route, result = v.plans(self.req,self.invoice)
        self.assertEqual(route, v.RESTORE)
        self.assertEqual([(p["original_invoice_item"],p["restore_qty"],p["historical_stock_value"])
                          for p in result.values()], [("a",50,200),("b",2,8)])

    def test_loyalty(self):
        self.invoice.loyalty_program = "Test"
        self.f.get_all = Mock(return_value=[])
        self.assertTrue(v.admission.loyalty_clear(self.invoice))
        self.f.get_all = Mock(return_value=[{"loyalty_points": 7}])
        self.assertFalse(v.admission.loyalty_clear(self.invoice))

    def test_zero_entry(self):
        self.invoice.loyalty_program = "Proper Mbasela"
        self.f.get_all = Mock(return_value=[{"loyalty_points": 0}])
        self.assertTrue(v.admission.loyalty_clear(self.invoice))
        self.assertEqual(self.f.get_all.call_args.kwargs["filters"],
                         {"invoice": "SI", "docstatus": ["!=", 2]})

    def test_offsetting_or_incomplete_entries(self):
        self.invoice.loyalty_program = "Rewards"
        for amounts in ([5, -5], [-1], [None], [0, 1]):
            self.f.get_all = Mock(return_value=[{"loyalty_points": n} for n in amounts])
            self.assertFalse(v.admission.loyalty_clear(self.invoice))

    def test_redemption_with_zero_entry(self):
        self.invoice.redeem_loyalty_points = 1
        self.invoice.loyalty_program = "Rewards"
        self.f.get_all = Mock(return_value=[{"loyalty_points": 0}])
        self.assertFalse(v.admission.loyalty_clear(self.invoice))

    def test_other_company_with_actual_time(self):
        self.invoice.company = "Okavango Catering Limited"
        self.invoice.docstatus = 1
        self.invoice.is_return = self.invoice.is_pos = 0
        self.invoice.custom_order_status = "Ordered"
        self.invoice.custom_actual_delivery_time = "2026-12-12 06:00:00"
        with self.assertRaisesRegex(ValueError, "Actual Delivery Time"):
            v.admission.validate_invoice(self.invoice)

    def test_service_exclusion(self):
        self.invoice.items.append(R(name="svc", item_code="Fee", warehouse=None, qty=1))
        self.f.get_cached_doc = lambda *a:R(is_stock_item=0)
        self.assertEqual(od.remainder(self.invoice,self.req), {"b":8})

    def test_followup_revises_only_residual(self):
        self.req.stock_posting_evidence = json.dumps({"remaining_delivery_note":"D"})
        second = deepcopy(self.req)
        second.items = second.items[-1:]
        line = R(si_detail="b", qty=8, conversion_factor=1, rate=5, base_rate=5)
        note = R(name="D",docstatus=0,items=[line],save=Mock(),reload=Mock(),
                 check_permission=Mock(),run_method=Mock())
        self.f.flags = R()
        self.f.get_doc = lambda *a, **kw:note
        with patch.object(od,"linked_notes",return_value={"D"}), patch.object(od,"validate_rows"):
            self.assertEqual(history.revise(self.invoice,[self.req],second),"D")
            self.assertEqual((line.qty,line.stock_qty,line.amount),(6,6,30))
            note.save.assert_called_once()
            note.docstatus = 1
            with self.assertRaises(ValueError):
                history.revise(self.invoice,[self.req],second)

    def test_followup(self):
        second = deepcopy(self.req)
        second.name = "REP2"
        second.items = second.items[-1:]
        second.items[0].qty_to_replace = 8
        with patch.object(history,"active",return_value=[self.req,second]):
            self.assertEqual(history.before(self.invoice,second),[self.req])
            with self.assertRaises(ValueError):
                history.before(self.invoice,self.req)
            second.items[0].qty_to_replace = 9
            with self.assertRaises(ValueError):
                history.before(self.invoice,second)

    def test_block_prior_release(self):
        for state in ("Ready for Dispatch","Dispatched","Picked Up"):
            self.req.fulfilment_status = state
            with self.assertRaises(ValueError):
                history.validate(self.invoice,[self.req])

    def test_block_old_posting(self):
        self.req.stock_posting_evidence = "{}"
        with self.assertRaises(ValueError):
            history.validate(self.invoice,[self.req])

    def test_combined_ledger(self):
        entry = R(name="SE",docstatus=1,company="OFL",items=[
            R(name=k,item_code="Pie",s_warehouse="Pastry",transfer_qty=q,
              cost_center="C",expense_account="Expense") for k,q in (("x",15),("y",1))])
        stock = [R(name=r.name,voucher_detail_no=r.name,item_code="Pie",warehouse="Pastry",
                   company="OFL",is_cancelled=0,actual_qty=-r.transfer_qty,
                   stock_value_difference=-2*r.transfer_qty) for r in entry.items]
        gl = [R(name=k,company="OFL",is_cancelled=0,account=k,cost_center="C",
                debit=d,credit=c) for k,d,c in (("Stock",0,32),("Expense",32,0))]
        pkg.combined_posting = base.module("sandbox_app.combined_posting", ledger=lambda dt,*a:gl if dt=="GL Entry" else stock)
        company = R(name="OFL")
        self.assertEqual(v.audit(entry,company)["value"],32)
        gl[0].credit=31
        with self.assertRaises(ValueError):
            v.audit(entry,company)
        gl[0].credit=32
        stock.append(stock[0])
        with self.assertRaises(ValueError):
            v.audit(entry,company)

    def test_balances(self):
        old = dict(actual_qty=20,stock_value=40,valuation_rate=2,reserved_qty=1)
        new = dict(old, actual_qty=4,stock_value=8)
        evidence = [dict(stock=[["id","x","Pie","W",-15,-30],["id2","y","Pie","W",-1,-2]])]
        with patch.object(v,"bin_position",return_value=new):
            v.verify_balances({("Pie","W"):old},evidence)
            new["reserved_qty"] = 0
            with self.assertRaises(ValueError):
                v.verify_balances({("Pie","W"):old},evidence)


if __name__ == "__main__":
    unittest.main()
