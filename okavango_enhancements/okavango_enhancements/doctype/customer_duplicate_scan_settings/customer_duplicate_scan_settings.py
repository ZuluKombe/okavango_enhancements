import frappe
from frappe.model.document import Document

class CustomerDuplicateScanSettings(Document):
    def validate(self):
        if frappe.session.user not in ("Administrator", "zulukombe@gmail.com"):
            frappe.throw("Designated ERP administrator access required.", frappe.PermissionError)
