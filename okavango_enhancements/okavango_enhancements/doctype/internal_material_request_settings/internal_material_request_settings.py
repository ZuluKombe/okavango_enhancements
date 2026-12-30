import frappe
from frappe.model.document import Document
from frappe.utils import cint
from okavango_enhancements.imr import service as s


class InternalMaterialRequestSettings(Document):
    def validate(self):
        s.require_role(s.CONFIG, employee=False)
        for field in ("allow_administrator_request_creation",
                      "allow_administrator_ocl_request_creation", "allow_administrator_approval"):
            previous = cint(frappe.db.get_single_value(s.SETTINGS, field))
            if cint(self.get(field)) != previous and frappe.session.user != "Administrator":
                s.deny("Only Administrator may configure Administrator IMR creation and approval.")
        group_fields = ("enable_ocl_group_approval",) + s.OCL_GROUP_APPROVER_FIELDS
        for field in group_fields:
            old = frappe.db.get_single_value(s.SETTINGS, field)
            new = self.get(field)
            changed = (cint(new) != cint(old) if field == "enable_ocl_group_approval"
                       else (new or "") != (old or ""))
            if changed and frappe.session.user != "Administrator":
                s.deny("Only Administrator may configure OCL group approval.")
        if cint(self.enable_ocl_group_approval):
            users = [self.get(field) for field in s.OCL_GROUP_APPROVER_FIELDS]
            if not all(users) or len(set(users)) != len(users):
                frappe.throw("Select three distinct OCL group approvers.")
            for user in users:
                employee = s.employee_for(user, required=False)
                if (not employee or employee.company != s.COMPANY
                    or frappe.db.get_value("Department", employee.department, "company") != s.COMPANY
                    or s.APPROVER not in frappe.get_roles(user)):
                    frappe.throw("Each OCL group approver must be an active OFL IMR Approver.")
        if cint(self.approval_reminder_hours) < 1 or cint(self.issue_reminder_minutes) < 1:
            frappe.throw("Reminder intervals must be positive.")
        accounts = set()
        companies_with_prohibitions = set()
        for row in self.prohibited_accounts:
            if row.account in accounts:
                frappe.throw("Duplicate prohibited account.")
            company = frappe.db.get_value("Account", row.account, "company")
            if company not in s.COMPANIES:
                frappe.throw("Prohibited accounts must belong to OFL or OCL.")
            companies_with_prohibitions.add(company)
            accounts.add(row.account)
        if self.enabled:
            if s.COMPANY not in companies_with_prohibitions:
                frappe.throw("Finance must define prohibited accounts.")
            if frappe.db.get_value("Stock Entry Type", s.STOCK_ENTRY_TYPE, "purpose") != "Material Issue":
                frappe.throw("The existing Gifts and Donations Stock Entry Type is not a Material Issue.")
            if cint(frappe.db.get_single_value("Stock Settings", "allow_negative_stock")):
                frappe.throw("Resolve negative-stock configuration before enabling IMR.")
        if cint(self.enable_ocl_imr):
            if s.OCL not in companies_with_prohibitions:
                frappe.throw("Finance must define OCL prohibited accounts.")
            if frappe.db.get_value("Stock Entry Type", s.STOCK_ENTRY_TYPE, "purpose") != "Material Issue":
                frappe.throw("The Gifts and Donations Stock Entry Type must be a Material Issue.")
            if cint(frappe.db.get_single_value("Stock Settings", "allow_negative_stock")):
                frappe.throw("Resolve negative-stock configuration before enabling OCL IMR.")
            if not frappe.db.exists(s.MAPPING, {"company": s.OCL, "enabled": 1}):
                frappe.throw("Configure approved OCL account mappings first.")
            if frappe.db.get_value("Workflow", {"document_type": s.IMR, "is_active": 1}, "send_email_alert"):
                frappe.throw("Disable native workflow emails to prevent cross-company IMR alerts.")
        if self.notifications_enabled:
            groups = [(s.COMPANY, self.operations_escalation_user, self.coo_escalation_user)]
            if cint(self.enable_ocl_imr):
                groups.append((s.OCL, self.ocl_operations_escalation_user, self.ocl_coo_escalation_user))
            for company, operations, executive in groups:
                for user in (operations, executive):
                    employee = s.employee_for(user, required=False) if user else None
                    if not employee or (employee.company != company
                        and not (company == s.OCL and cint(self.enable_ocl_group_approval)
                                 and user in [self.get(field) for field in s.OCL_GROUP_APPROVER_FIELDS]
                                 and s.APPROVER in frappe.get_roles(user))):
                        frappe.throw(f"Configure active escalation users for {company}.")
