"""Read-only Finance GL release preview.

No ERPNext data modifications, user-role assignments,
workflow activation, or migration execution.
"""

import hashlib
import importlib.util
import json
from pathlib import Path

import frappe


def _load_module(name, filename):
    path = Path(__file__).parent / filename
    spec = importlib.util.spec_from_file_location(name, str(path))
    if spec is None or spec.loader is None:
        raise RuntimeError("Cannot load " + filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _workflow_snapshot(doc):
    """Canonical configuration subset for change detection."""
    return {
        "name": doc.get("name"),
        "document_type": doc.get("document_type"),
        "is_active": int(doc.get("is_active") or 0),
        "states": [
            {
                "state": s.get("state"),
                "doc_status": int(s.get("doc_status") or 0),
                "allow_edit": s.get("allow_edit"),
            }
            for s in doc.get("states", [])
        ],
        "transitions": [
            {
                "state": t.get("state"),
                "action": t.get("action"),
                "next_state": t.get("next_state"),
                "allowed": t.get("allowed"),
                "allow_self_approval": int(
                    t.get("allow_self_approval") or 0
                ),
                "condition": t.get("condition") or "",
            }
            for t in doc.get("transitions", [])
        ],
    }


def _fingerprint(snapshot):
    payload = json.dumps(
        snapshot, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def inspect():
    planner = _load_module(
        "finance_gl_release_plan",
        "production_migration_plan.py",
    )
    migration = _load_module(
        "finance_gl_release_changes",
        "production_migration_changes.py",
    )

    plan = planner.inspect()

    if plan.get("mode") != "READ_ONLY":
        raise RuntimeError("Unexpected planner execution mode")

    if plan.get("release_authorized") is not False:
        raise RuntimeError("Unexpected release authorization")

    workflow = frappe.get_doc("Workflow", "Expense Approval")
    source = workflow.as_dict()
    original = _workflow_snapshot(source)

    transformation = migration.stage_expense_workflow(source)
    proposed = _workflow_snapshot(transformation["updated"])

    if original["states"] != proposed["states"]:
        old_rejected = next(
            s for s in original["states"]
            if s["state"] == "Rejected"
        )
        new_rejected = next(
            s for s in proposed["states"]
            if s["state"] == "Rejected"
        )
        if old_rejected != new_rejected:
            raise RuntimeError(
                "Historical Rejected state would change"
            )

    if not transformation["historical_rejected_preserved"]:
        raise RuntimeError(
            "Historical Rejected protection failed"
        )

    return {
        "site": frappe.local.site,
        "mode": "READ_ONLY",
        "can_execute": False,
        "database_written": False,
        "workflow_baseline_sha256": _fingerprint(original),
        "proposed_workflow_sha256": _fingerprint(proposed),
        "proposed_workflow_changes": transformation["changes"],
        "configuration_actions": plan["required_actions"],
        "release_blockers": plan["release_blockers"],
        "historical_submitted_rejected_count": frappe.db.count(
            "Expense Entry",
            {
                "status": "Rejected",
                "docstatus": 1,
            },
        ),
        "requires": [
            "Verified live app revisions and hooks",
            "Verified live baseline and full database backup",
            "Approved role/permission matrix",
            "Approved receipt-posting user assignments",
            "Writable staging migration and rollback tests",
            "Explicit production deployment authorization",
        ],
    }
