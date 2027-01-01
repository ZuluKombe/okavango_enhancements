"""Isolated contract tests; staging integration is a separate requirement."""
import calendar
import datetime as dt
import importlib.util
import json
import pathlib
import sys
import types
import unittest
from unittest.mock import Mock, patch


class ValidationError(Exception):
    pass


class PermissionError(Exception):
    pass


class Row(dict):
    __getattr__ = dict.__getitem__


def add_months(date, n):
    month = date.month + n - 1
    year = date.year + month // 12
    month = month % 12 + 1
    return dt.date(year, month, min(date.day, calendar.monthrange(year, month)[1]))


class TestExpiry(unittest.TestCase):
    def setUp(self):
        self.today = dt.date(2027, 1, 1)
        self.frappe = types.ModuleType("frappe")
        self.frappe.whitelist = lambda **_: lambda fn: fn
        self.frappe.parse_json = json.loads
        self.frappe.PermissionError = PermissionError
        self.frappe.session = types.SimpleNamespace(user="Administrator")
        self.frappe.throw = lambda message, exc=ValidationError: (_ for _ in ()).throw(exc(message))
        self.doc = Row(name="QA-ALLOCATION", employee="QA-EMPLOYEE", company="Okavango Foods Limited",
                       leave_type="OFL - Annual Leave", from_date=dt.date(2027, 1, 1),
                       to_date=dt.date(2027, 12, 31), docstatus=1, expired=0, carry_forward=0,
                       new_leaves_allocated=0, total_leaves_allocated=0, check_permission=Mock())
        self.frappe.get_doc = Mock(return_value=self.doc)
        self.frappe.get_all = Mock(side_effect=lambda doctype, **kwargs: self.ledger if doctype == "Leave Ledger Entry" else [Row(name=self.doc.name)])
        utils = types.ModuleType("frappe.utils")
        utils.getdate = lambda value=None: self.today if value is None else (value if isinstance(value, dt.date) else dt.date.fromisoformat(value))
        utils.flt = lambda value: float(value or 0)
        utils.add_months = add_months
        utils.add_days = lambda date, n: date + dt.timedelta(days=n)
        native = types.ModuleType("hrms.hr.doctype.leave_ledger_entry.leave_ledger_entry")
        native.expire_allocation = Mock()
        native.get_remaining_leaves = Mock(return_value=24)
        self.native = native
        module_path = pathlib.Path(__file__).resolve().parents[1] / "okavango_enhancements" / "leave_2027_expiry.py"
        spec = importlib.util.spec_from_file_location("isolated_okavango_expiry", module_path)
        self.module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"frappe": self.frappe, "frappe.utils": utils, native.__name__: native}):
            spec.loader.exec_module(self.module)
        self.ledger = []

    def complete(self, initial=0):
        self.today = dt.date(2028, 1, 1)
        self.doc.new_leaves_allocated = initial
        self.doc.total_leaves_allocated = 24
        common = dict(employee=self.doc.employee, company=self.doc.company, leave_type=self.doc.leave_type,
                      to_date=self.doc.to_date, is_carry_forward=0, is_expired=0)
        self.ledger = [Row(common, from_date=self.doc.from_date, leaves=initial)]
        self.ledger += [Row(common, from_date=add_months(self.doc.from_date, i)-dt.timedelta(days=1), leaves=2)
                        for i in range(initial//2+1, 13)]

    def call(self, expiry_date=None):
        return self.module.expire_allocation(json.dumps({"name": self.doc.name, "to_date": "2026-12-31"}), expiry_date)

    def test_zero_balance_early_ofl(self):
        with self.assertRaisesRegex(ValidationError, "before year-end"):
            self.call()
        self.native.expire_allocation.assert_not_called()

    def test_zero_balance_early_ocl(self):
        self.doc.company = "Okavango Catering Limited"
        self.doc.leave_type = "OCL - Annual Leave"
        with self.assertRaisesRegex(ValidationError, "before year-end"):
            self.call()
        self.native.expire_allocation.assert_not_called()

    def test_positive_balance_on_december_31(self):
        self.complete()
        self.today = dt.date(2027, 12, 31)
        with self.assertRaisesRegex(ValidationError, "before year-end"):
            self.call()
        self.native.expire_allocation.assert_not_called()

    def test_valid_full_year_ofl(self):
        self.complete()
        self.call()
        self.native.expire_allocation.assert_called_once_with(self.doc, expiry_date=self.module.END)
        self.frappe.get_doc.assert_called_once_with("Leave Allocation", self.doc.name, for_update=True)
        self.doc.check_permission.assert_called_once_with("write")

    def test_valid_full_year_ocl(self):
        self.doc.company = "Okavango Catering Limited"
        self.doc.leave_type = "OCL - Annual Leave"
        self.complete()
        self.call()
        self.native.expire_allocation.assert_called_once_with(self.doc, expiry_date=self.module.END)

    def test_late_initial_assignment_credit(self):
        self.complete(initial=6)
        self.call()
        self.native.expire_allocation.assert_called_once()

    def test_fully_consumed_balance_after_year_end(self):
        self.complete()
        self.native.get_remaining_leaves.return_value = 0
        self.call()
        self.native.expire_allocation.assert_called_once()

    def test_repeat_expiry_no_write(self):
        self.complete()
        self.doc.expired = 1
        self.doc.new_leaves_allocated = self.doc.total_leaves_allocated = 0
        self.call()
        self.native.expire_allocation.assert_not_called()

    def test_missing_month_rejected(self):
        self.complete()
        self.ledger.pop()
        with self.assertRaisesRegex(ValidationError, "credits incomplete"):
            self.call()
        self.native.expire_allocation.assert_not_called()

    def test_duplicate_month_rejected(self):
        self.complete()
        self.ledger[-1] = self.ledger[-2]
        with self.assertRaisesRegex(ValidationError, "Invalid monthly"):
            self.call()
        self.native.expire_allocation.assert_not_called()

    def test_wrong_expiry_date(self):
        self.complete()
        with self.assertRaisesRegex(ValidationError, "must match"):
            self.call("2027-12-30")
        self.native.expire_allocation.assert_not_called()

    def test_wrong_company(self):
        self.complete()
        self.doc.company = "Other Company"
        with self.assertRaisesRegex(ValidationError, "Invalid allocation identity"):
            self.call()
        self.native.expire_allocation.assert_not_called()

    def test_permission_rejected(self):
        self.doc.check_permission.side_effect = PermissionError("No write")
        with self.assertRaises(PermissionError):
            self.call()
        self.native.expire_allocation.assert_not_called()

    def test_historical_native_delegation(self):
        self.doc.from_date = dt.date(2026, 1, 1)
        self.doc.to_date = dt.date(2026, 12, 31)
        self.call("2026-12-31")
        self.native.expire_allocation.assert_called_once_with(self.doc, expiry_date="2026-12-31")

    def test_unmanaged_native_delegation(self):
        self.doc.leave_type = "Annual Leave"
        self.call()
        self.native.expire_allocation.assert_called_once_with(self.doc, expiry_date=None)

    def test_batch_no_action_before_due(self):
        result = self.module.expire_managed_annual_allocations("apply")
        self.assertEqual(result["status"], "Not due")
        self.native.expire_allocation.assert_not_called()

    def test_batch_preview_and_apply(self):
        self.complete()
        self.assertEqual(self.module.expire_managed_annual_allocations()["planned"], [self.doc.name])
        self.native.expire_allocation.assert_not_called()
        self.assertEqual(self.module.expire_managed_annual_allocations("apply")["expired"], [self.doc.name])
        self.native.expire_allocation.assert_called_once()

    def test_batch_nonadministrator_rejected(self):
        self.frappe.session.user = "hr@example.com"
        with self.assertRaises(PermissionError):
            self.module.expire_managed_annual_allocations("apply")
        self.native.expire_allocation.assert_not_called()


if __name__ == "__main__":
    unittest.main()
