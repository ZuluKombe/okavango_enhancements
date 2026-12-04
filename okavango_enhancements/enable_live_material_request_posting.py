import frappe
from frappe.installer import update_site_config

from okavango_enhancements import automatic_material_issue


LIVE_SITE = "okavango.bantoo.app"


def execute():
    """Enable automatic stock posting after the live readiness checks pass."""
    if frappe.local.site != LIVE_SITE:
        return

    key = automatic_material_issue.SITE_ALLOW_KEY
    previous_site = frappe.conf.get(key)
    frappe.conf[key] = LIVE_SITE

    try:
        automatic_material_issue.enable_on_site(LIVE_SITE)
        if previous_site != LIVE_SITE:
            update_site_config(key, LIVE_SITE)
    except Exception:
        if previous_site is None:
            frappe.conf.pop(key, None)
        else:
            frappe.conf[key] = previous_site
        raise

    frappe.clear_cache()
