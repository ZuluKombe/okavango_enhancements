import unittest
from dataclasses import replace
from decimal import Decimal

from okavango_enhancements.cross_company_loan.accounting import Ledger, expected_movements


class AccountingTargetTest(unittest.TestCase):
    def setUp(self):
        self.args = dict(
            loan_company="A", funding_company="B", currency="ZMW", amount="5000.00",
            loan_receivable=Ledger("Loan A", "A", "Asset", "", "ZMW"),
            due_to=Ledger("Due B A", "A", "Liability", "", "ZMW"),
            due_from=Ledger("Due A B", "B", "Asset", "", "ZMW"),
            bank=Ledger("Bank B", "B", "Asset", "Bank", "ZMW"),
        )

    def test_each_company_balances(self):
        rows = expected_movements(**self.args)
        for company in ("A", "B"):
            self.assertEqual(sum(r.debit-r.credit for r in rows if r.company == company), 0)
        self.assertEqual(rows[0].debit, Decimal("5000.00"))
        self.assertEqual(rows[1].credit, Decimal("5000.00"))
        self.assertEqual(rows[2].debit, Decimal("5000.00"))
        self.assertEqual(rows[3].credit, Decimal("5000.00"))
        self.assertEqual(sum(r.credit for r in rows if r.account == "Bank B"), Decimal("5000.00"))

    def test_invalid_amounts(self):
        for amount in ("0", "-1", "0.001", "NaN", "Infinity", "bad", None):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                expected_movements(**dict(self.args, amount=amount))

    def test_company_and_currency(self):
        for change in (dict(loan_company="B"), dict(currency="USD"),
                       dict(funding_company="")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                expected_movements(**(self.args | change))

    def test_bad_account_metadata(self):
        for field in ("loan_receivable", "due_to", "due_from", "bank"):
            account = self.args[field]
            for change in (dict(name=""), dict(company="C"), dict(currency="USD"),
                           dict(root_type="Expense"), dict(disabled=True), dict(is_group=True)):
                with self.subTest(field=field, change=change), self.assertRaises(ValueError):
                    expected_movements(**(self.args | {field: replace(account, **change)}))

    def test_duplicate_account(self):
        with self.assertRaises(ValueError):
            expected_movements(**(self.args | {"due_from": replace(self.args["due_from"], name="Bank B")}))

    def test_funding_nonbank(self):
        with self.assertRaises(ValueError):
            expected_movements(**(self.args | {"bank": replace(self.args["bank"], account_type="")}))

    def test_loan_account_cannot_be_bank(self):
        with self.assertRaises(ValueError):
            expected_movements(**(self.args | {"loan_receivable": replace(self.args["loan_receivable"], account_type="Bank")}))

    def test_fractional_amount(self):
        rows = expected_movements(**(self.args | {"amount": "123.45"}))
        self.assertEqual(rows[0].debit, Decimal("123.45"))
        self.assertEqual(rows[-1].credit, Decimal("123.45"))


if __name__ == "__main__":
    unittest.main()
