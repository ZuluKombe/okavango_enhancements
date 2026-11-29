"""Finance GL Expense Approval migration transformations.

Pure in-memory operations only. This module does not write to
ERPNext, create roles, save workflows, or activate approvals.
"""

from copy import deepcopy


class MigrationMismatch(ValueError):
    """Unexpected workflow baseline; do not modify."""


def _single(transitions, state, action):
    matches = [
        row for row in transitions
        if row.get("state") == state
        and row.get("action") == action
    ]
    if len(matches) > 1:
        raise MigrationMismatch(
            "Duplicate transition: %s / %s" % (state, action)
        )
    return matches[0] if matches else None


def _self_approval(row):
    return int(row.get("allow_self_approval") or 0)


def stage_expense_workflow(source):
    """Return an updated copy and a change list.

    Accept only the documented live baseline or the desired
    final transition configuration.
    """

    original = deepcopy(source)
    updated = deepcopy(source)
    changes = []

    if updated.get("name") != "Expense Approval":
        raise MigrationMismatch("Wrong workflow document")

    if updated.get("document_type") != "Expense Entry":
        raise MigrationMismatch("Wrong workflow DocType")

    if int(updated.get("is_active") or 0) != 1:
        raise MigrationMismatch(
            "Expense Approval must already be active"
        )

    expected_states = {
        "Pending": 0,
        "Approved": 1,
        "Rejected": 1,
        "Returned for Correction": 0,
    }

    states = updated.get("states") or []
    state_map = {
        s.get("state"): int(s.get("doc_status") or 0)
        for s in states
    }

    for state, status in expected_states.items():
        if state_map.get(state) != status:
            raise MigrationMismatch(
                "Unexpected state/docstatus: " + state
            )

    transitions = updated.get("transitions")
    if not isinstance(transitions, list):
        raise MigrationMismatch("Workflow transitions missing")

    approve = _single(transitions, "Pending", "Approve")

    if approve is None:
        raise MigrationMismatch("Approve transition missing")

    if approve.get("next_state") != "Approved":
        raise MigrationMismatch("Unexpected Approve target")

    current_approval = (
        approve.get("allowed"),
        _self_approval(approve),
    )

    if current_approval == ("Accounts User", 1):
        approve["allowed"] = "Okavango GL Final Approver"
        approve["allow_self_approval"] = 0
        changes.append(
            "Require independent Expense Approver"
        )
    elif current_approval != ("Okavango GL Final Approver", 0):
        raise MigrationMismatch(
            "Unexpected existing Approve role or self-approval"
        )

    reject = _single(transitions, "Pending", "Reject")
    returned = _single(
        transitions, "Pending", "Return for Correction"
    )

    if reject and returned:
        raise MigrationMismatch(
            "Both Reject and Return transitions exist"
        )

    if reject:
        if (
            reject.get("next_state") != "Rejected"
            or reject.get("allowed") != "Expense Approver"
            or _self_approval(reject) != 1
        ):
            raise MigrationMismatch(
                "Unexpected existing Reject transition"
            )

        reject["action"] = "Return for Correction"
        reject["next_state"] = "Returned for Correction"
        reject["allowed"] = "Okavango GL Final Approver"
        reject["allow_self_approval"] = 0

        changes.append(
            "Replace future Reject action with Return for Correction"
        )

    elif returned:
        if (
            returned.get("next_state") != "Returned for Correction"
            or returned.get("allowed") != "Okavango GL Final Approver"
            or _self_approval(returned) != 0
        ):
            raise MigrationMismatch(
                "Unexpected Return for Correction transition"
            )

    else:
        raise MigrationMismatch(
            "Neither Reject nor Return transition exists"
        )

    resubmit = _single(
        transitions, "Returned for Correction", "Resubmit"
    )

    if resubmit:
        if (
            resubmit.get("next_state") != "Pending"
            or resubmit.get("allowed") != "Accounts User"
            or _self_approval(resubmit) != 1
        ):
            raise MigrationMismatch(
                "Unexpected Resubmit transition"
            )
    else:
        transitions.append({
            "state": "Returned for Correction",
            "action": "Resubmit",
            "next_state": "Pending",
            "allowed": "Accounts User",
            "allow_self_approval": 1,
        })
        changes.append(
            "Add Returned for Correction to Pending resubmission"
        )

    # Align the Approved state's editor with executive approval.
    approved_states = [
        s for s in updated["states"]
        if s.get("state") == "Approved"
    ]
    if len(approved_states) != 1:
        raise MigrationMismatch("Unexpected Approved state count")

    approved_state = approved_states[0]
    current_editor = approved_state.get("allow_edit")

    if current_editor == "Expense Approver":
        approved_state["allow_edit"] = "Okavango GL Final Approver"
        changes.append("Align Approved state editor")
    elif current_editor != "Okavango GL Final Approver":
        raise MigrationMismatch("Unexpected Approved state editor")

    # Historical Rejected must remain submitted.
    final_states = {
        s.get("state"): int(s.get("doc_status") or 0)
        for s in updated["states"]
    }

    if final_states.get("Rejected") != 1:
        raise MigrationMismatch(
            "Historical Rejected state was modified"
        )

    expected_states = deepcopy(original["states"])
    for state in expected_states:
        if state.get("state") == "Approved":
            state["allow_edit"] = "Okavango GL Final Approver"

    if expected_states != updated["states"]:
        raise MigrationMismatch(
            "Unexpected modification to workflow states"
        )

    return {
        "updated": updated,
        "changes": changes,
        "historical_rejected_preserved": True,
        "database_written": False,
    }
