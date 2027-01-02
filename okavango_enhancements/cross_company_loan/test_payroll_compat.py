"""Regression tests for the native HRMS selector adapter (no bench required)."""
import types
import unittest
from unittest.mock import Mock, patch

from okavango_enhancements.cross_company_loan.test_controls import controls
from okavango_enhancements.cross_company_loan import payroll_compat as compat


class PayrollCompatTest(unittest.TestCase):
    def setUp(self):
        self.doc = types.SimpleNamespace(company=controls.OWNER, employee="EMP-QA")
        self.legacy = {"name": "LEGACY", "loan_product": None}
        self.funded = {"name": "FUNDED", "loan_product": "Existing Product"}
        self.rows = [self.legacy, self.funded]
        self.native = Mock(return_value=self.rows)
        self.utils = types.SimpleNamespace(_get_loan_details=self.native)
        self.loan = dict(company=controls.OWNER, applicant_type="Employee",
                         applicant=self.doc.employee, docstatus=1, status="Sanctioned",
                         repay_from_salary=1, loan_product=None, disbursed_amount=0,
                         total_amount_paid=0)
        self.db = Mock()
        self.db.get_value.return_value = self.loan
        self.db.exists.return_value = False
        self.settings_patch = patch.object(compat, "payroll_authorized", return_value=True)
        self.settings = self.settings_patch.start()
        self.addCleanup(self.settings_patch.stop)
        p = patch.object(controls, "frappe", types.SimpleNamespace(db=self.db))
        p.start()
        self.addCleanup(p.stop)

    def select(self):
        with compat.payroll_scope(self.doc, self.utils):
            return self.utils._get_loan_details(self.doc)

    def test_unfunded_legacy_excluded_funded_native_kept(self):
        self.assertEqual(self.select(), [self.funded])
        self.assertEqual(self.rows, [self.legacy, self.funded])
        self.db.get_value.assert_called_once()
        self.assertEqual(self.db.method_calls[0].args[0], "Loan")
        self.db.set_value.assert_not_called()

    def test_nonzero_and_non_sanctioned_missing_product_not_hidden(self):
        for key, value in [("disbursed_amount", 100), ("total_amount_paid", 1),
                           ("status", "Disbursed"), ("status", "Partially Disbursed"),
                           ("disbursed_amount", None)]:
            with self.subTest(key=key, value=value):
                self.db.get_value.return_value = dict(self.loan, **{key: value})
                self.assertEqual(self.select(), self.rows)

    def test_identity_mismatch_not_hidden(self):
        for key, value in [("company", "Another Company"), ("applicant", "OTHER"),
                           ("applicant_type", "Customer"), ("docstatus", 0),
                           ("repay_from_salary", 0), ("loan_product", "Changed")]:
            with self.subTest(key=key):
                self.db.get_value.return_value = dict(self.loan, **{key: value})
                self.assertEqual(self.select(), self.rows)
        self.db.get_value.return_value = None
        self.assertEqual(self.select(), self.rows)

    def test_active_documents_not_hidden(self):
        for dt in ("Loan Disbursement", "Loan Repayment", "Loan Demand", "Loan Interest Accrual"):
            with self.subTest(doctype=dt):
                self.db.exists.side_effect = lambda doctype, filters: (
                    doctype == dt or (doctype == "DocType" and filters == dt))
                self.assertEqual(self.select(), self.rows)

    def test_other_company_and_unauthorized_site_native_unchanged(self):
        self.doc.company = "Okavango Foods Limited"
        self.assertIs(self.select(), self.rows)
        self.doc.company = controls.OWNER
        self.settings.return_value = False
        self.assertIs(self.select(), self.rows)
        self.db.get_value.assert_not_called()

    def test_scope_isolated_and_restored_after_exception(self):
        with self.assertRaises(RuntimeError):
            with compat.payroll_scope(self.doc, self.utils):
                wrapper = self.utils._get_loan_details
                other = types.SimpleNamespace(company=controls.OWNER, employee="OTHER")
                self.assertIs(wrapper(other), self.rows)
                with compat.payroll_scope(self.doc, self.utils):
                    self.assertIs(self.utils._get_loan_details, wrapper)
                    self.assertEqual(wrapper(self.doc), [self.funded])
                raise RuntimeError("simulated native error")
        self.assertIs(self.utils._get_loan_details(self.doc), self.rows)


class PayrollAuthorizationTest(unittest.TestCase):
    def test_funding_switch_does_not_control_payroll(self):
        for enabled in (0, 1):
            with self.subTest(enabled=enabled):
                config = {"enabled": enabled, "authorized_site": controls.SITE}
                db = Mock()
                db.exists.return_value = True
                fake = types.SimpleNamespace(
                    db=db, get_single=Mock(return_value=config),
                    local=types.SimpleNamespace(site=controls.SITE))
                with patch.object(controls, "frappe", fake):
                    self.assertTrue(compat.payroll_authorized())

    def test_missing_or_mismatched_configuration_fails_closed(self):
        db = Mock()
        fake = types.SimpleNamespace(
            db=db, get_single=Mock(return_value={"authorized_site": "other"}),
            local=types.SimpleNamespace(site=controls.SITE))
        with patch.object(controls, "frappe", fake):
            db.exists.return_value = False
            self.assertFalse(compat.payroll_authorized())
            fake.get_single.assert_not_called()
            db.exists.return_value = True
            self.assertFalse(compat.payroll_authorized())
            with patch.object(controls, "supported_site", return_value=False):
                fake.get_single.reset_mock()
                self.assertFalse(compat.payroll_authorized())
                fake.get_single.assert_not_called()
