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
        self.f.db.get_value.side_effect = self.get_value
        self.f.db.get_single_value.return_value = 0
        self.f.get_all.return_value = [Row(name="EMP-1", department="HR", company="Okavango Foods Limited")]
        self.f.get_roles.return_value = ["IMR Requester"]
        self.s = module(HERE / "service.py", frappe=self.f, cint=lambda v: int(v or 0),
                        flt=lambda v, precision=None: float(v or 0),
                        math=math, defaultdict=defaultdict, contextmanager=contextmanager)
        self.p = module(HERE / "permissions.py", frappe=self.f, s=self.s,
                        replacement=Mock())
        self.f.db.escape.side_effect = lambda v: repr(v)

    def get_value(self, doctype, name, field, **kwargs):
        if doctype == "Internal Material Request":
            return self.saved_doc
        if doctype == "User" and field == "enabled":
            return self.f.db.get_value.return_value if isinstance(self.f.db.get_value.return_value, int) else 1
        return self.f.db.get_value.return_value

    def doc(self, user="requester", company=None):
        self.saved_doc = Row(name="IMR-1", requested_by=user, company=company or self.s.COMPANY,
                             docstatus=0, workflow_state=self.s.DRAFT, is_new=lambda: False)
        return self.saved_doc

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
        request = Row(name="IMR-1", company=self.s.COMPANY, workflow_state=self.s.APPROVED, requested_by="other")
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
            [Row(name="EMP-1", department="HR", company="Okavango Foods Limited")])
        def get_value(doctype, name, field):
            if doctype == "Workflow":
                return int(native_alert)
            if field == "email":
                return name + "@example.test"
            return 1
        self.f.db.get_value.side_effect = get_value
        self.f.db.exists.return_value = already_logged
        doc = SimpleNamespace(name="IMR-1", company=self.s.COMPANY, requested_by="requester", items=[],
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
        r = module(HERE / "reports.py", frappe=self.f, s=self.s, scope=self.p.scope, report_company=self.p.report_company, roles_for_company=self.p.roles_for_company)
        for name in r.COST_REPORTS:
            with self.subTest(report=name), self.assertRaises(PermissionDenied):
                r.authorise(name)

    def test_reconciliation_finance_authorised(self):
        self.f.get_roles.return_value = [self.s.FINANCE]
        r = module(HERE / "reports.py", frappe=self.f, s=self.s, scope=self.p.scope, report_company=self.p.report_company, roles_for_company=self.p.roles_for_company)
        r.authorise("IMR Reconciliation Report")

    def test_dashboard_requester_denied(self):
        d = module(HERE / "dashboard.py", frappe=self.f, s=self.s, scope=self.p.scope, report_company=self.p.report_company, roles_for_company=self.p.roles_for_company)
        with self.assertRaises(PermissionDenied):
            d.get_dashboard()
        self.f.get_list.assert_not_called()

    def dashboard(self):
        return module(HERE / "dashboard.py", frappe=self.f, s=self.s, scope=self.p.scope, report_company=self.p.report_company, roles_for_company=self.p.roles_for_company,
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
                return [Row(name="EMP-1", department="HR", company="Okavango Foods Limited")]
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
        r = module(HERE / "reports.py", frappe=self.f, s=self.s, scope=self.p.scope, report_company=self.p.report_company, roles_for_company=self.p.roles_for_company,
                   defaultdict=defaultdict, flt=float)
        entry = Row(name="SE-1", docstatus=2, company=self.s.COMPANY,
                    purpose="Material Issue", stock_entry_type=self.s.STOCK_ENTRY_TYPE,
                    items=[Row(item_code="WATER", transfer_qty=2, s_warehouse="CHILLER",
                               t_warehouse=None, expense_account="Welfare", cost_center="HR")])
        # Row is a dict; its .items method would shadow the ERP child-table field.
        self.f.get_doc.return_value = SimpleNamespace(items=entry["items"])
        self.f.get_single.return_value = Row(prohibited_accounts=[Row(account="Bank")])
        def get_all(doctype, **kwargs):
            if doctype == "Employee":
                return [Row(name="EMP-1", department="HR", company=self.s.COMPANY)]
            if doctype == "Stock Entry":
                return [] if kwargs["filters"].get("company") else [entry]
            if doctype == "Internal Material Request Item":
                return [Row(item_code="WATER", stock_qty=2)]
            if doctype == "GL Entry":
                self.assertEqual(kwargs["filters"]["is_cancelled"], 0)
                return active_gl
            return []
        self.f.get_all.side_effect = get_all
        return r.reconcile([Row(name="IMR-2", company=self.s.COMPANY, docstatus=2, stock_entry="SE-1",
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


class TestOCLMultiCompany(unittest.TestCase):
    def setUp(self):
        self.f = Mock()
        self.f.whitelist = lambda **kwargs: lambda fn: fn
        self.f.validate_and_sanitize_search_inputs = lambda fn: fn
        self.f.throw = throw
        self.f.PermissionError = PermissionDenied
        self.f.ValidationError = ValidationError
        self.f.session.user = "ocl"
        self.f._dict = Row
        self.s = module(HERE / "service.py", frappe=self.f, cint=lambda v: int(v or 0),
                        flt=lambda v, precision=None: float(v or 0), math=math,
                        defaultdict=defaultdict, contextmanager=contextmanager)
        self.p = module(HERE / "permissions.py", frappe=self.f, s=self.s, replacement=Mock())
        self.roles = {"ocl": [self.s.REQUESTER], "ofl": [self.s.REQUESTER],
                      "monitor": ["System Manager", self.s.CONFIG, self.s.FINANCE, self.s.REQUESTER]}
        self.people = {
            "ocl": Row(name="OCL-EMP", employee_name="OCL Employee", company=self.s.OCL, department="OCL-Dept"),
            "ofl": Row(name="OFL-EMP", employee_name="OFL Employee", company=self.s.COMPANY, department="OFL-Dept"),
            "monitor": Row(name="OCL-ADMIN", employee_name="Monitor", company=self.s.OCL, department="OCL-Dept"),
        }
        self.enabled = True
        self.monitoring = True
        self.user_enabled = True
        self.f.get_roles.side_effect = lambda user=None: self.roles.get(user or self.f.session.user, [])
        self.f.get_all.side_effect = self.get_all
        self.f.db.get_value.side_effect = self.get_value
        self.f.db.get_single_value.side_effect = lambda dt, field: (
            int(self.enabled) if field == "enable_ocl_imr" else int(self.monitoring)
            if field == "allow_cross_company_imr_monitoring" else 0)
        self.f.db.escape.side_effect = repr

    def get_all(self, dt, **kwargs):
        if dt == "Employee":
            row = self.people.get(kwargs["filters"]["user_id"])
            return [row] if row else []
        return []

    def get_value(self, dt, name, field, **kwargs):
        if dt == "User":
            return int(self.user_enabled)
        if dt == "Department":
            return self.s.OCL if name == "OCL-Dept" else self.s.COMPANY
        if dt == self.s.IMR:
            return self.saved
        if dt == "Account":
            return self.s.OCL if name == "OCL Prohibited" else self.s.COMPANY
        return None

    def doc(self, company, user="ocl", new=False):
        self.saved = Row(name="IMR-TEST", company=company, requested_by=user,
                         workflow_state=self.s.DRAFT, docstatus=0, is_new=lambda: new)
        return self.saved

    def test_independent_ocl_activation(self):
        self.enabled = False
        with self.assertRaisesRegex(PermissionDenied, "not enabled"):
            self.s.require_role(self.s.REQUESTER)
        self.f.session.user = "ofl"
        self.assertEqual(self.s.require_role(self.s.REQUESTER).company, self.s.COMPANY)

    def test_context_uses_ocl_company(self):
        a = module(HERE / "api.py", frappe=self.f, s=self.s)
        self.assertEqual(a.get_request_context()["company"], self.s.OCL)

    def test_wrong_department_blocks_ocl(self):
        self.people["ocl"].department = "OFL-Dept"
        with self.assertRaises(PermissionDenied):
            self.s.require_role(self.s.REQUESTER)

    def test_disabled_ocl_user_blocked(self):
        self.user_enabled = False
        with self.assertRaises(PermissionDenied):
            self.s.require_role(self.s.REQUESTER)

    def test_administrator_without_employee_blocked(self):
        self.f.session.user = "Administrator"
        self.roles["Administrator"] = [self.s.REQUESTER]
        with self.assertRaises(PermissionDenied):
            self.s.require_role(self.s.REQUESTER)

    def test_ocl_can_create_own_company(self):
        self.assertIsNone(self.p.has_permission(self.doc(self.s.OCL, new=True), "ocl", "create"))

    def test_ocl_cannot_create_ofl(self):
        self.assertIs(self.p.has_permission(self.doc(self.s.COMPANY, new=True), "ocl", "create"), False)

    def test_ofl_cannot_create_ocl(self):
        self.assertIs(self.p.has_permission(self.doc(self.s.OCL, "ofl", new=True), "ofl", "create"), False)

    def test_ocl_disabled_cannot_create(self):
        self.enabled = False
        self.assertIs(self.p.has_permission(self.doc(self.s.OCL, new=True), "ocl", "create"), False)

    def test_ocl_requester_cannot_read_other_ocl_request(self):
        self.assertIs(self.p.has_permission(self.doc(self.s.OCL, "someone"), "ocl", "read"), False)

    def test_ocl_requester_query_excludes_ofl(self):
        q = self.p.query_conditions("ocl")
        self.assertIn(self.s.OCL, q)
        self.assertNotIn(self.s.COMPANY, q)
        self.assertIn("requested_by = 'ocl'", q)

    def test_monitor_read_only_for_ofl_but_can_create_ocl(self):
        self.assertIsNone(self.p.has_permission(self.doc(self.s.COMPANY, "ofl"), "monitor", "read"))
        self.assertIs(self.p.has_permission(self.doc(self.s.COMPANY, "ofl"), "monitor", "write"), False)
        self.assertIsNone(self.p.has_permission(self.doc(self.s.OCL, "monitor", new=True), "monitor", "create"))

    def test_monitor_disabled_blocks_ofl_read(self):
        self.monitoring = False
        self.assertIs(self.p.has_permission(self.doc(self.s.COMPANY, "ofl"), "monitor", "read"), False)

    def test_monitor_cannot_use_ofl_approval_even_with_approver_role(self):
        self.roles["monitor"].append(self.s.APPROVER)
        self.f.session.user = "monitor"
        with self.assertRaises(PermissionDenied):
            self.s.require_role(self.s.APPROVER, company=self.s.COMPANY)

    def test_forced_company_in_existing_doc_rejected(self):
        original = self.doc(self.s.COMPANY, "ofl")
        forged = Row(original)
        forged.company = self.s.OCL
        self.assertIs(self.p.has_permission(forged, "ocl", "write"), False)

    def test_ofl_cannot_select_ocl_report(self):
        with self.assertRaises(PermissionDenied):
            self.p.report_company("ofl", self.s.OCL)

    def test_monitor_can_select_either_company(self):
        self.assertEqual(self.p.report_company("monitor", self.s.COMPANY), self.s.COMPANY)
        self.assertEqual(self.p.report_company("monitor", self.s.OCL), self.s.OCL)

    def test_ocl_account_mapping_must_not_use_ofl_department(self):
        with self.assertRaises(PermissionDenied):
            self.s.account_mapping("Staff Meetings", "OFL-Dept", company=self.s.OCL)

    def test_ocl_expense_account_cannot_be_ofl(self):
        self.f.get_doc.return_value = Row(company=self.s.COMPANY, is_group=0, root_type="Expense")
        with self.assertRaisesRegex(ValidationError, "invalid"):
            self.s.validate_account("OFL Meals", "OCL CC", company=self.s.OCL)

    def test_ocl_cost_centre_cannot_be_ofl(self):
        self.f.get_doc.side_effect = [Row(company=self.s.OCL, is_group=0, root_type="Expense", name="OCL Lunch"),
                                      Row(company=self.s.COMPANY, is_group=0)]
        self.f.get_single.return_value = Row(prohibited_accounts=[Row(account="OCL Prohibited")])
        with self.assertRaisesRegex(ValidationError, "cost centre"):
            self.s.validate_account("OCL Lunch", "OFL CC", company=self.s.OCL)

    def test_ocl_requires_own_prohibited_accounts(self):
        self.f.get_doc.return_value = Row(company=self.s.OCL, is_group=0, root_type="Expense", name="OCL Lunch")
        self.f.get_single.return_value = Row(prohibited_accounts=[Row(account="OFL Prohibited")])
        with self.assertRaisesRegex(ValidationError, "configure prohibited"):
            self.s.validate_account("OCL Lunch", "OCL CC", require_config=True, company=self.s.OCL)

    def test_ocl_warehouse_cannot_be_ofl(self):
        item = Row(name="ITEM", item_name="Test", disabled=0, is_stock_item=1,
                   stock_uom="Nos", item_defaults=[Row(company=self.s.OCL, default_warehouse="OFL Warehouse")])
        self.f.get_doc.side_effect = [item, Row(company=self.s.COMPANY, is_group=0, disabled=0)]
        self.f.has_permission.return_value = True
        with self.assertRaisesRegex(ValidationError, "Invalid source warehouse"):
            self.s.item_data("ITEM", "Nos", 1, "ocl", company=self.s.OCL)

    def test_ocl_notification_recipients_company_scoped(self):
        n = module(HERE / "notifications.py", frappe=self.f, s=self.s)
        self.f.get_all.side_effect = lambda dt, **kw: ["ocl", "ofl"] if dt == "Has Role" else self.get_all(dt, **kw)
        self.assertEqual(n.users_with_role(self.s.APPROVER, self.s.OCL), {"ocl"})
        self.assertEqual(n.users_with_role(self.s.APPROVER, self.s.COMPANY), {"ofl"})


class TestAdministratorDelegation(unittest.TestCase):
    get_value = TestProductionReadiness.get_value
    setUp = TestProductionReadiness.setUp
    def delegate_fixture(self):
        self.f.session.user = "Administrator"
        self.f.db.get_single_value.return_value = 1
        self.f.db.get_value.side_effect = lambda dt, name, field, **kw: {
            ("User", "Administrator", "enabled"): 1,
            ("Employee", "EMP-1", "user_id"): "requester",
            ("User", "requester", "enabled"): 1,
            ("Department", "HR", "company"): self.s.COMPANY,
        }.get((dt, name, field))
        self.f.get_all.return_value = [Row(name="EMP-1", employee_name="Real User", department="HR", company=self.s.COMPANY)]
        self.f.get_roles.return_value = [self.s.REQUESTER]

    def test_admin_context_delegation(self):
        self.delegate_fixture()
        api = module(HERE / "api.py", frappe=self.f, s=self.s)
        self.assertIsNone(api.get_request_context()["employee"])
        self.assertEqual(api.get_request_context("EMP-1")["requested_by"], "requester")

    def test_admin_flag_disabled(self):
        self.delegate_fixture()
        self.f.db.get_single_value.return_value = 0
        with self.assertRaises(PermissionDenied):
            self.s.delegated_employee("EMP-1")

    def test_admin_no_employee_selected(self):
        self.delegate_fixture()
        with self.assertRaises(ValidationError):
            self.s.delegated_employee(None)

    def test_admin_ambiguous_employee(self):
        self.delegate_fixture()
        self.f.get_all.return_value *= 2
        with self.assertRaises(PermissionDenied):
            self.s.delegated_employee("EMP-1")

    def test_admin_no_eligible_ofl_employee(self):
        self.delegate_fixture()
        self.f.get_all.return_value = []
        with self.assertRaises(PermissionDenied):
            self.s.delegated_employee("EMP-1")

    def test_admin_department_wrong_company(self):
        self.delegate_fixture()
        old = self.f.db.get_value.side_effect
        self.f.db.get_value.side_effect = lambda dt, name, field, **kw: "OCL" if dt == "Department" else old(dt, name, field, **kw)
        with self.assertRaises(PermissionDenied):
            self.s.delegated_employee("EMP-1")

    def test_admin_target_without_role(self):
        self.delegate_fixture()
        self.f.get_roles.return_value = []
        with self.assertRaises(PermissionDenied):
            self.s.delegated_employee("EMP-1")

    def test_admin_cannot_change_existing_non_delegated_draft(self):
        self.delegate_fixture()
        with self.assertRaises(PermissionDenied):
            self.s.draft_requester("EMP-1", "requester", "requester")

    def test_admin_can_edit_own_delegated_draft(self):
        self.delegate_fixture()
        self.assertEqual(self.s.draft_requester("EMP-1", "requester", "Administrator")[1], "requester")

    def test_admin_cannot_change_represented_requester(self):
        self.delegate_fixture()
        with self.assertRaises(PermissionDenied):
            self.s.draft_requester("EMP-1", "different-user", "Administrator")

    def test_nonadmin_cannot_delegate(self):
        self.delegate_fixture()
        self.f.session.user = "requester"
        with self.assertRaises(PermissionDenied):
            self.s.delegated_employee("EMP-1")

    def test_regular_requester_cannot_spoof_employee(self):
        employee, user = self.s.draft_requester("forged-employee")
        self.assertEqual((employee.name, user), ("EMP-1", "requester"))

    def test_delegation_does_not_grant_approval(self):
        self.delegate_fixture()
        self.f.get_roles.return_value = [self.s.REQUESTER, self.s.APPROVER]
        self.f.get_all.return_value = []
        with self.assertRaises(PermissionDenied):
            self.s.require_role(self.s.APPROVER)

    def test_admin_controller_audit_identity(self):
        self.delegate_fixture()
        class Document:
            def set(self, field, value):
                setattr(self, field, value)
        controller = module(CONTROLLER / "internal_material_request.py", frappe=self.f,
                            s=self.s, Document=Document, nowdate=lambda: "2026-12-28")
        doc = controller.InternalMaterialRequest()
        doc.employee = "EMP-1"
        doc.created_by = "forged"
        doc.owner = "forged"
        doc.initialize_request()
        self.assertEqual((doc.owner, doc.requested_by, doc.created_by, doc.company),
                         ("requester", "requester", "Administrator", self.s.COMPANY))
        self.assertIn("created_by", controller.PROTECTED)

    def test_admin_item_defaults_uses_represented_user(self):
        self.delegate_fixture()
        item = Row(name="ITEM", item_name="Item", stock_uom="Nos", uoms=[])
        self.f.get_doc.return_value = item
        self.f.has_permission.return_value = False
        item.is_stock_item = 1
        # Inject a mock item validator to check argument forwarding.
        self.s.eligible_item = Mock(return_value=item)
        api = module(HERE / "api.py", frappe=self.f, s=self.s)
        api.get_item_defaults("ITEM", "EMP-1")
        self.s.eligible_item.assert_called_once_with("ITEM", "requester")



class TestCombinedIMR(unittest.TestCase):
    setUp = TestOCLMultiCompany.setUp
    get_all = TestOCLMultiCompany.get_all
    get_value = TestOCLMultiCompany.get_value
    doc = TestOCLMultiCompany.doc
    def test_admin_flag_independent_of_ocl_flag(self):
        self.f.session.user = "Administrator"
        self.f.db.get_single_value.side_effect = lambda dt, field: int(field == "allow_administrator_request_creation")
        self.assertIsNone(self.p.has_permission(self.doc(self.s.COMPANY, new=True), "Administrator", "create"))
        self.assertIs(self.p.has_permission(self.doc(self.s.OCL, new=True), "Administrator", "create"), False)
        self.assertIs(self.p.has_permission(self.doc(self.s.OCL, new=True), "ocl", "create"), False)

    def test_ocl_flag_does_not_enable_admin_delegation(self):
        self.f.session.user = "Administrator"
        self.assertTrue(self.s.ocl_enabled())
        self.assertFalse(self.s.administrator_delegation_enabled())
        self.assertIs(self.p.has_permission(self.doc(self.s.COMPANY, new=True), "Administrator", "create"), False)

    def test_admin_cannot_delegate_to_valid_ocl_employee_without_new_flag(self):
        self.f.session.user = "Administrator"
        self.f.db.get_single_value.side_effect = lambda dt, field: int(field != "allow_administrator_ocl_request_creation")
        get_value = self.f.db.get_value.side_effect
        self.f.db.get_value.side_effect = lambda dt, name, field, **kw: (
            "ocl" if (dt, name, field) == ("Employee", "OCL-EMP", "user_id")
            else get_value(dt, name, field, **kw))
        with self.assertRaises(PermissionDenied):
            self.s.delegated_employee("OCL-EMP")

    def test_ocl_requester_context_ignores_ofl_employee_argument(self):
        a = module(HERE / "api.py", frappe=self.f, s=self.s)
        ctx = a.get_request_context("OFL-EMP")
        self.assertEqual((ctx["company"], ctx["employee"], ctx["requested_by"]),
                         (self.s.OCL, "OCL-EMP", "ocl"))

    def test_ocl_disabled_blocks_item_defaults_even_with_admin_flag(self):
        self.f.db.get_single_value.side_effect = lambda dt, field: int(field == "allow_administrator_request_creation")
        a = module(HERE / "api.py", frappe=self.f, s=self.s)
        with self.assertRaises(PermissionDenied):
            a.get_item_defaults("ITEM", "OFL-EMP")

    def test_ocl_controller_audit_company(self):
        class Document:
            def set(self, field, value):
                setattr(self, field, value)
        c = module(CONTROLLER / "internal_material_request.py", frappe=self.f,
                   s=self.s, Document=Document, nowdate=lambda: "2026-12-28")
        doc = c.InternalMaterialRequest()
        doc.company = self.s.COMPANY
        doc.employee = "OFL-EMP"
        doc.created_by = "Administrator"
        doc.initialize_request()
        self.assertEqual((doc.company, doc.employee, doc.owner, doc.requested_by, doc.created_by),
                         (self.s.OCL, "OCL-EMP", "ocl", "ocl", "ocl"))

    def test_actual_creator_cannot_approve_delegated_imr(self):
        self.f.session.user = "Administrator"
        self.roles["Administrator"] = [self.s.APPROVER]
        doc = self.doc(self.s.COMPANY, "ofl")
        doc.created_by = "Administrator"
        doc.workflow_state = self.s.PENDING
        self.assertIs(self.p.has_permission(doc, "Administrator", "submit"), False)
        self.assertIs(self.p.has_permission(doc, "Administrator", "write"), False)


class TestDesignatedOCLGroupApproval(unittest.TestCase):
    get_all = TestOCLMultiCompany.get_all
    get_value = TestOCLMultiCompany.get_value
    doc = TestOCLMultiCompany.doc

    def setUp(self):
        TestOCLMultiCompany.setUp(self)
        self.group_enabled = True
        self.designated = {"ocl_ceo_approver": "ceo", "ocl_coo_approver": "coo",
                           "ocl_operations_approver": "peter"}
        for user in ("ceo", "coo", "peter", "outsider"):
            self.people[user] = Row(name=user, company=self.s.COMPANY, department="OFL-Dept")
            self.roles[user] = [self.s.APPROVER, self.s.REQUESTER, self.s.STORES, self.s.FINANCE]
        for user in ("ceo", "coo"):
            self.roles[user].append(self.s.CANCELLER)
        old = self.f.db.get_single_value.side_effect
        self.f.db.get_single_value.side_effect = lambda dt, field: (
            int(self.group_enabled) if field == "enable_ocl_group_approval"
            else self.designated[field] if field in self.designated else old(dt, field))

    def pending(self):
        doc = self.doc(self.s.OCL)
        doc.workflow_state = self.s.PENDING
        doc.created_by = "ocl"
        return doc

    def test_group_three_approve(self):
        for user in ("ceo", "coo", "peter"):
            self.f.session.user = user
            doc = self.pending()
            self.assertIsNone(self.p.has_permission(doc, user, "read"))
            self.assertIsNone(self.p.has_permission(doc, user, "write"))
            self.assertIsNone(self.p.has_permission(doc, user, "submit"))
            self.assertEqual(self.s.require_role(self.s.APPROVER, company=self.s.OCL).company, self.s.COMPANY)
            self.assertIn(self.s.OCL, self.p.query_conditions(user))

    def test_group_cancel_preserves_existing_roles(self):
        doc = self.pending()
        doc.workflow_state, doc.docstatus = self.s.APPROVED, 1
        for user in ("ceo", "coo", "peter"):
            self.f.session.user = user
            if user == "peter":
                self.assertIs(self.p.has_permission(doc, user, "cancel"), False)
                with self.assertRaises(PermissionDenied):
                    self.s.require_role(self.s.CANCELLER, company=self.s.OCL, activation=False)
            else:
                self.assertIsNone(self.p.has_permission(doc, user, "write"))
                self.assertIsNone(self.p.has_permission(doc, user, "cancel"))
                self.s.require_role(self.s.CANCELLER, company=self.s.OCL, activation=False)

    def test_group_off_and_non_designated_denied(self):
        self.assertIs(self.p.has_permission(self.pending(), "outsider", "read"), False)
        self.group_enabled = False
        self.assertIs(self.p.has_permission(self.pending(), "ceo", "submit"), False)
        self.assertIs(self.p.has_permission(self.pending(), "ceo", "read"), False)

    def test_group_no_new_ocl_or_draft_edit(self):
        self.assertIs(self.p.has_permission(self.doc(self.s.OCL, new=True), "ceo", "create"), False)
        self.assertIs(self.p.has_permission(self.doc(self.s.OCL), "ceo", "write"), False)
        self.f.session.user = "ceo"
        self.assertEqual(self.s.require_role(self.s.REQUESTER).company, self.s.COMPANY)
        with self.assertRaises(PermissionDenied):
            self.s.require_role(self.s.REQUESTER, company=self.s.OCL)

    def test_group_no_self_approval(self):
        doc = self.pending()
        doc.created_by = "ceo"
        self.assertIs(self.p.has_permission(doc, "ceo", "submit"), False)
        self.assertIs(self.p.has_permission(doc, "ceo", "write"), False)
        doc.created_by, doc.requested_by = "ocl", "ceo"
        self.assertIs(self.p.has_permission(doc, "ceo", "submit"), False)

    def test_group_other_roles_not_extended(self):
        self.f.session.user = "peter"
        self.assertEqual(self.p.roles_for_company("peter", self.s.OCL), {self.s.APPROVER})
        for role in (self.s.STORES, self.s.FINANCE):
            with self.assertRaises(PermissionDenied):
                self.s.require_role(role, company=self.s.OCL)
        self.assertIs(self.p.has_permission(self.pending(), "peter", "export"), False)

    def test_group_denied_when_disabled_or_role_revoked(self):
        self.f.session.user = "ceo"
        self.enabled = False
        self.assertIs(self.p.has_permission(self.pending(), "ceo", "submit"), False)
        with self.assertRaises(PermissionDenied):
            self.s.require_role(self.s.APPROVER, company=self.s.OCL)
        self.enabled = True
        self.roles["ceo"].remove(self.s.APPROVER)
        self.assertIs(self.p.has_permission(self.pending(), "ceo", "submit"), False)

    def test_group_wrong_department_or_disabled_user_denied(self):
        self.people["ceo"].department = "OCL-Dept"
        self.assertIs(self.p.has_permission(self.pending(), "ceo", "read"), False)
        self.people["ceo"].department = "OFL-Dept"
        self.user_enabled = False
        self.assertIs(self.p.has_permission(self.pending(), "ceo", "read"), False)

    def test_group_notifications_include_only_designated_approvers(self):
        n = module(HERE / "notifications.py", frappe=self.f, s=self.s)
        self.f.get_all.side_effect = lambda dt, **kw: (
            ["ceo", "coo", "peter", "outsider"] if dt == "Has Role" else self.get_all(dt, **kw))
        self.assertEqual(n.users_with_role(self.s.APPROVER, self.s.OCL), {"ceo", "coo", "peter"})
        self.assertEqual(n.users_with_role(self.s.STORES, self.s.OCL), set())


class TestOCLGroupSettings(unittest.TestCase):
    setUp = TestDesignatedOCLGroupApproval.setUp
    get_all = TestDesignatedOCLGroupApproval.get_all
    get_value = TestDesignatedOCLGroupApproval.get_value
    """Settings tests use the actual settings controller and isolate DB reads."""
    def settings(self):
        path = HERE.parent / "okavango_enhancements/doctype/internal_material_request_settings/internal_material_request_settings.py"
        m = module(path, frappe=self.f, s=self.s, cint=lambda v: int(v or 0), Document=Row)
        self.f.session.user = "Administrator"
        self.roles["Administrator"] = [self.s.CONFIG]
        self.roles["monitor"].append(self.s.CONFIG)
        self.group_enabled = False
        return m.InternalMaterialRequestSettings(
            enable_ocl_group_approval=1, ocl_ceo_approver="ceo",
            ocl_coo_approver="coo", ocl_operations_approver="peter",
            approval_reminder_hours=2, issue_reminder_minutes=60,
            prohibited_accounts=[], enabled=0, enable_ocl_imr=0, notifications_enabled=0)

    def test_only_admin_can_activate_or_replace_allowlist(self):
        doc = self.settings()
        self.f.session.user = "monitor"
        with self.assertRaisesRegex(PermissionDenied, "Only Administrator"):
            doc.validate()
        self.group_enabled = True
        doc["ocl_operations_approver"] = "outsider"
        with self.assertRaisesRegex(PermissionDenied, "Only Administrator"):
            doc.validate()

    def test_admin_can_configure_three_existing_approvers(self):
        self.settings().validate()

    def test_duplicate_or_blank_users_rejected(self):
        doc = self.settings()
        doc["ocl_operations_approver"] = "ceo"
        with self.assertRaisesRegex(ValidationError, "three distinct"):
            doc.validate()
        doc["ocl_operations_approver"] = ""
        with self.assertRaisesRegex(ValidationError, "three distinct"):
            doc.validate()

    def test_non_approver_rejected(self):
        doc = self.settings()
        self.roles["peter"].remove(self.s.APPROVER)
        with self.assertRaisesRegex(ValidationError, "active OFL IMR Approver"):
            doc.validate()


class TestAdministratorBothCompanies(unittest.TestCase):
    get_all = TestOCLMultiCompany.get_all
    get_value = TestOCLMultiCompany.get_value
    doc = TestOCLMultiCompany.doc

    def setUp(self):
        TestOCLMultiCompany.setUp(self)
        self.f.session.user = "Administrator"
        self.roles["Administrator"] = [self.s.REQUESTER, self.s.APPROVER, self.s.CANCELLER, self.s.CONFIG]
        self.admin_flags = {
            "allow_administrator_request_creation": True,
            "allow_administrator_ocl_request_creation": True,
            "allow_administrator_approval": True
        }
        old = self.f.db.get_single_value.side_effect
        self.f.db.get_single_value.side_effect = lambda dt, field: (
            int(self.admin_flags[field]) if field in self.admin_flags else old(dt, field))
        old_value = self.f.db.get_value.side_effect
        self.f.db.get_value.side_effect = lambda dt, name, field, **kw: (
            {"OFL-EMP": "ofl", "OCL-EMP": "ocl"}.get(name)
            if dt == "Employee" and field == "user_id" else old_value(dt, name, field, **kw))

    def pending(self, company, creator=None):
        user = "ocl" if company == self.s.OCL else "ofl"
        doc = self.doc(company, user)
        doc["workflow_state"] = self.s.PENDING
        doc["created_by"] = creator or user
        return doc

    def test_admin_context_populates_both_companies(self):
        a = module(HERE / "api.py", frappe=self.f, s=self.s)
        for employee, user, company, department in (
                ("OFL-EMP", "ofl", self.s.COMPANY, "OFL-Dept"),
                ("OCL-EMP", "ocl", self.s.OCL, "OCL-Dept")):
            context = a.get_request_context(employee)
            self.assertEqual((context["employee"], context["requested_by"], context["company"], context["department"]),
                             (employee, user, company, department))
            self.assertIsNone(self.p.has_permission(self.doc(company, new=True), "Administrator", "create"))

    def test_admin_ocl_only_default_context_and_no_ofl_delegation(self):
        self.admin_flags["allow_administrator_request_creation"] = False
        a = module(HERE / "api.py", frappe=self.f, s=self.s)
        self.assertEqual(a.get_request_context()["company"], self.s.OCL)
        with self.assertRaises(PermissionDenied):
            a.get_request_context("OFL-EMP")

    def test_admin_ocl_flag_and_activation_required(self):
        self.admin_flags["allow_administrator_ocl_request_creation"] = False
        for toggle in (False, True):
            self.admin_flags["allow_administrator_ocl_request_creation"] = toggle
            if toggle:
                self.enabled = False
            self.assertIs(self.p.has_permission(self.doc(self.s.OCL, new=True), "Administrator", "create"), False)
            with self.assertRaises(PermissionDenied):
                self.s.delegated_employee("OCL-EMP")
        self.assertEqual(self.s.delegated_employee("OFL-EMP")[1], "ofl")

    def test_admin_actual_creator_immutable_for_ocl(self):
        class Document:
            def set(self, field, value):
                setattr(self, field, value)
        c = module(CONTROLLER / "internal_material_request.py", frappe=self.f, s=self.s,
                   Document=Document, nowdate=lambda: "2026-12-29")
        doc = c.InternalMaterialRequest()
        doc.company, doc.employee, doc.created_by = self.s.COMPANY, "OCL-EMP", "forged"
        doc.initialize_request()
        self.assertEqual((doc.company, doc.employee, doc.owner, doc.requested_by, doc.created_by),
                         (self.s.OCL, "OCL-EMP", "ocl", "ocl", "Administrator"))

    def test_admin_can_approve_others_both_companies_without_employee(self):
        for company in self.s.COMPANIES:
            doc = self.pending(company)
            self.assertIsNone(self.s.require_role(self.s.APPROVER, company=company))
            self.assertIsNone(self.p.has_permission(doc, "Administrator", "write"))
            self.assertIsNone(self.p.has_permission(doc, "Administrator", "submit"))

    def test_admin_approval_requires_independent_flag_and_ocl_activation(self):
        self.admin_flags["allow_administrator_approval"] = False
        for company in self.s.COMPANIES:
            with self.assertRaises(PermissionDenied):
                self.s.require_role(self.s.APPROVER, company=company)
            self.assertIs(self.p.has_permission(self.pending(company), "Administrator", "submit"), False)
        self.admin_flags["allow_administrator_approval"] = True
        self.enabled = False
        with self.assertRaises(PermissionDenied):
            self.s.require_role(self.s.APPROVER, company=self.s.OCL)
        self.assertIsNone(self.s.require_role(self.s.APPROVER, company=self.s.COMPANY))

    def test_admin_cannot_approve_own_delegated_request_either_company(self):
        for company in self.s.COMPANIES:
            doc = self.pending(company, "Administrator")
            self.assertIs(self.p.has_permission(doc, "Administrator", "submit"), False)
            self.assertIs(self.p.has_permission(doc, "Administrator", "write"), False)
            doc["workflow_state"] = self.s.APPROVED
            with self.assertRaisesRegex(PermissionDenied, "actual creator"):
                self.s.create_stock_entry(doc)
            self.f.new_doc.assert_not_called()

    def test_admin_flag_does_not_grant_other_roles_or_companies(self):
        for role, company in ((self.s.STORES, self.s.OCL), (self.s.REQUESTER, self.s.OCL),
                              (self.s.APPROVER, "Other Company")):
            with self.assertRaises(PermissionDenied):
                self.s.require_role(role, company=company)
        self.f.session.user = "ofl"
        with self.assertRaises(PermissionDenied):
            self.s.require_role(self.s.APPROVER, company=self.s.OCL)

    def test_admin_cannot_delegate_to_disabled_or_wrong_department(self):
        self.people["ocl"]["department"] = "OFL-Dept"
        with self.assertRaises(PermissionDenied):
            self.s.delegated_employee("OCL-EMP")
        self.people["ocl"]["department"] = "OCL-Dept"
        self.roles["ocl"] = []
        with self.assertRaises(PermissionDenied):
            self.s.delegated_employee("OCL-EMP")
        self.roles["ocl"] = [self.s.REQUESTER]
        self.user_enabled = False
        with self.assertRaises(PermissionDenied):
            self.s.delegated_employee("OCL-EMP")

    def test_only_admin_can_change_new_settings(self):
        path = HERE.parent / "okavango_enhancements/doctype/internal_material_request_settings/internal_material_request_settings.py"
        m = module(path, frappe=self.f, s=self.s, cint=lambda v: int(v or 0), Document=Row)
        self.f.session.user = "monitor"
        for field in ("allow_administrator_ocl_request_creation", "allow_administrator_approval"):
            doc = m.InternalMaterialRequestSettings(**self.admin_flags)
            doc[field] = False
            with self.assertRaisesRegex(PermissionDenied, "Only Administrator"):
                doc.validate()


if __name__ == "__main__":
    unittest.main(verbosity=2)
