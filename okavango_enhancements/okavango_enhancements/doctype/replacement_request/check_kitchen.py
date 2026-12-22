"""Run standalone. No database or site writes."""
from types import SimpleNamespace as NS, ModuleType
from unittest.mock import Mock
import sys
import unittest


class Row(NS):
    def get(self, k, default=None):
        return getattr(self, k, default)

    def set(self, k, v):
        setattr(self, k, v)

    def update(self, d):
        vars(self).update(d)

    def append(self, k, d):
        getattr(self, k).append(Row(**d))


def fail(message):
    raise ValueError(message)


def number(x, p=None):
    return round(float(x or 0), p) if p else float(x or 0)


if __name__ == "__main__":
    f = sys.modules["frappe"] = ModuleType("frappe")
    f.throw = fail
    f.whitelist = lambda: lambda fn: fn
    sys.modules["frappe.model.document"] = NS(Document=Row)
    sys.modules["frappe.utils"] = NS(cint=lambda x:int(x or 0), flt=number)
    import replacement_request as rr


class Kitchen(unittest.TestCase):
    def setUp(self):
        self.inv = Row(items=[Row(name=str(i), item_name=c, item_code=c, qty=25, stock_qty=25,
            conversion_factor=1, stock_uom="Nos", uom="Nos", warehouse="Pastry - OFL")
            for i,c in enumerate(["FG-PAS-265","FG-PAS-259","FG-PAS-255"])])
        self.rows = [Row(invoice_row=str(i), replace_item=int(i<2), replace_qty=25 if i<2 else 0,
                         replacement_item=c, replacement_qty=25 if i<2 else 0)
                     for i,c in enumerate(["FG-PAS-260","FG-PAS-268",None])]
        f.db = Row(sql=Mock(side_effect=lambda q,*a,**k: [("Ordered",)] if "custom_order_status" in q else ([Row(actual_qty=10000, valuation_rate=3, stock_value=30000)] if "tabBin" in q else [])), exists=Mock(return_value=False),
            get_value=lambda dt,*a,**kw: {"UOM":1,"Stock Entry Type":"Repack","Sales Invoice":1,"Bin":3}[dt])
        f.get_cached_doc = lambda dt,c: Row(stock_uom="Nos", disabled=0, has_variants=0,
            is_stock_item=1,item_name=c,description=c, cost_center="CC",stock_adjustment_account="GL")
        f.get_meta = lambda dt:Row(has_field=lambda k: True)
        f.flags = Row()
        f.session = Row(user="Stores")
        f.get_roles = lambda:["Stock User"]
        self.req = Row(name="RR-1",company=rr.OFL,sales_invoice="SI",items=self.rows,docstatus=1,
                       db_set=Mock(),owner="Kitchen",submitted_by="Kitchen",reason="Test",repack_entry="SE")
        self.d = Row(docstatus=0,items=[],insert=Mock(),name="SE",is_new=lambda:False,
                     get_doc_before_save=lambda:None,work_order=None,from_bom=0)
        f.get_doc = lambda *a,**kw:self.req
        f.new_doc = lambda dt:self.d
        rr.validate_lines(self.rows,self.inv)

    def price(self, rates=(3, 4)):
        d = self.d
        rr.seed_rates(d)
        d.precision = lambda field: 2
        for r in d.items:
            r.precision = d.precision
        for r, rate in zip([r for r in d.items if r.s_warehouse], rates):
            r.basic_rate = rate
            r.basic_amount = round(rate*r.transfer_qty, 2)

        def update():
            for r in d.items:
                r.amount = r.basic_amount
                r.valuation_rate = r.basic_rate

        def totals():
            d.total_incoming_value = sum(r.amount for r in d.items if r.t_warehouse)
            d.total_outgoing_value = sum(r.amount for r in d.items if r.s_warehouse)
            d.value_difference = d.total_incoming_value - d.total_outgoing_value

        d.update_valuation_rate = update
        d.set_total_incoming_outgoing_value = totals
        d.set_total_amount = Mock()
        rr.guard_repack(d, "validate")

    def post(self,direction=None,swap=False,change=False):
        rr.create_repack(self.req)
        self.d.set(rr.DIRECTION,direction)
        self.d.get_doc_before_save = lambda:self.d
        for line in self.d.items:
            line.is_scrap_item=0
            if swap:
                line.s_warehouse,line.t_warehouse=line.t_warehouse,line.s_warehouse
                line.is_finished_item=int(bool(line.t_warehouse))
        if change:
            self.d.items[0].transfer_qty+=1
        if len(self.d.items) > 2:
            self.price()
        rr.guard_repack(self.d,"before_submit")

    def test_one_draft_two_pairs(self):
        rr.create_repack(self.req)
        self.d.insert.assert_called_once_with(ignore_permissions=True)
        self.assertEqual((self.d.docstatus,self.d.purpose,len(self.d.items),self.d.get(rr.DIRECTION)),(0,"Repack",4,rr.REVERSE))
        self.req.db_set.assert_called_once_with("repack_entry","SE",update_modified=False)

    def test_forward(self): self.assertRaisesRegex(ValueError, "consume substitutes", self.post, rr.FORWARD)
    def test_reverse(self): self.post(rr.REVERSE)
    def test_missing_direction(self): self.assertRaises(ValueError,self.post)
    def test_direction_conflict(self): self.assertRaises(ValueError,self.post,rr.REVERSE,True)
    def test_changed_quantity(self): self.assertRaises(ValueError,self.post,rr.REVERSE,False,True)
    def test_same_actor(self):
        f.session.user="Kitchen"
        self.assertRaises(ValueError,self.post,rr.REVERSE)
    def test_no_stores_role(self):
        f.get_roles=lambda:[]
        self.assertRaises(ValueError,self.post,rr.REVERSE)
    def test_excess(self):
        self.rows[0].replace_qty=26
        self.assertRaises(ValueError,rr.validate_lines,self.rows,self.inv)

    def split_rows(self):
        self.inv.items[0].qty = self.inv.items[0].stock_qty = 50
        self.rows[0].replace_qty = self.rows[0].replacement_qty = 25
        self.rows.append(Row(invoice_row="0", replace_item=1, replace_qty=25,
                             replacement_item="FG-PAS-269", replacement_qty=25))

    def test_split_allowed(self):
        self.split_rows()
        rr.validate_lines(self.rows, self.inv)
        rr.check_previous(self.req)
        rr.create_repack(self.req)
        self.price((3, 4, 5))
        self.assertEqual(self.d.value_difference, 0)
        self.assertEqual(sum(r.qty for r in self.d.items if r.t_warehouse and
                             r.item_code == self.rows[0].item_code), 50)

    def consolidated_case(self, quantities, substitutes=None):
        self.inv.items[0].qty = self.inv.items[0].stock_qty = 50
        self.rows[1].replace_item = 0
        self.rows[1].replace_qty = self.rows[1].replacement_qty = 0
        self.rows[1].replacement_item = None
        self.rows[0].replace_qty = self.rows[0].replacement_qty = quantities[0]
        for i, qty in enumerate(quantities[1:]):
            self.rows.append(Row(invoice_row="0", replace_item=1, replace_qty=qty,
                                 replacement_item=substitutes[i] if substitutes else "SUB-" + str(i),
                                 replacement_qty=qty))
        rr.validate_lines(self.rows, self.inv)
        rr.check_previous(self.req)
        rr.create_repack(self.req)
        self.d.get_doc_before_save = lambda: self.d
        for row in self.d.items:
            row.is_scrap_item = 0
        self.price(tuple(range(3, 3 + len(quantities))))
        return self.d

    def cupcake_case(self, quantities):
        self.inv.items[0].item_code = "FG-PAS-255"
        self.inv.items[2].item_code = "FG-PAS-260"
        self.rows[0].replacement_item = "FG-PAS-262"
        return self.consolidated_case(quantities, ("FG-PAS-265", "FG-PAS-270"))

    def test_cupcakes_partial(self):
        d = self.cupcake_case((15, 15))
        self.assertEqual([(r.item_code, r.transfer_qty) for r in d.items],
                         [("FG-PAS-255", 30), ("FG-PAS-262", 15), ("FG-PAS-265", 15)])
        self.assertEqual(self.inv.items[0].qty - d.items[0].transfer_qty, 20)
        self.assertEqual(d.value_difference, 0)
        rr.guard_repack(d, "before_submit")

    def test_cupcakes_three_way(self):
        d = self.cupcake_case((20, 15, 15))
        self.assertEqual([(r.item_code, r.transfer_qty) for r in d.items],
                         [("FG-PAS-255", 50), ("FG-PAS-262", 20),
                          ("FG-PAS-265", 15), ("FG-PAS-270", 15)])
        self.assertEqual(d.value_difference, 0)
        rr.guard_repack(d, "before_submit")

    def test_cupcakes_excess(self):
        with self.assertRaisesRegex(ValueError, "Combined replacement quantity exceeds"):
            self.cupcake_case((30, 30))
        self.d.insert.assert_not_called()

    def test_consolidated_two_substitutes(self):
        d = self.consolidated_case((25, 25))
        self.assertEqual(len(d.items), 3)
        targets = [r for r in d.items if r.t_warehouse]
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0].item_code, self.rows[0].item_code)
        self.assertEqual(targets[0].transfer_qty, 50)
        self.assertEqual(targets[0].basic_rate, 3.5)
        self.assertEqual(d.total_incoming_value, 175)
        self.assertEqual(d.total_outgoing_value, 175)
        self.assertEqual(d.value_difference, 0)
        rr.guard_repack(d, "before_submit")

    def test_consolidated_three_substitutes(self):
        d = self.consolidated_case((20, 20, 10))
        self.assertEqual(len(d.items), 4)
        self.assertEqual([r.transfer_qty for r in d.items if r.t_warehouse], [50])
        self.assertEqual(d.total_incoming_value, 190)
        self.assertEqual(d.value_difference, 0)
        rr.guard_repack(d, "before_submit")

    def test_consolidated_partial(self):
        d = self.consolidated_case((25, 15))
        self.assertEqual([r.transfer_qty for r in d.items if r.t_warehouse], [40])
        rr.guard_repack(d, "before_submit")

    def test_consolidated_quantity_tampering(self):
        d = self.consolidated_case((25, 25))
        d.items[0].transfer_qty += 1
        self.assertRaises(ValueError, rr.guard_repack, d, "before_submit")

    def test_consolidated_value_tampering(self):
        d = self.consolidated_case((25, 25))
        d.items[0].amount += 1
        self.assertRaises(ValueError, rr.guard_repack, d, "before_submit")

    def test_consolidated_same_actor(self):
        d = self.consolidated_case((25, 25))
        f.session.user = "Kitchen"
        self.assertRaises(ValueError, rr.guard_repack, d, "before_submit")

    def test_split_excess(self):
        self.split_rows()
        self.rows[-1].replace_qty = 26
        self.assertRaisesRegex(ValueError, "Combined replacement", rr.validate_lines, self.rows, self.inv)

    def test_split_prior_excess(self):
        self.split_rows()
        rr.validate_lines(self.rows, self.inv)
        self.history([self.prior(0, 1)])
        self.assertRaisesRegex(ValueError, "already cover", rr.check_previous, self.req)
    def history(self, rows=(), status="Ordered", link=None):
        def query(sql, *args, **kwargs):
            if "tabBin" in sql:
                return [Row(actual_qty=10000, valuation_rate=3, stock_value=30000)]
            if "custom_order_status" in sql:
                return [(status,)]
            if "tabReplacement Request" in sql:
                self.assertIn("p.docstatus=1", sql)
                self.assertIn("FOR UPDATE", sql)
                return rows
            self.assertIn("docstatus=1", sql)
            return [("DN",)] if link and link in sql else []
        f.db.sql.side_effect = query

    def prior(self, idx, qty):
        return Row(name="RR-old", invoice_row=str(idx), replace_qty=qty,
                   replacement_item=self.rows[idx].replacement_item, replacement_qty=qty)

    def test_prior_submission(self):
        self.history([self.prior(0, 1)])
        self.assertRaisesRegex(ValueError, "already cover", rr.check_previous, self.req)

    def test_identical_reordered(self):
        self.history([self.prior(1, 5), self.prior(0, 5)])
        for row in self.rows[:2]:
            row.replace_qty = row.replacement_qty = 5
        self.assertRaisesRegex(ValueError, "identical", rr.check_previous, self.req)

    def test_remaining_allowed(self):
        self.history([self.prior(0, 5)])
        self.rows[0].replace_qty = 20
        rr.check_previous(self.req)

    def test_after_cancellation(self):
        self.history()
        rr.check_previous(self.req)

    def test_delivery_links(self):
        for link in ("against_sales_invoice", "d.si_detail", "d.parent=i.delivery_note", "d.so_detail"):
            self.history(link=link)
            self.assertRaisesRegex(ValueError, "Submitted delivery", rr.check_previous, self.req)

    def test_delivery_after_draft(self):
        self.history(link="against_sales_invoice")
        self.assertRaisesRegex(ValueError, "Submitted delivery", self.post, rr.REVERSE)

    def test_dispatched(self):
        self.history(status="Dispatched")
        self.assertRaisesRegex(ValueError, "dispatched", rr.check_previous, self.req)

    def test_duplicate(self):
        f.db.exists.return_value=True
        self.assertRaises(ValueError,rr.create_repack,self.req)
    def test_invalid_uom(self):
        self.rows[0].replacement_qty=0.5
        self.assertRaises(ValueError,rr.validate_lines,self.rows,self.inv)
    def test_partial(self):
        self.rows[0].replace_qty=5
        self.rows[0].replacement_qty=3
        rr.validate_lines(self.rows,self.inv)
        rr.create_repack(self.req)
        rr.seed_rates(self.d)
        self.assertEqual([x.qty for x in self.d.items],[5,3,25,25])
        self.price()
        self.assertEqual(self.d.items[0].basic_rate,9/5)

    def test_existing_reverse_draft(self):
        for row, qty in zip(self.rows, (5, 10)):
            row.replace_qty = row.replacement_qty = qty
        rr.validate_lines(self.rows, self.inv)
        self.post(rr.REVERSE)
        d = self.d
        d.items[2].basic_rate = 2.903520113
        self.price((0.937325, 2.92254))
        self.assertEqual([r.amount for r in d.items], [4.69, 4.69, 29.23, 29.23])
        self.assertEqual(round(d.total_incoming_value, 2), 33.92)
        self.assertEqual(d.value_difference, 0)
        rr.guard_repack(d, "before_submit")
        d.items[3].s_warehouse = "Cold Room - OFL"
        self.price((0.937325, 4))
        self.assertEqual(d.items[2].amount, 40)

    def test_shift_between_pairs_blocked(self):
        self.post(rr.REVERSE)
        self.d.items[0].amount += 1
        self.d.items[2].amount -= 1
        self.assertRaises(ValueError, rr.guard_repack, self.d, "before_submit")

    def test_reordered_outputs_blocked(self):
        self.post(rr.REVERSE)
        rows = self.d.items
        rows[0], rows[2] = rows[2], rows[0]
        self.assertRaises(ValueError, self.price)

    def test_insert_and_mixed_units(self):
        self.rows[0].replace_qty = 5
        self.rows[0].replacement_qty = 40
        rr.validate_lines(self.rows, self.inv)
        self.rows[0].original_stock_uom = "Kg"
        rr.create_repack(self.req)
        f.flags.kitchen_repack_insert = self.d
        self.price((7.95475, 2))
        self.assertEqual(self.d.items[0].basic_rate, 318.19 / 5)

    def test_unpriced_input_blocked(self):
        self.post(rr.REVERSE)
        self.assertRaises(ValueError, self.price, (0, 3))

    def test_additional_cost_blocked(self):
        self.post(rr.REVERSE)
        self.d.total_additional_costs = 1
        self.assertRaises(ValueError, self.price)

    def test_joy_repack(self):
        self.req.items = self.rows[:1]
        line = self.req.items[0]
        line.item_code, line.original_stock_qty, line.original_stock_uom = "FG-BUT-087", 5, "Kg"
        line.replacement_item, line.replacement_qty, line.replacement_uom = "FG-BUT-162", 40, "Nos"
        warehouses = {"FG-BUT-087":"Cold Room - OFL", "FG-BUT-162":"Pastry - OFL"}
        item_lookup = f.get_cached_doc
        def lookup(dt, code):
            item = item_lookup(dt, code)
            item.item_defaults = [Row(company=rr.OFL,default_warehouse=warehouses[code])]
            return item
        f.get_cached_doc = lookup
        db_get = f.db.get_value
        f.db.get_value = lambda dt,*a,**kw: (Row(company=rr.OFL,disabled=0,is_group=0)
                                              if dt=="Warehouse" else db_get(dt,*a,**kw))
        self.post(rr.REVERSE)
        rr.seed_rates(self.d)
        target, source = self.d.items
        self.assertEqual((source.s_warehouse,source.t_warehouse,source.qty,source.uom,source.is_finished_item),
                         ("Pastry - OFL",None,40,"Nos",0))
        self.assertEqual((target.s_warehouse,target.t_warehouse,target.qty,target.uom,target.is_finished_item),
                         (None,"Pastry - OFL",5,"Kg",1))
        for r in self.d.items:
            self.assertIsNone(r.expense_account)
            self.assertIsNone(r.cost_center)
            self.assertIsNone(r.get("basic_rate"))
            self.assertIsNone(r.get("set_basic_rate_manually"))

    def test_bad_location_falls_back(self):
        item = Row(item_defaults=[Row(company=rr.OFL,default_warehouse="Old")])
        for wh in (None, Row(company="Other"), Row(company=rr.OFL,disabled=1),
                   Row(company=rr.OFL,disabled=0,is_group=1)):
            f.db.get_value = Mock(return_value=wh)
            self.assertEqual(rr.proposed_warehouse(item,rr.OFL,"Invoice WH"),"Invoice WH")

    def test_single_wrong_stock_flow(self):
        self.req.items = self.rows[:1]
        self.assertRaisesRegex(ValueError, "request order", self.post, rr.REVERSE, True)

    def test_legacy_draft_requires_save(self):
        self.post(rr.REVERSE)
        self.d.get_doc_before_save = lambda: Row(custom_repack_direction="")
        self.assertRaisesRegex(ValueError, "Save the corrected", rr.guard_repack, self.d, "before_submit")

    def test_legacy_cancellation(self):
        rr.create_repack(self.req)
        self.d.set(rr.DIRECTION, rr.FORWARD)
        rr.guard_repack(self.d, "before_cancel")

    def test_manual_repack_unaffected(self):
        self.d.items=[Row(item_code="x",t_warehouse="A"),Row(item_code="y",t_warehouse="B")]
        rr.seed_rates(self.d)
        rr.guard_repack(self.d,"before_submit")
        self.assertIsNone(self.d.items[0].get("basic_rate"))

    def stock_case(self, actual, separate=False, rate=3):
        d = Row(company=rr.OFL, items=[
            Row(item_code="BEEF", s_warehouse="A", transfer_qty=25),
            Row(item_code="BEEF", s_warehouse="B" if separate else "A", transfer_qty=30)])
        f.db.sql = Mock(return_value=[Row(actual_qty=actual, valuation_rate=rate, stock_value=120)])
        return d

    def test_combined_stock_shortage(self):
        d = self.stock_case(40)
        self.assertRaisesRegex(ValueError, "combined quantity", rr.check_combined_stock, d)

    def test_combined_stock_exact(self):
        d = self.stock_case(55)
        rr.check_combined_stock(d)
        self.assertEqual(f.db.sql.call_count, 1)
        self.assertIn("FOR UPDATE", f.db.sql.call_args.args[0])

    def test_combined_stock_separate_warehouses(self):
        rr.check_combined_stock(self.stock_case(40, separate=True))
        self.assertEqual(f.db.sql.call_count, 2)

    def test_combined_stock_unvalued(self):
        self.assertRaises(ValueError, rr.check_combined_stock, self.stock_case(55, rate=0))

    def test_combined_stock_missing_bin(self):
        d = self.stock_case(55)
        f.db.sql.return_value = []
        self.assertRaises(ValueError, rr.check_combined_stock, d)

    def test_combined_stock_posting_guard(self):
        self.post(rr.REVERSE)
        old = f.db.sql.side_effect
        f.db.sql.side_effect = lambda q,*a,**kw: ([Row(actual_qty=1, valuation_rate=3, stock_value=3)] if "tabBin" in q else old(q,*a,**kw))
        self.assertRaisesRegex(ValueError, "combined quantity", rr.guard_repack, self.d, "before_submit")

    def test_v15_target_warehouse(self):
        d = self.consolidated_case((25, 25))
        d.items[0].t_warehouse = "Other Warehouse"
        self.assertRaisesRegex(ValueError, "receiving warehouse", rr.guard_repack, d, "before_submit")

    def test_v15_manual_outgoing_rate(self):
        d = self.consolidated_case((25, 25))
        d.items[1].set_basic_rate_manually = 1
        self.assertRaisesRegex(ValueError, "ERPNext valuation", rr.guard_repack, d, "before_submit")

    def test_v15_zero_outgoing_rate_override(self):
        d = self.consolidated_case((25, 25))
        d.items[1].allow_zero_valuation_rate = 1
        self.assertRaisesRegex(ValueError, "ERPNext valuation", rr.guard_repack, d, "before_submit")

    def test_v15_single_target_warehouse(self):
        self.req.items = self.rows[:1]
        self.post(rr.REVERSE)
        self.d.items[0].t_warehouse = "Other Warehouse"
        self.assertRaisesRegex(ValueError, "receiving warehouse", rr.guard_repack, self.d, "before_submit")

    def test_v15_single_manual_rate(self):
        self.req.items = self.rows[:1]
        self.post(rr.REVERSE)
        self.d.items[1].set_basic_rate_manually = 1
        self.assertRaisesRegex(ValueError, "ERPNext valuation", rr.guard_repack, self.d, "before_submit")

    def test_failure_propagates(self):
        self.d.insert.side_effect=ValueError("invalid draft")
        self.assertRaises(ValueError,rr.create_repack,self.req)
        self.assertIsNone(f.flags.kitchen_repack_insert)
        self.req.db_set.assert_not_called()


if __name__ == "__main__":
    unittest.main()
