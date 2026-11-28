"""Read-only, deployment-blocking Finance GL approval preflight for ERPNext v15.

Never applies changes, changes user, sets a config value, or calls db.commit().
Deploy this module to the TARGET site app checkout, then run:
    bench --site <site> execute \
      okavango_enhancements.finance_gl_approval.production_preflight.inspect

Treat any warning as a release review item; no automatic go-live decision.
"""

import frappe
from frappe.utils import cint

from .controls import AUDIT_FIELDS, EXPENSE_AUDIT_FIELDS, EXPENSE_SOURCE_FIELD, FEATURE_FLAG, REASON_FIELD, SITE_KEY, USERS_KEY

FINANCE_WF = {
    "Expense Entry": "Expense Approval",
    "Payment Entry": "Okavango GL Payment Entry Executive Approval",
    "Journal Entry": "Okavango GL Journal Entry Executive Approval",
}
REQUIRED_ROLES = (
    "Okavango GL Preparer", "Okavango GL Final Approver",
    "Okavango Payment Entry Operator", "Sales User", "Accounts Manager", "Accounts User",
)


def _workflows(doctype):
    workflows = frappe.get_all(
        "Workflow", filters={"document_type": doctype},
        fields=["name", "is_active", "workflow_state_field"], limit_page_length=0,
    )
    result = []
    for wf_row in workflows:
        wf = frappe.get_doc("Workflow", wf_row.name)
        result.append({
            "name": wf.name,
            "is_active": bool(cint(wf.is_active)),
            "state_field": wf.workflow_state_field,
            "states": [
                {"name": s.state, "docstatus": cint(s.doc_status), "allow_edit": s.allow_edit}
                for s in wf.states
            ],
            "transitions": [
                {"from": t.state, "action": t.action, "to": t.next_state,
                 "role": t.allowed, "allow_self_approval": bool(cint(t.allow_self_approval)),
                 "condition": t.condition or ""}
                for t in wf.transitions
            ],
        })
    return result


def _safe_count(doctype, filters=None):
    if not frappe.db.exists("DocType", doctype):
        return None
    return frappe.db.count(doctype, filters=filters or {})


def inspect():
    """Read-only baseline inventory. Do not interpret it as deployment approval."""
    site = frappe.local.site
    enabled = bool(cint(frappe.conf.get(FEATURE_FLAG, 0)))
    configured_site = frappe.conf.get(SITE_KEY)
    report = {
        "purpose": "READ_ONLY_PRODUCTION_PREDEPLOYMENT_BASELINE",
        "site": site,
        "feature_enabled": enabled,
        "authorized_site_configured": configured_site == site,
        "approver_user_config_present": bool(frappe.conf.get(USERS_KEY)),
        "apps": frappe.get_installed_apps(),
        "roles": {}, "doctypes": {}, "warnings": [],
        "disclaimer": "No database writes, no workflow or role assignments, and no release authorisation",
    }

    if enabled:
        report["warnings"].append(
            "Finance GL approval flag is already enabled: establish who enabled it before migration."
        )
    if configured_site and configured_site != site:
        report["warnings"].append("Configured authorised site differs from the inspected site.")
    for role in REQUIRED_ROLES:
        report["roles"][role] = bool(frappe.db.exists("Role", role))

    for doctype in FINANCE_WF:
        if not frappe.db.exists("DocType", doctype):
            report["doctypes"][doctype] = {"exists": False}
            report["warnings"].append("Required DocType absent: " + doctype)
            continue
        meta = frappe.get_meta(doctype)
        fields = tuple(AUDIT_FIELDS) + (REASON_FIELD,)
        if doctype == "Journal Entry":
            fields += (EXPENSE_SOURCE_FIELD,)
        if doctype == "Expense Entry":
            fields = tuple(EXPENSE_AUDIT_FIELDS) + ("custom_gl_expense_return_reason",)
        item = {
            "exists": True,
            "is_submittable": bool(cint(meta.is_submittable)),
            "required_field_presence": {name: bool(meta.has_field(name)) for name in fields},
            "workflows": _workflows(doctype),
            "count_draft": _safe_count(doctype, {"docstatus": 0}),
            "count_submitted": _safe_count(doctype, {"docstatus": 1}),
        }
        if doctype == "Expense Entry":
            field = meta.get_field("status")
            item["status_field"] = {
                "fieldtype": field.fieldtype if field else None,
                "options": field.options.split("\n") if field and field.options else [],
            }
            item["submitted_legacy_rejected"] = _safe_count(
                doctype, {"status": "Rejected", "docstatus": 1}
            )
        if doctype == "Journal Entry":
            item["journal_entries_with_bill_no"] = frappe.db.sql(
                "SELECT COUNT(*) FROM `tabJournal Entry` WHERE COALESCE(bill_no, '') != ''"
            )[0][0]
        active = [wf for wf in item["workflows"] if wf["is_active"]]
        if len(active) > 1:
            report["warnings"].append("More than one active workflow: " + doctype)
        expected = FINANCE_WF[doctype]
        if active and active[0]["name"] != expected:
            report["warnings"].append("Current active workflow differs from tested workflow: " + doctype)
        report["doctypes"][doctype] = item

    report["hooks"] = {}
    all_hooks = frappe.get_hooks("doc_events") or {}
    for doctype in FINANCE_WF:
        raw = all_hooks.get(doctype, {})
        report["hooks"][doctype] = {
            event: list(handlers) if isinstance(handlers, (list, tuple)) else [handlers]
            for event, handlers in raw.items()
        }
    return report
