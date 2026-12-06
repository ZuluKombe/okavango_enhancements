import frappe
from frappe.utils import cint

SETTINGS = "Okavango Manufacturing Settings"


def job_cards_enabled():
    """Job Cards remain enabled unless explicitly switched off."""
    value = frappe.db.get_single_value(
        SETTINGS, "enable_job_cards"
    )

    if value is None or value == "":
        return True

    return bool(cint(value))
