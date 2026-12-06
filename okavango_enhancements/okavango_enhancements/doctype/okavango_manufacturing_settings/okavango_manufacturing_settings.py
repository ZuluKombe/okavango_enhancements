import frappe
from frappe.model.document import Document
from frappe.utils import cint


class OkavangoManufacturingSettings(Document):

    def validate(self):
        previous = frappe.db.get_single_value(
            "Okavango Manufacturing Settings",
            "enable_job_cards",
        )

        old_value = 1 if previous is None else cint(previous)
        new_value = cint(self.enable_job_cards)

        if old_value != new_value:
            frappe.only_for("System Manager")
            self.flags.job_card_change = (old_value, new_value)

    def on_update(self):
        change = self.flags.get("job_card_change")

        if change:
            old_value, new_value = change

            frappe.logger(
                "okavango_enhancements", allow_site=True
            ).warning(
                "Enable Job Cards changed from %s to %s by %s",
                old_value,
                new_value,
                frappe.session.user,
            )
