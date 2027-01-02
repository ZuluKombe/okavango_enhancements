"""Narrow HRMS v15 compatibility for unfunded legacy OCL salary advances.

Never rewrite a loan, application, salary flag, or accounting record. Native
HRMS still performs all accrual, demand, deduction and repayment processing.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

from . import controls

# Context is request/task local. Do not filter calls for another slip or any
# caller outside the two native Salary Slip calculation entry points.
_current_slip = ContextVar("okavango_payroll_slip", default=None)


def _unfunded_legacy(doc, row):
    if row.get("loan_product") or not row.get("name"):
        return False
    db = controls.frappe.db
    loan = db.get_value("Loan", row["name"], [
        "company", "applicant_type", "applicant", "docstatus", "status",
        "repay_from_salary", "loan_product", "disbursed_amount", "total_amount_paid",
    ], as_dict=True)
    if not loan or (
        loan.get("company") != controls.OWNER
        or loan.get("applicant_type") != "Employee"
        or loan.get("applicant") != doc.employee
        or loan.get("docstatus") != 1
        or loan.get("status") != "Sanctioned"
        or loan.get("repay_from_salary") != 1
        or loan.get("loan_product")
        or loan.get("disbursed_amount") != 0
        or loan.get("total_amount_paid") != 0
    ):
        return False
    # Do not hide inconsistent or financially active loans. Leave them to
    # native validation, rather than silently suppress a recoverable balance.
    if db.exists("Loan Disbursement", {"against_loan": row["name"], "docstatus": 1}):
        return False
    if db.exists("Loan Repayment", {"against_loan": row["name"], "docstatus": 1}):
        return False
    for doctype in ("Loan Demand", "Loan Interest Accrual"):
        if db.exists("DocType", doctype) and db.exists(
            doctype, {"loan": row["name"], "docstatus": 1}
        ):
            return False
    return True


def payroll_authorized():
    """Funding pause must not disable native payroll compatibility."""
    if not controls.supported_site():
        return False
    frappe = controls.frappe
    if not frappe.db.exists("DocType", controls.SETTINGS):
        return False
    return controls.binding_matches(frappe.get_single(controls.SETTINGS))


def wrap_selector(native):
    @wraps(native)
    def select(doc):
        rows = native(doc)
        if (_current_slip.get() is not doc or doc.company != controls.OWNER
                or not payroll_authorized()):
            return rows
        return [row for row in rows if not _unfunded_legacy(doc, row)]
    select._okavango_unfunded_legacy = True
    return select


@contextmanager
def payroll_scope(doc, loan_utils):
    # HRMS imports its calculation functions directly, but those functions
    # share this internal selector. Install a single context-gated wrapper;
    # never swap/restore a process-global function around individual calls.
    selector = loan_utils._get_loan_details
    if getattr(selector, "_okavango_unfunded_legacy", False) is not True:
        loan_utils._get_loan_details = wrap_selector(selector)
    token = _current_slip.set(doc)
    try:
        yield
    finally:
        _current_slip.reset(token)
