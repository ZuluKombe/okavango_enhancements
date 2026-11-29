"""Finance GL integrated staging preflight.

READ ONLY. Does not apply migrations or activate workflows.
The existing clone is never a writable deployment target.
"""

import runpy
from pathlib import Path

import frappe


class PreflightBlocked(RuntimeError):
    pass


ALLOWED_INSPECTION_SITES = (
    "okavango-clone.localhost",
    "okavango-finance-gl-staging.localhost",
)

EXPECTED_STATES = {
    "Pending": 0,
    "Approved": 1,
    "Rejected": 1,
    "Returned for Correction": 0,
}

LIVE_TRANSITIONS = {
    ("Pending", "Approve"),
    ("Pending", "Reject"),
}

STAGING_TRANSITIONS = {
    ("Pending", "Approve"),
    ("Pending", "Return for Correction"),
    ("Returned for Correction", "Resubmit"),
}


def _load(filename):
    path = Path(__file__).parent / filename
    if not path.is_file():
        raise PreflightBlocked(
            "Missing release component: " + filename
        )
    return runpy.run_path(str(path))


def _validate_workflow(source):
    if source.get("name") != "Expense Approval":
        raise PreflightBlocked("Unexpected workflow")

    if source.get("document_type") != "Expense Entry":
        raise PreflightBlocked("Unexpected workflow DocType")

    if source.get("workflow_state_field") != "status":
        raise PreflightBlocked(
            "Expense Entry workflow must use status field"
        )

    if int(source.get("is_active") or 0) != 1:
        raise PreflightBlocked(
            "Expense Approval must already be active"
        )

    states = source.get("states") or []

    if len(states) != len(EXPECTED_STATES):
        raise PreflightBlocked(
            "Unexpected number of workflow states"
        )

    state_names = [row.get("state") for row in states]

    if len(state_names) != len(set(state_names)):
        raise PreflightBlocked("Duplicate workflow state")

    actual_states = {
        row.get("state"): int(row.get("doc_status") or 0)
        for row in states
    }

    if actual_states != EXPECTED_STATES:
        raise PreflightBlocked(
            "Workflow state or DocStatus mismatch"
        )

    transitions = source.get("transitions") or []
    pairs = [
        (row.get("state"), row.get("action"))
        for row in transitions
    ]

    if len(pairs) != len(set(pairs)):
        raise PreflightBlocked("Duplicate workflow transition")

    if set(pairs) not in (
        LIVE_TRANSITIONS,
        STAGING_TRANSITIONS,
    ):
        raise PreflightBlocked(
            "Unexpected workflow transition inventory"
        )

    for row in transitions:
        if row.get("condition"):
            raise PreflightBlocked(
                "Unexpected conditional Expense transition"
            )

    return (
        "DOCUMENTED_LIVE"
        if set(pairs) == LIVE_TRANSITIONS
        else "EXECUTIVE_CLONE"
    )


def inspect(expected_site):
    actual_site = frappe.local.site

    if expected_site not in ALLOWED_INSPECTION_SITES:
        raise PreflightBlocked(
            "Site is not in the inspection allowlist"
        )

    if actual_site != expected_site:
        raise PreflightBlocked(
            "Site identity mismatch"
        )

    planner = _load("production_migration_plan.py")
    migration = _load("production_migration_changes.py")
    field_module = _load("production_field_migration.py")
    role_module = _load("production_role_migration.py")
    access_module = _load("production_access_plan.py")

    workflow = frappe.get_doc(
        "Workflow", "Expense Approval"
    ).as_dict()

    baseline_type = _validate_workflow(workflow)

    transformed = migration["stage_expense_workflow"](
        workflow
    )

    proposed = transformed["updated"]

    _validate_workflow(proposed)

    approve = [
        row for row in proposed["transitions"]
        if row.get("state") == "Pending"
        and row.get("action") == "Approve"
    ]

    if (
        len(approve) != 1
        or approve[0].get("allowed")
        != "Okavango GL Final Approver"
        or int(
            approve[0].get("allow_self_approval") or 0
        ) != 0
    ):
        raise PreflightBlocked(
            "Proposed executive approval is unsafe"
        )

    expense_meta = frappe.get_meta("Expense Entry")
    existing_fields = {}

    for definition in field_module["FIELD_DEFINITIONS"]:
        name = definition["fieldname"]
        field = expense_meta.get_field(name)

        if field:
            existing_fields[name] = {
                "fieldtype": field.fieldtype,
                "options": field.options,
                "read_only": field.read_only,
                "no_copy": field.no_copy,
            }

    field_plan = field_module[
        "stage_expense_audit_fields"
    ](existing_fields)

    blockers = []

    if field_plan["actions"]:
        first_definition = field_module[
            "FIELD_DEFINITIONS"
        ][0]

        anchor = first_definition["insert_after"]

        if not expense_meta.has_field(anchor):
            blockers.append(
                "Missing Custom Field insert_after anchor: "
                + anchor
            )

    access = access_module["inspect"]()

    role_plan = role_module["stage_receipt_role"](
        access["roles"]
    )

    general_plan = planner["inspect"]()

    if general_plan.get("mode") != "READ_ONLY":
        raise PreflightBlocked(
            "General migration planner is not read-only"
        )

    if general_plan.get("release_authorized") is not False:
        raise PreflightBlocked(
            "Unexpected production authorisation"
        )

    blockers.extend(general_plan["release_blockers"])
    blockers.extend(role_plan["blockers"])

    blockers.append(
        "Dedicated writable staging verification pending"
    )

    blockers.append(
        "Verified live application revisions pending"
    )

    blockers.append(
        "Production deployment not authorised"
    )

    return {
        "site": actual_site,
        "mode": "READ_ONLY",
        "can_apply": False,
        "database_written": False,
        "baseline_type": baseline_type,
        "expense_workflow_changes": transformed["changes"],
        "expense_audit_field_actions": [
            action["document"]["fieldname"]
            for action in field_plan["actions"]
        ],
        "receipt_role_actions": [
            action["action"]
            for action in role_plan["actions"]
        ],
        "receipt_assignments_automatic": False,
        "permissions_modified": False,
        "historical_submitted_rejected": frappe.db.count(
            "Expense Entry",
            {
                "status": "Rejected",
                "docstatus": 1,
            },
        ),
        "blockers": list(dict.fromkeys(blockers)),
    }
