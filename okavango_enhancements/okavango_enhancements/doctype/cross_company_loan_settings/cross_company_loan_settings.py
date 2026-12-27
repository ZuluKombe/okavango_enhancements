import frappe
from frappe.model.document import Document

from okavango_enhancements.cross_company_loan.controls import (
    OWNER, FUNDER, SITE, require_account_shape, resolver_ready,
)


class CrossCompanyLoanSettings(Document):
    def validate(self):
        if frappe.session.user != "Administrator":
            frappe.throw("Administrator required.", frappe.PermissionError)
        if self.enabled:
            if frappe.local.site != SITE:
                frappe.throw("V1 is staging-only.")
            require_account_shape(self.due_to_account, OWNER, "Liability")
            require_account_shape(self.due_from_account, FUNDER, "Asset")
            if not resolver_ready():
                frappe.throw("Prepare the existing salary advance resolver first.")
