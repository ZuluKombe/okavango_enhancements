import hashlib

import frappe
from frappe.model.document import Document
from frappe.utils import cint

from okavango_enhancements.imr import service as s


class InternalMaterialRequestAccountMapping(Document):

    def autoname(self):
        key = "\x1f".join((
            self.company or "",
            self.request_purpose or "",
            self.department or ""
        ))

        self.name = "IMR-MAP-" + hashlib.sha256(
            key.encode()
        ).hexdigest()

    def validate(self):
        s.require_role(s.CONFIG, employee=False)

        if self.company not in s.COMPANIES:
            frappe.throw("Invalid IMR mapping company.")

        s.validate_request_purpose(
            self.request_purpose,
            require_enabled=bool(cint(self.enabled))
        )

        if not self.department or not frappe.db.exists(
            "Department", self.department
        ):
            frappe.throw("A valid department is required.")

        if frappe.db.get_value(
            "Department",
            self.department,
            "company"
        ) not in ((self.company, None, "") if self.company == s.COMPANY else (self.company,)):
            frappe.throw(
                "The department belongs to another company."
            )

        old = self.get_doc_before_save()

        if old:
            for field in (
                "company",
                "request_purpose",
                "department"
            ):
                if self.get(field) != old.get(field):
                    frappe.throw(
                        "Mapping identity cannot be changed; "
                        "disable it and create the correct mapping."
                    )

        s.validate_account(
            self.expense_account,
            self.cost_center, company=self.company
        )

    def on_trash(self):
        frappe.throw(
            "Disable account mappings rather than deleting them."
        )
