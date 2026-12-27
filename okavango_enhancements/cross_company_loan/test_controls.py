"""Unit-level controls tests. Native Frappe transactions require staging tests."""
import importlib
import sys
import types
import unittest
from decimal import Decimal
from unittest.mock import Mock, patch

# Permit these control-unit tests to run without a bench.
try:
    import frappe  # noqa: F401
except ImportError:
    fake = types.ModuleType("frappe")
    fake.whitelist = lambda **kwargs: lambda fn: fn
    utils = types.ModuleType("frappe.utils")
    utils.cint = lambda x: int(x or 0)
    from datetime import date
    utils.getdate = lambda x=None: date.fromisoformat(str(x)) if x else date.today()
    with patch.dict(sys.modules, {"frappe": fake, "frappe.utils": utils}):
        controls = importlib.import_module("okavango_enhancements.cross_company_loan.controls")
else:
    controls = importlib.import_module("okavango_enhancements.cross_company_loan.controls")

from okavango_enhancements.cross_company_loan.accounting import ExpectedMovement


class Doc(dict):
    __getattr__ = dict.get

    def get_doc_before_save(self):
        return self.get("old")

    def is_new(self):
        return bool(self.get("new"))


class Rejected(Exception):
    pass


class ControlsTest(unittest.TestCase):
    def setUp(self):
        self.f = Mock()
        self.f.PermissionError = Rejected
        self.f.throw.side_effect = lambda msg, *a: (_ for _ in ()).throw(Rejected(msg))
        self.f.session.user = "finance@example.invalid"
        self.f.local.site = controls.SITE
        self.f.get_roles.return_value = ["Salary Advance Finance"]
        self.f.db.exists.return_value = False
        self.patch = patch.object(controls, "frappe", self.f)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.own = ExpectedMovement(controls.OWNER, "Advance", Decimal(500), Decimal(0))
        self.due = ExpectedMovement(controls.OWNER, "Due To", Decimal(0), Decimal(500))
        self.from_ = ExpectedMovement(controls.FUNDER, "Due From", Decimal(500), Decimal(0))
        self.bank = ExpectedMovement(controls.FUNDER, "Bank", Decimal(0), Decimal(500))
        self.moves = (self.own, self.due, self.from_, self.bank)

    def test_unauthorized_finance(self):
        for user, roles in [("Guest", []), ("Administrator", ["Salary Advance Finance"]),
                            ("employee", ["Employee"]), ("hr", ["HR Manager"])]:
            self.f.session.user = user
            self.f.get_roles.return_value = roles
            with self.subTest(user=user), self.assertRaises(Rejected):
                controls.require_finance()

    def test_authorized_finance(self):
        controls.require_finance()
        self.f.throw.assert_not_called()

    def test_disabled_policy(self):
        with patch.object(controls, "settings", return_value=None), self.assertRaises(Rejected):
            controls.require_config()

    def test_wrong_site(self):
        self.f.local.site = "production.invalid"
        with patch.object(controls, "settings", return_value=Doc(enabled=1)), self.assertRaises(Rejected):
            controls.require_config()

    def test_unprepared_resolver(self):
        with patch.object(controls, "settings", return_value=Doc(enabled=1)), \
             patch.object(controls, "resolver_ready", return_value=False), self.assertRaises(Rejected):
            controls.require_config()

    def test_api_forged_journal(self):
        with self.assertRaises(Rejected):
            controls.guard_journal(Doc(new=True, custom_cross_company_loan="loan"))

    def test_journal_link_removal(self):
        old = Doc(custom_cross_company_loan="loan")
        with self.assertRaises(Rejected):
            controls.guard_journal(Doc(old=old))

    def test_plain_journal_unaffected(self):
        controls.guard_journal(Doc())
        self.f.throw.assert_not_called()

    def test_direct_managed_disbursement_blocked(self):
        with self.assertRaises(Rejected):
            controls.guard_disbursement(Doc(custom_cross_company_funding_journal="JE", against_loan="loan"))

    def test_direct_managed_cancel_blocked(self):
        with self.assertRaises(Rejected):
            controls.protect_managed_ld(Doc(custom_cross_company_funding_journal="JE", against_loan="loan"))

    def test_enabled_oc_employee_direct_disbursement_blocked(self):
        self.f.db.get_value.return_value = Doc(company=controls.OWNER, applicant_type="Employee", repay_from_salary=1)
        with patch.object(controls, "settings", return_value=Doc(enabled=1)), self.assertRaises(Rejected):
            controls.guard_disbursement(Doc(against_loan="loan"))

    def test_disabled_legacy_disbursement_untouched(self):
        with patch.object(controls, "settings", return_value=None):
            controls.guard_disbursement(Doc(against_loan="loan"))
        self.f.throw.assert_not_called()

    def test_ofl_disbursement_untouched(self):
        self.f.db.get_value.return_value = Doc(company=controls.FUNDER, applicant_type="Employee", repay_from_salary=1)
        with patch.object(controls, "settings", return_value=Doc(enabled=1)):
            controls.guard_disbursement(Doc(against_loan="loan"))
        self.f.throw.assert_not_called()

    def test_duplicate_reference_rejected(self):
        self.f.db.sql.return_value = [("mode",)]
        self.f.db.exists.return_value = "JE"
        with self.assertRaises(Rejected):
            controls.reject_duplicate_reference("mode", "ref")

    def test_gl_exact_and_extra_or_missing_rejected(self):
        rows = [Doc(company=r.company, account=r.account, debit=r.debit, credit=r.credit) for r in self.moves]
        self.f.get_all.return_value = rows[:2]
        controls.verify_gl("Loan Disbursement", "LD", self.moves[:2])
        for wrong in ([], rows[:1], rows, [Doc(company=controls.FUNDER, account="Advance", debit=500, credit=0), rows[1]]):
            with self.subTest(wrong=wrong), self.assertRaises(Rejected):
                self.f.get_all.return_value = wrong
                controls.verify_gl("Loan Disbursement", "LD", self.moves[:2])

    def test_funding_rows_exact(self):
        doc = Doc(company=controls.FUNDER, voucher_type="Journal Entry", multi_currency=0,
                  cheque_no="ref", cheque_date="2026-12-27", posting_date="2026-12-27")
        doc["accounts"] = [Doc(account=r.account, debit=r.debit, credit=r.credit,
                               debit_in_account_currency=r.debit, credit_in_account_currency=r.credit,
                               account_currency="ZMW", exchange_rate=1) for r in self.moves[2:]]
        controls.require_matching_rows(doc, self.moves)
        for field, value in (("company", controls.OWNER), ("cheque_no", ""), ("multi_currency", 1),
                             ("custom_operational_payment_request", "OPR"), ("cheque_date", "2026-12-26")):
            with self.subTest(field=field), self.assertRaises(Rejected):
                controls.require_matching_rows(Doc(doc, **{field: value}), self.moves)
        doc.accounts[1]["credit"] = Decimal(499)
        with self.assertRaises(Rejected):
            controls.require_matching_rows(doc, self.moves)

    def test_no_cancel_with_repayment(self):
        self.f.db.exists.return_value = True
        self.f.db.sql.return_value = [("loan",)]
        with patch.object(controls, "require_executive"), self.assertRaises(Rejected):
            controls.before_funding_cancel(Doc(custom_cross_company_loan="loan"))

    def test_ordinary_journal_submit_cancel_untouched(self):
        controls.on_funding_submit(Doc())
        controls.before_funding_cancel(Doc())
        controls.after_funding_cancel(Doc())
        self.f.throw.assert_not_called()


if __name__ == "__main__":
    unittest.main()
