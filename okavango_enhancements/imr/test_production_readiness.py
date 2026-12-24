"""Isolated regression checks; run directly without Frappe or a database.

These exercise actual source functions with mocked Frappe dependencies.
They do not replace integration tests on a staging site.
"""
import ast
import hashlib
import json
import math
import unittest
from collections import defaultdict
from datetime import date
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

HERE = Path(__file__).resolve().parent
CONTROLLER = HERE.parent / "okavango_enhancements/doctype/internal_material_request"


class ValidationError(Exception):
    pass


class PermissionDenied(ValidationError):
    pass


class Row(dict):
    __getattr__ = dict.get


def throw(message, exc=ValidationError):
    raise exc(message)


def module(path, **namespace):
    # Remove imports only, injecting dependencies explicitly. No sys.modules changes.
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    tree.body = [n for n in tree.body if not isinstance(n, (ast.Import, ast.ImportFrom))]
    exec(compile(tree, str(path), "exec"), namespace)
    return SimpleNamespace(**namespace)


class TestProductionReadiness(unittest.TestCase):
    def setUp(self):
        self.f = Mock()
        self.f.whitelist = lambda **kwargs: lambda fn: fn
        self.f.validate_and_sanitize_search_inputs = lambda fn: fn
        self.f.ValidationError = ValidationError
        self.f.throw = throw
        self.f.PermissionError = PermissionDenied
        self.f.session.user = "requester"
        self.f._dict = Row
        self.f.db.get_value.return_value = 1
        self.f.get_all.return_value = [Row(name="EMP-1", department="HR")]
        self.f.get_roles.return_value = ["IMR Requester"]
        self.s = module(HERE / "service.py", frappe=self.f, cint=lambda v: int(v or 0),
                        flt=lambda v, precision=None: float(v or 0),
                        math=math, defaultdict=defaultdict, contextmanager=contextmanager)
        self.p = module(HERE / "permissions.py", frappe=self.f, s=self.s,
                        replacement=Mock())
        self.f.db.escape.side_effect = lambda v: repr(v)

    def doc(self, user="requester", company=None):
        return Row(name="IMR-1", requested_by=user, company=company or self.s.COMPANY,
                   is_new=lambda: False)

    def test_negative_enabled_item_with_sufficient_stock(self):
        self.f.db.sql.return_value = [Row(actual_qty=10)]
        self.s.validate_stock([Row(item_code="A", warehouse="W", stock_qty=10, allow_negative_stock=1)])
        self.assertIn("FOR UPDATE", self.f.db.sql.call_args.args[0])

    def test_negative_enabled_item_insufficient_aggregated_stock(self):
        self.f.db.sql.return_value = [Row(actual_qty=10)]
        line = Row(item_code="A", warehouse="W", stock_qty=6, allow_negative_stock=1)
        with self.assertRaisesRegex(ValidationError, "Insufficient stock"):
            self.s.validate_stock([line, line])

    def test_missing_bin_blocks(self):
        self.f.db.sql.return_value = []
        with self.assertRaisesRegex(ValidationError, "Insufficient stock"):
            self.s.validate_stock([Row(item_code="A", warehouse="W", stock_qty=1)])

    def test_posted_negative_bin_blocks(self):
        self.f.db.sql.return_value = [Row(actual_qty=-1)]
        with self.assertRaises(ValidationError):
            self.s.validate_nonnegative_posted_stock(Row(name="SE"), [Row(item_code="A", warehouse="W")])

    def test_posted_negative_ledger_blocks(self):
        self.f.db.sql.side_effect = [[Row(actual_qty=0)], [Row(item_code="A", warehouse="W", qty_after_transaction=-1)]]
        with self.assertRaises(ValidationError):
            self.s.validate_nonnegative_posted_stock(Row(name="SE"), [Row(item_code="A", warehouse="W")])

    def test_posted_zero_stock_passes(self):
        self.f.db.sql.side_effect = [[Row(actual_qty=0)], [Row(item_code="A", warehouse="W", qty_after_transaction=0)]]
        self.s.validate_nonnegative_posted_stock(Row(name="SE"), [Row(item_code="A", warehouse="W")])

    def test_missing_posted_ledger_blocks(self):
        self.f.db.sql.side_effect = [[Row(actual_qty=0)], []]
        with self.assertRaises(ValidationError):
            self.s.validate_nonnegative_posted_stock(Row(name="SE"), [Row(item_code="A", warehouse="W")])

    def test_only_employee_link_ignores_user_permissions(self):
        fields = json.loads((CONTROLLER / "internal_material_request.json").read_text())["fields"]
        exceptions = {f["fieldname"] for f in fields if f.get("ignore_user_permissions")}
        self.assertEqual(exceptions, {"employee"})
        employee = next(f for f in fields if f["fieldname"] == "employee")
        self.assertEqual((employee["read_only"], employee["options"]), (1, "Employee"))

    def test_requester_own_read(self):
        self.assertIsNone(self.p.has_permission(self.doc(), "requester", "read"))

    def test_other_requester_denied(self):
        self.assertIs(self.p.has_permission(self.doc("other"), "requester", "read"), False)

    def test_requester_query_stays_owner_scoped(self):
        self.assertIn("requested_by = 'requester'", self.p.query_conditions("requester"))

    def test_approver_cross_employee_read(self):
        self.f.get_roles.return_value = [self.s.APPROVER]
        self.assertIsNone(self.p.has_permission(self.doc("other"), "approver", "read"))
        self.assertNotIn("requested_by", self.p.query_conditions("approver"))

    def test_finance_cross_employee_read_no_approval(self):
        self.f.get_roles.return_value = [self.s.FINANCE]
        self.assertIsNone(self.p.has_permission(self.doc("other"), "finance", "read"))
        self.assertIs(self.p.has_permission(self.doc("other"), "finance", "submit"), False)

    def test_cross_company_denied_for_all_roles(self):
        self.f.get_roles.return_value = list(self.s.ROLES)
        self.assertIs(self.p.has_permission(self.doc(company="Other Company"), "approver", "read"), False)

    def test_guest_and_unlinked_user_denied(self):
        self.assertEqual(self.p.scope("Guest"), "none")
        self.f.get_all.return_value = []
        self.assertEqual(self.p.query_conditions("requester"), "1=0")

    def test_disabled_user_denied(self):
        self.f.db.get_value.return_value = 0
        with self.assertRaises(PermissionDenied):
            self.s.require_role(self.s.REQUESTER)

    def test_multiple_employee_links_denied(self):
        self.f.get_all.return_value *= 2
        with self.assertRaises(PermissionDenied):
            self.s.require_role(self.s.REQUESTER)

    def test_no_self_approval(self):
        self.f.get_roles.return_value = [self.s.APPROVER, self.s.REQUESTER]
        self.assertIs(self.p.has_permission(self.doc(), "requester", "submit"), False)

    def test_unauthorized_approval_and_cancellation(self):
        for action in ("submit", "cancel", "share", "delete", "amend"):
            with self.subTest(action=action):
                self.assertIs(self.p.has_permission(self.doc(), "requester", action), False)

    def test_duplicate_stock_entry_blocked_before_creation(self):
        self.f.get_roles.return_value = [self.s.APPROVER]
        self.f.db.get_single_value.side_effect = [1, 0]
        self.f.db.get_value.side_effect = [1, "Material Issue"]
        self.f.db.sql.return_value = [("EXISTING-STOCK-ENTRY",)]
        request = Row(name="IMR-1", company=self.s.COMPANY, workflow_state=self.s.APPROVED)
        with self.assertRaisesRegex(ValidationError, "already exists"):
            self.s.create_stock_entry(request)
        self.f.new_doc.assert_not_called()
        self.assertIn("FOR UPDATE", self.f.db.sql.call_args.args[0])

    def test_non_approver_cannot_post_stock(self):
        with self.assertRaises(PermissionDenied):
            self.s.create_stock_entry(self.doc())
        self.f.new_doc.assert_not_called()

    def account(self, name="5425 - Lunch / Meals - OFL", root="Expense"):
        return Row(name=name, company=self.s.COMPANY, root_type=root, is_group=0,
                   disabled=0, account_type="")

    def set_accounts(self, account, prohibited):
        self.f.get_doc.side_effect = [
            account, Row(company=self.s.COMPANY, is_group=0, disabled=0)]
        self.f.get_single.return_value = Row(prohibited_accounts=[Row(account=a) for a in prohibited])

    def test_valid_account_and_cost_centre(self):
        account = self.account()
        self.set_accounts(account, ["Bank Charges"])
        self.s.validate_account(account.name, "HR", require_config=True)

    def test_prohibited_account(self):
        account = self.account("Bank Charges")
        self.set_accounts(account, [account.name])
        with self.assertRaisesRegex(ValidationError, "prohibited"):
            self.s.validate_account(account.name, "HR", require_config=True)

    def test_invalid_income_account(self):
        account = self.account("Sales", "Income")
        self.set_accounts(account, ["Bank Charges"])
        with self.assertRaisesRegex(ValidationError, "invalid"):
            self.s.validate_account(account.name, "HR")

    def test_empty_prohibited_configuration(self):
        account = self.account()
        self.set_accounts(account, [])
        with self.assertRaisesRegex(ValidationError, "configure prohibited"):
            self.s.validate_account(account.name, "HR", require_config=True)

    def test_missing_or_duplicate_mapping(self):
        self.f.db.get_value.return_value = Row(name="Staff Meetings", enabled=1)
        for count in (0, 2):
            with self.subTest(count=count):
                self.f.get_all.return_value = [Row(expense_account="E", cost_center="C")] * count
                with self.assertRaisesRegex(ValidationError, "Exactly one"):
                    self.s.account_mapping("Staff Meetings", "HR")

    def test_notifications_disabled_without_queue_or_log(self):
        n = module(HERE / "notifications.py", frappe=self.f, s=self.s,
                   cint=int, hashlib=hashlib)
        self.f.get_single.return_value = Row(notifications_enabled=0)
        n.notify(self.doc(), "approved")
        self.f.sendmail.assert_not_called()
        self.f.get_doc.assert_not_called()

    def notification(self, already_logged=False, native_alert=False):
        n = module(HERE / "notifications.py", frappe=self.f, s=self.s,
                   cint=int, hashlib=hashlib, escape_html=str, now_datetime=lambda: "now")
        self.f.get_single.return_value = Row(notifications_enabled=1)
        self.f.get_all.side_effect = lambda dt, **kw: (
            ["approver", "requester"] if dt == "Has Role" else
            [Row(name="EMP-1", department="HR")])
        def get_value(doctype, name, field):
            if doctype == "Workflow":
                return int(native_alert)
            if field == "email":
                return name + "@example.test"
            return 1
        self.f.db.get_value.side_effect = get_value
        self.f.db.exists.return_value = already_logged
        doc = SimpleNamespace(name="IMR-1", requested_by="requester", items=[],
            employee_name="Requester", department="HR", request_purpose="Staff Meetings",
            beneficiary="HR", required_date="2026-12-22", justification="Test")
        return n, doc

    def test_pending_notification_queues_only_approver(self):
        n, doc = self.notification()
        n.notify(doc, "pending")
        self.f.get_doc.return_value.insert.assert_called_once_with(ignore_permissions=True)
        kwargs = self.f.sendmail.call_args.kwargs
        self.assertEqual(kwargs["recipients"], ["approver@example.test"])
        self.assertTrue(kwargs["delayed"])
        self.assertFalse(kwargs["now"])

    def test_notification_deduplicates_existing_log(self):
        n, doc = self.notification(already_logged=True)
        n.notify(doc, "pending")
        self.f.sendmail.assert_not_called()
        self.f.get_doc.assert_not_called()

    def test_pending_notification_suppressed_when_native_alert_on(self):
        n, doc = self.notification(native_alert=True)
        n.notify(doc, "pending")
        self.f.sendmail.assert_not_called()

    def test_native_workflow_email_disabled_on_fresh_install(self):
        tree = ast.parse((HERE / "install.py").read_text())
        alerts = [kw.value for node in ast.walk(tree) if isinstance(node, ast.Call)
                  for kw in node.keywords if kw.arg == "send_email_alert"]
        self.assertEqual([ast.literal_eval(value) for value in alerts], [0])

    def test_requester_cannot_confirm_issue(self):
        a = module(HERE / "api.py", frappe=self.f, s=self.s)
        with self.assertRaises(PermissionDenied):
            a.confirm_issue("IMR-1", "Test")
        self.f.db.sql.assert_not_called()
        self.f.db.set_value.assert_not_called()

    def test_stores_cannot_acknowledge_receipt(self):
        self.f.get_roles.return_value = [self.s.STORES]
        a = module(HERE / "api.py", frappe=self.f, s=self.s)
        with self.assertRaises(PermissionDenied):
            a.acknowledge_receipt("IMR-1")
        self.f.db.set_value.assert_not_called()

    def test_reconciliation_and_cost_reports_deny_requester(self):
        r = module(HERE / "reports.py", frappe=self.f, s=self.s, scope=self.p.scope)
        for name in r.COST_REPORTS:
            with self.subTest(report=name), self.assertRaises(PermissionDenied):
                r.authorise(name)

    def test_reconciliation_finance_authorised(self):
        self.f.get_roles.return_value = [self.s.FINANCE]
        r = module(HERE / "reports.py", frappe=self.f, s=self.s, scope=self.p.scope)
        r.authorise("IMR Reconciliation Report")

    def test_dashboard_requester_denied(self):
        d = module(HERE / "dashboard.py", frappe=self.f, s=self.s, scope=self.p.scope)
        with self.assertRaises(PermissionDenied):
            d.get_dashboard()
        self.f.get_list.assert_not_called()

    def dashboard(self):
        return module(HERE / "dashboard.py", frappe=self.f, s=self.s, scope=self.p.scope,
                      nowdate=lambda: "2026-12-22", get_first_day=lambda v: date(2026, 12, 1),
                      getdate=lambda v: date.fromisoformat(v) if isinstance(v, str) else v,
                      add_months=lambda d, offset: date(d.year, d.month+offset, 1),
                      flt=float, defaultdict=defaultdict)

    def test_dashboard_counts_without_cost_for_stores(self):
        self.f.get_roles.return_value = [self.s.STORES]
        self.f.get_list.return_value = [
            Row(name="IMR-1", docstatus=1, workflow_state=self.s.APPROVED,
                fulfilment_status="Receipt Acknowledged", approved_on=date(2026, 12, 22)),
            Row(name="IMR-2", docstatus=2, workflow_state=self.s.CANCELLED,
                fulfilment_status="Cancelled", approved_on=date(2026, 12, 22))]
        result = self.dashboard().get_dashboard()
        self.assertEqual(result, dict(pending=0, approved_month=1, awaiting=0))

    def test_dashboard_finance_current_cost(self):
        self.f.get_roles.return_value = [self.s.FINANCE]
        self.f.get_list.return_value = [Row(name="IMR-1", docstatus=1,
            workflow_state=self.s.APPROVED, fulfilment_status="Receipt Acknowledged",
            approved_on=date(2026, 12, 22))]
        def get_all(doctype, **kwargs):
            if doctype == "Employee":
                return [Row(name="EMP-1", department="HR")]
            if doctype == self.s.PURPOSE_MASTER:
                return ["Staff Meetings", "Marketing & Barter"]
            if doctype == "Stock Entry":
                return [Row(name="SE-1", posting_date=date(2026, 12, 22),
                            **{self.s.PURPOSE_FIELD: "Staff Meetings"})]
            return []
        self.f.get_all.side_effect = get_all
        self.s.posted_item_costs = Mock(return_value={"DETAIL-1": 3.23})
        result = self.dashboard().get_dashboard()
        self.assertEqual(result["cost"], 3.23)
        self.assertEqual(result["approved_month"], 1)
        values = dict(zip(result["purpose_labels"], result["purpose_values"]))
        self.assertEqual(values["Staff Meetings"], 3.23)
        self.assertEqual(values["Marketing & Barter"], 0)

    def reconcile_cancelled(self, active_gl):
        r = module(HERE / "reports.py", frappe=self.f, s=self.s, scope=self.p.scope,
                   defaultdict=defaultdict, flt=float)
        entry = Row(name="SE-1", docstatus=2, company=self.s.COMPANY,
                    purpose="Material Issue", stock_entry_type=self.s.STOCK_ENTRY_TYPE,
                    items=[Row(item_code="WATER", transfer_qty=2, s_warehouse="CHILLER",
                               t_warehouse=None, expense_account="Welfare", cost_center="HR")])
        # Row is a dict; its .items method would shadow the ERP child-table field.
        self.f.get_doc.return_value = SimpleNamespace(items=entry["items"])
        self.f.get_single.return_value = Row(prohibited_accounts=[Row(account="Bank")])
        def get_all(doctype, **kwargs):
            if doctype == "Stock Entry":
                return [] if kwargs["filters"].get("company") else [entry]
            if doctype == "Internal Material Request Item":
                return [Row(item_code="WATER", stock_qty=2)]
            if doctype == "GL Entry":
                self.assertEqual(kwargs["filters"]["is_cancelled"], 0)
                return active_gl
            return []
        self.f.get_all.side_effect = get_all
        return r.reconcile([Row(name="IMR-2", docstatus=2, stock_entry="SE-1",
                                fulfilment_status="Cancelled")], {})[1]

    def test_reconciliation_clean_cancellation(self):
        self.assertEqual(self.reconcile_cancelled([]), [])

    def test_reconciliation_detects_unreversed_balanced_gl(self):
        exceptions = self.reconcile_cancelled([
            Row(account="Welfare", cost_center="HR", debit=6.46, credit=0),
            Row(account="Inventory", cost_center="HR", debit=0, credit=6.46)])
        self.assertEqual(len(exceptions), 1)
        self.assertIn("active net accounting movement", exceptions[0]["exception"])

    def test_direct_stock_entry_cancel_denied(self):
        h = module(HERE / "stock_entry_hooks.py", frappe=self.f, s=self.s)
        doc = self.doc()
        doc["meta"] = Row(has_field=lambda field: True)
        self.f.db.get_value.return_value = Row(**{self.s.REFERENCE: "IMR-1"})
        doc[self.s.REFERENCE] = "IMR-1"
        self.f.flags.get.return_value = None
        with self.assertRaises(PermissionDenied):
            h.protect_generated_stock_entry(doc, "before_cancel")

    def test_direct_request_db_set_denied(self):
        h = module(HERE / "stock_entry_hooks.py", frappe=self.f, s=self.s)
        with self.assertRaises(PermissionDenied):
            h.protect_direct_request_update(self.doc())


    def test_dynamic_request_purpose_accepted(self):
        self.f.db.get_value.return_value = Row(name="Marketing & Barter", enabled=1)
        result = self.s.validate_request_purpose("Marketing & Barter")
        self.assertEqual(result.name, "Marketing & Barter")

    def test_unknown_request_purpose_denied(self):
        self.f.db.get_value.return_value = None
        with self.assertRaisesRegex(ValidationError, "Invalid IMR Request Purpose"):
            self.s.validate_request_purpose("Unknown Purpose")

    def test_disabled_request_purpose_denied(self):
        self.f.db.get_value.return_value = Row(name="Marketing & Barter", enabled=0)
        with self.assertRaisesRegex(ValidationError, "disabled"):
            self.s.validate_request_purpose("Marketing & Barter")

    def test_disabled_historical_purpose_readable(self):
        self.f.db.get_value.return_value = Row(name="Staff Meetings", enabled=0)
        result = self.s.validate_request_purpose("Staff Meetings", require_enabled=False)
        self.assertEqual(result.name, "Staff Meetings")

    def test_empty_request_purpose_denied(self):
        with self.assertRaisesRegex(ValidationError, "required"):
            self.s.validate_request_purpose("")



    def test_posted_item_cost_uses_ledger_not_detail_amount(self):
        detail = Row(name="D1", item_code="ROLL", s_warehouse="W", transfer_qty=50, amount=77.54)
        entry = SimpleNamespace(name="SE-1", docstatus=1, company=self.s.COMPANY,
                                purpose="Material Issue", items=[detail])
        self.f.get_all.return_value = [Row(voucher_detail_no="D1", item_code="ROLL",
            warehouse="W", actual_qty=-50, stock_value_difference=-77.53)]
        self.assertEqual(self.s.posted_item_costs(entry), {"D1": 77.53})
        self.assertEqual(self.f.get_all.call_args.kwargs["filters"]["is_cancelled"], 0)

    def test_posted_item_cost_multiple_details_and_reposting(self):
        details = [Row(name=n, item_code="ROLL", s_warehouse="W", transfer_qty=1)
                   for n in ("D1", "D2")]
        entry = SimpleNamespace(name="SE-1", docstatus=1, company=self.s.COMPANY,
                                purpose="Material Issue", items=details)
        rows = [Row(voucher_detail_no=n, item_code="ROLL", warehouse="W",
                    actual_qty=-1, stock_value_difference=-v)
                for n, v in (("D1", 1.18), ("D2", 1.19))]
        self.f.get_all.return_value = rows
        self.assertEqual(self.s.posted_item_costs(entry), {"D1": 1.18, "D2": 1.19})
        rows[0]["stock_value_difference"] = -1.20
        self.assertEqual(self.s.posted_item_costs(entry)["D1"], 1.20)

    def test_posted_item_cost_missing_ledger_rejected(self):
        entry = SimpleNamespace(name="SE-1", docstatus=1, company=self.s.COMPANY,
            purpose="Material Issue", items=[Row(name="D1", transfer_qty=1)])
        self.f.get_all.return_value = []
        with self.assertRaisesRegex(ValidationError, "quantity mismatch"):
            self.s.posted_item_costs(entry)

    def test_posted_item_cost_cancelled_rejected(self):
        with self.assertRaisesRegex(ValidationError, "submitted"):
            self.s.posted_item_costs(SimpleNamespace(docstatus=2))
        self.f.get_all.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
