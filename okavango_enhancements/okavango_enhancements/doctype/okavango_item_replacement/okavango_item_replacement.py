import frappe
from frappe import _
from frappe.model.document import Document


class OkavangoItemReplacement(Document):

    def validate(self):
        from okavango_enhancements.item_replacement.api import (
            DRAFT_FLOW_READY,
            feature_enabled,
        )

        if not DRAFT_FLOW_READY:
            frappe.throw(
                _("Item Replacement is under development.")
            )

        if not feature_enabled(self.company):
            frappe.throw(
                _("Item Replacement is disabled.")
            )

        if self.is_new():
            if not frappe.flags.get(
                "okavango_replacement_creation"
            ):
                frappe.throw(
                    _("Use the authorised Sales Invoice "
                      "replacement process.")
                )
        else:
            from okavango_enhancements.item_replacement.stores import (
                validate_store_draft,
            )

            validate_store_draft(self)

            from okavango_enhancements.item_replacement.verification import (
                validate_physical_verification,
            )

            validate_physical_verification(self)

        if not self.customer_confirmed:
            frappe.throw(
                _("Customer confirmation is required.")
            )

    def before_submit(self):
        frappe.throw(
            _("Stores submission is not yet enabled.")
        )

    def on_trash(self):
        frappe.throw(
            _("Replacement records cannot be deleted.")
        )
