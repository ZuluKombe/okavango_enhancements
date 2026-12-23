import frappe
from frappe.model.document import Document


class IMRRequestPurpose(Document):

    def normalize_purpose_name(self):
        self.purpose_name = (self.purpose_name or "").strip()

        if not self.purpose_name:
            frappe.throw("Request Purpose is required.")

        if len(self.purpose_name) > 140:
            frappe.throw(
                "Request Purpose cannot exceed 140 characters."
            )

    def before_naming(self):
        self.normalize_purpose_name()

    def validate(self):
        self.normalize_purpose_name()

        if self.name != self.purpose_name:
            frappe.throw(
                "Request Purpose must match its document name."
            )

        if not self.is_new():
            old = self.get_doc_before_save()

            if old and old.purpose_name != self.purpose_name:
                frappe.throw(
                    "Existing IMR Request Purposes cannot be renamed."
                )

    def before_rename(self, olddn, newdn, merge=False):
        frappe.throw(
            "IMR Request Purposes cannot be renamed or merged."
        )

    def on_trash(self):
        frappe.throw(
            "IMR Request Purposes cannot be deleted. "
            "Disable the purpose instead."
        )
