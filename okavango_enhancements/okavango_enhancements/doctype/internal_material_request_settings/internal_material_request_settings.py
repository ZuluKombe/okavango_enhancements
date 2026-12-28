import frappe
from frappe.model.document import Document
from frappe.utils import cint
from okavango_enhancements.imr import service as s


class InternalMaterialRequestSettings(Document):
    def validate(self):
        s.require_role(s.CONFIG, employee=False)
        previous = cint(frappe.db.get_single_value(s.SETTINGS, "allow_administrator_request_creation"))
        if cint(self.allow_administrator_request_creation) != previous and frappe.session.user != "Administrator":
            s.deny("Only Administrator may change delegated request creation.")
        if cint(self.approval_reminder_hours) < 1 or cint(self.issue_reminder_minutes) < 1:
            frappe.throw("Reminder intervals must be positive.")
        accounts = set()
        for row in self.prohibited_accounts:
            if row.account in accounts:
                frappe.throw("Duplicate prohibited account.")
            if frappe.db.get_value("Account", row.account, "company") != s.COMPANY:
                frappe.throw("Prohibited accounts must belong to Okavango Foods Limited.")
            accounts.add(row.account)
        if self.enabled:
            if not accounts:
                frappe.throw("Finance must define prohibited accounts.")
            if frappe.db.get_value("Stock Entry Type", s.STOCK_ENTRY_TYPE, "purpose") != "Material Issue":
                frappe.throw("The existing Gifts and Donations Stock Entry Type is not a Material Issue.")
            if cint(frappe.db.get_single_value("Stock Settings", "allow_negative_stock")):
                frappe.throw("Resolve negative-stock configuration before enabling IMR.")
        if self.notifications_enabled:
            for user in (self.operations_escalation_user, self.coo_escalation_user):
                if not user or not s.employee_for(user, required=False):
                    frappe.throw("Configure active OFL Operations and COO escalation users.")
