"""HRMS v15 Salary Slip adapter, preserving its native controller."""
import frappe
from hrms.payroll.doctype.salary_slip import salary_slip_loan_utils
from hrms.payroll.doctype.salary_slip.salary_slip import SalarySlip

from .payroll_compat import payroll_scope


class OkavangoSalarySlip(SalarySlip):
    @frappe.whitelist()
    def get_emp_and_working_day_details(self):
        with payroll_scope(self, salary_slip_loan_utils):
            return super().get_emp_and_working_day_details()

    def calculate_net_pay(self, skip_tax_breakup_computation=False):
        with payroll_scope(self, salary_slip_loan_utils):
            return super().calculate_net_pay(skip_tax_breakup_computation)
