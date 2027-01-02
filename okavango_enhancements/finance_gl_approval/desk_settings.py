"""Explicit Administrator activation of the existing GL gate on the QA site.

Legacy site-config activation always takes precedence. A Desk setting can
only add the existing gate on the named staging site and cannot downgrade it.
"""
import frappe
from frappe.utils import cint

SITE = "okavango-staging.fsn.frappe.cloud"
SETTINGS = "Okavango GL Approval Settings"
APPROVERS = ("chanda.masabo@okavangofoods.net", "tita.masabo@okavangofoods.net")
ROLE = "Okavango GL Final Approver"
FLAG = "okavango_finance_gl_approval_enabled"
WORKFLOWS = {
    "Journal Entry": "Okavango GL Journal Entry Executive Approval",
    "Payment Entry": "Okavango GL Payment Entry Executive Approval",
}


def active():
    # A copied staging singleton must never activate production or another clone.
    if frappe.local.site != SITE:
        return False
    if not frappe.db.exists("DocType", SETTINGS):
        return False
    return cint(frappe.db.get_single_value(SETTINGS, "enabled")) == 1


def seed():
    """Schema only; no role, workflow, account, or activation changes."""
    if frappe.local.site != SITE:
        return
    if not frappe.db.exists("DocType", SETTINGS):
        frappe.reload_doc("okavango_enhancements", "doctype",
                          "okavango_gl_approval_settings", force=True)
        frappe.clear_cache(doctype=SETTINGS)
    if not frappe.db.exists("DocType", SETTINGS):
        frappe.throw("GL approval settings schema was not installed.")
    meta = frappe.get_meta(SETTINGS)
    if not meta.issingle or not meta.has_field("enabled"):
        frappe.throw("GL approval settings schema is incomplete.")


def validate_settings(doc):
    if frappe.session.user != "Administrator":
        frappe.throw("Only Administrator may configure staging GL approval.", frappe.PermissionError)
    if frappe.local.site != SITE:
        frappe.throw("Desk GL approval configuration is staging-only.", frappe.PermissionError)
    enabled = cint(doc.get("enabled")) == 1
    if not enabled:
        if active():
            frappe.throw("The active GL control cannot be disabled from Desk.", frappe.PermissionError)
        return
    if cint(frappe.conf.get(FLAG, 0)) == 1:
        frappe.throw("The existing site-config GL policy is already active; Desk must not override it.")
    for user in APPROVERS:
        if not frappe.db.get_value("User", user, "enabled") or ROLE not in frappe.get_roles(user):
            frappe.throw("Both existing named executive accounts must be enabled and hold the GL Final Approver role.")
    for doctype, workflow in WORKFLOWS.items():
        names = frappe.get_all("Workflow", filters={"document_type": doctype, "is_active": 1}, pluck="name")
        if names != [workflow]:
            frappe.throw("Expected exactly one active executive GL workflow for " + doctype)
        wf = frappe.get_doc("Workflow", workflow)
        if wf.workflow_state_field != "workflow_state" or not any(
            t.state == "Pending Executive Approval" and t.action == "Approve and Post"
            and t.next_state == "Approved" and t.allowed == ROLE
            and not cint(t.allow_self_approval) for t in wf.transitions
        ):
            frappe.throw("Existing executive approval transition is missing or incompatible for " + doctype)
        meta = frappe.get_meta(doctype)
        for field in ("custom_gl_prepared_by", "custom_gl_sent_at", "custom_gl_approved_by",
                      "custom_gl_approved_at", "custom_gl_last_rejected_by",
                      "custom_gl_last_rejected_at", "custom_gl_rejection_reason"):
            if not meta.has_field(field):
                frappe.throw("Existing GL approval audit field is missing: " + doctype + "." + field)
