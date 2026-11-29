"""Read-only Finance GL production migration planning.

Never creates roles, edits workflows, alters permissions,
changes site settings, or activates Finance GL Approval.

This module is NOT a migration executor.
"""

import frappe
from frappe.utils import cint

PAYMENT_WF = "Okavango GL Payment Entry Executive Approval"
JOURNAL_WF = "Okavango GL Journal Entry Executive Approval"
EXPENSE_WF = "Expense Approval"

RECEIPT_ROLE = "Okavango Customer Receipt Poster"

def _workflow(name):
    if not frappe.db.exists("Workflow", name):
        return None
    return frappe.get_doc("Workflow", name)

def _transitions(workflow, state, action):
    return [
        t for t in workflow.transitions
        if t.state == state and t.action == action
    ]

def inspect():
    """Report required changes; make no changes whatsoever."""

    report = {
        "site": frappe.local.site,
        "mode": "READ_ONLY",
        "release_authorized": False,
        "finance_gl_enabled": bool(cint(
            frappe.conf.get(
                "okavango_finance_gl_approval_enabled", 0
            )
        )),
        "workflows": {},
        "required_actions": [],
        "release_blockers": [],
    }

    actions = report["required_actions"]
    blockers = report["release_blockers"]

    payment = _workflow(PAYMENT_WF)
    journal = _workflow(JOURNAL_WF)
    expense = _workflow(EXPENSE_WF)

    for name, wf in (
        (PAYMENT_WF, payment),
        (JOURNAL_WF, journal),
        (EXPENSE_WF, expense),
    ):
        report["workflows"][name] = {
            "exists": bool(wf),
            "active": bool(cint(wf.is_active)) if wf else None,
        }
        if not wf:
            blockers.append("Expected existing workflow missing: " + name)

    if payment:
        if cint(payment.is_active):
            blockers.append(
                "Payment workflow already active: verify activation history"
            )

        receipt = _transitions(
            payment, "Draft", "Post Customer Receipt"
        )

        if len(receipt) != 1:
            blockers.append(
                "Unexpected customer receipt transition configuration"
            )
        elif receipt[0].allowed == "Sales User":
            actions.append({
                "workflow": PAYMENT_WF,
                "change": "Verify dual-role customer receipt authorization",
                "workflow_role": "Sales User",
                "server_required_role": RECEIPT_ROLE,
                "change_existing_workflow": False,
                "note": (
                    "Approved receipt users must have both roles, "
                    "plus the necessary Payment Entry permissions."
                ),
            })
        elif receipt[0].allowed != RECEIPT_ROLE:
            blockers.append(
                "Unexpected customer receipt transition role: "
                + str(receipt[0].allowed)
            )

    if journal and cint(journal.is_active):
        blockers.append(
            "Journal workflow already active: verify activation history"
        )

    if not frappe.db.exists("Role", RECEIPT_ROLE):
        actions.append({
            "component": "Role",
            "change": "Create dedicated receipt-poster role",
            "role": RECEIPT_ROLE,
            "note": "Assign only to approved receipt users",
        })

    if expense:
        if not cint(expense.is_active):
            blockers.append(
                "Existing Expense Approval workflow is not active"
            )

        approve = _transitions(expense, "Pending", "Approve")

        if len(approve) != 1:
            blockers.append("Unexpected Expense Approve transition")
        elif (
            approve[0].allowed != "Okavango GL Final Approver"
            or cint(approve[0].allow_self_approval) != 0
        ):
            actions.append({
                "workflow": EXPENSE_WF,
                "change": "Require independent CEO/COO GL Final Approver",
                "current_role": approve[0].allowed,
                "current_self_approval": bool(
                    cint(approve[0].allow_self_approval)
                ),
                "target_role": "Okavango GL Final Approver",
                "target_self_approval": False,
            })

        old_reject = _transitions(
            expense, "Pending", "Reject"
        )

        new_return = _transitions(
            expense, "Pending", "Return for Correction"
        )

        if old_reject and not new_return:
            actions.append({
                "workflow": EXPENSE_WF,
                "change": "Convert future Reject action to Return for Correction",
                "preserve_historical_rejected_state": True,
            })
        elif len(new_return) != 1 or old_reject:
            blockers.append(
                "Unexpected Expense rejection/return transitions"
            )

        resubmit = _transitions(
            expense, "Returned for Correction", "Resubmit"
        )

        if not resubmit:
            actions.append({
                "workflow": EXPENSE_WF,
                "change": "Add Returned for Correction to Pending resubmission",
            })
        elif len(resubmit) != 1:
            blockers.append("Unexpected Expense resubmission transitions")

        states = {s.state: cint(s.doc_status) for s in expense.states}

        if states.get("Rejected") != 1:
            blockers.append(
                "Historical Rejected state differs from expected baseline"
            )

        if states.get("Returned for Correction") != 0:
            blockers.append(
                "Returned for Correction must remain unsubmitted"
            )

        field = frappe.get_meta("Expense Entry").get_field("status")
        options = (field.options or "").splitlines() if field else []

        if not all(
            state in options
            for state in (
                "Pending", "Approved", "Rejected",
                "Returned for Correction"
            )
        ):
            blockers.append(
                "Expense Entry status options need review"
            )

        expense_meta = frappe.get_meta("Expense Entry")

        audit_requirements = (
            ("custom_gl_approved_by", "Link", "User"),
            ("custom_gl_approved_at", "Datetime", None),
        )

        for fieldname, fieldtype, options in audit_requirements:
            field = expense_meta.get_field(fieldname)

            if not field:
                actions.append({
                    "component": "Custom Field",
                    "doctype": "Expense Entry",
                    "change": "Create missing executive audit field",
                    "fieldname": fieldname,
                    "fieldtype": fieldtype,
                    "options": options,
                    "read_only": True,
                    "no_copy": True,
                    "requires_authorized_migration": True,
                })
                continue

            if field.fieldtype != fieldtype:
                blockers.append(
                    "Incorrect audit field type: " + fieldname
                )

            if options and field.options != options:
                blockers.append(
                    "Incorrect audit field link target: " + fieldname
                )

            if not cint(field.read_only):
                blockers.append(
                    "Executive audit field is not read-only: "
                    + fieldname
                )

            if not cint(field.no_copy):
                blockers.append(
                    "Executive audit field permits copying: "
                    + fieldname
                )

        reason = expense_meta.get_field(
            "custom_gl_expense_return_reason"
        )

        if not reason:
            blockers.append(
                "Expense return reason field missing"
            )
        elif reason.fieldtype != "Small Text":
            blockers.append(
                "Expense return reason field has incorrect type"
            )

    blockers.extend([
        "Live deployed Git revisions not independently verified",
        "Live server-side approval hooks and feature flag need verification",
        "Receipt-poster user mapping and DocPerm need approval",
        "Finance preparer elevated permissions need review",
        "Production migration and rollback not yet authorised",
    ])

    return report
