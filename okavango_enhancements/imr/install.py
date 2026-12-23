"""Non-destructive, idempotent installation.
No user assignments or stock posting.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from . import service as s

WORKFLOW = "Okavango Internal Material Request Workflow"
MODULE = "Okavango Enhancements"


def seed_roles():
    for role in s.ROLES:
        if not frappe.db.exists("Role", role):
            frappe.get_doc({
                "doctype": "Role",
                "role_name": role,
                "desk_access": 1
            }).insert(ignore_permissions=True)


def seed_stock_fields():
    fields = [
        dict(
            fieldname=s.REFERENCE,
            label="Internal Material Request",
            fieldtype="Data",
            insert_after="stock_entry_type",
            read_only=1,
            no_copy=1,
            unique=1
        ),
        dict(
            fieldname=s.PURPOSE_FIELD,
            label="Internal Request Purpose",
            fieldtype="Data",
            insert_after=s.REFERENCE,
            read_only=1,
            no_copy=1
        )
    ]

    missing = []

    for field in fields:
        current = frappe.db.get_value(
            "Custom Field",
            {
                "dt": "Stock Entry",
                "fieldname": field["fieldname"]
            },
            ["fieldtype", "read_only", "no_copy", "unique"],
            as_dict=True
        )

        if current:
            if any(
                str(current.get(k) or 0) != str(field[k])
                for k in (
                    "fieldtype",
                    "read_only",
                    "no_copy",
                    "unique"
                )
                if k in field
            ):
                frappe.throw(
                    f"Existing Stock Entry field "
                    f"{field['fieldname']} conflicts with IMR design."
                )
        else:
            missing.append(field)

    if missing:
        create_custom_fields(
            {"Stock Entry": missing},
            update=False
        )


def seed_workflow():
    for state in (
        s.DRAFT,
        s.PENDING,
        s.APPROVED,
        s.REJECTED,
        s.CANCELLED
    ):
        if not frappe.db.exists("Workflow State", state):
            frappe.get_doc(dict(
                doctype="Workflow State",
                workflow_state_name=state,
                style={
                    s.DRAFT: "Primary",
                    s.PENDING: "Warning",
                    s.APPROVED: "Success",
                    s.REJECTED: "Danger",
                    s.CANCELLED: "Inverse"
                }.get(state)
            )).insert(ignore_permissions=True)

    for action in (
        "Request Approval",
        "Approve",
        "Reject",
        "Cancel"
    ):
        if not frappe.db.exists(
            "Workflow Action Master", action
        ):
            frappe.get_doc(dict(
                doctype="Workflow Action Master",
                workflow_action_name=action
            )).insert(ignore_permissions=True)

    if frappe.db.exists("Workflow", WORKFLOW):
        return

    if frappe.db.exists(
        "Workflow",
        {
            "document_type": s.IMR,
            "is_active": 1
        }
    ):
        frappe.throw(
            "A different active Internal Material Request "
            "Workflow already exists."
        )

    states = [
        (s.DRAFT, 0, s.REQUESTER),
        (s.PENDING, 0, s.APPROVER),
        (s.REJECTED, 0, s.APPROVER),
        (s.APPROVED, 1, s.CANCELLER),
        (s.CANCELLED, 2, s.CANCELLER)
    ]

    transitions = [
        (
            s.DRAFT,
            "Request Approval",
            s.PENDING,
            s.REQUESTER,
            1,
            ""
        ),
        (
            s.PENDING,
            "Approve",
            s.APPROVED,
            s.APPROVER,
            0,
            ""
        ),
        (
            s.PENDING,
            "Reject",
            s.REJECTED,
            s.APPROVER,
            0,
            "doc.rejection_reason"
        ),
        (
            s.APPROVED,
            "Cancel",
            s.CANCELLED,
            s.CANCELLER,
            1,
            "doc.fulfilment_status == "
            "'Awaiting Physical Issue' and doc.cancellation_reason"
        )
    ]

    frappe.get_doc(dict(
        doctype="Workflow",
        workflow_name=WORKFLOW,
        document_type=s.IMR,
        workflow_state_field="workflow_state",
        is_active=1,
        override_status=0,
        send_email_alert=0,
        states=[
            dict(
                state=state,
                doc_status=str(status),
                allow_edit=role
            )
            for state, status, role in states
        ],
        transitions=[
            dict(
                state=state,
                action=action,
                next_state=next_state,
                allowed=role,
                allow_self_approval=allow,
                condition=condition
            )
            for state, action, next_state, role, allow, condition
            in transitions
        ]
    )).insert(ignore_permissions=True)


def seed_select_permissions():
    # Preserve existing Custom DocPerm rows.
    # Grant link selection only, not broad read/write.
    from frappe.permissions import add_permission

    for doctype in ("Item", "UOM"):
        if not frappe.db.exists(
            "Custom DocPerm",
            {
                "parent": doctype,
                "role": s.REQUESTER,
                "permlevel": 0
            }
        ):
            add_permission(
                doctype,
                s.REQUESTER,
                ptype="select"
            )

            frappe.clear_cache(doctype=doctype)


def seed_request_purposes():
    """Seed original purposes without overwriting configuration."""

    for purpose in s.PURPOSES:
        if not frappe.db.exists(s.PURPOSE_MASTER, purpose):
            frappe.get_doc({
                "doctype": s.PURPOSE_MASTER,
                "purpose_name": purpose,
                "enabled": 1
            }).insert(ignore_permissions=True)

    frappe.clear_cache(doctype=s.PURPOSE_MASTER)


def verify_historical_request_purposes():
    """Check existing references without modifying historical records."""

    missing = []

    for doctype in (s.IMR, s.MAPPING):
        records = frappe.get_all(
            doctype,
            fields=["name", "request_purpose"],
            limit_page_length=0
        )

        for record in records:
            purpose = record.request_purpose

            if not purpose or not frappe.db.exists(
                s.PURPOSE_MASTER,
                purpose
            ):
                missing.append(
                    f"{doctype}: {record.name} "
                    f"({purpose or 'Empty Purpose'})"
                )

    if missing:
        details = "; ".join(missing[:20])

        frappe.throw(
            "IMR migration found historical records with "
            "missing Request Purpose references. "
            f"Total affected: {len(missing)}. "
            f"Records: {details}. "
            "Review the records before continuing migration."
        )


def seed_imr():
    seed_roles()
    seed_request_purposes()
    verify_historical_request_purposes()
    seed_stock_fields()
    seed_workflow()
    seed_select_permissions()

    # Preserve existing settings, role assignments,
    # account mappings, prohibited accounts,
    # warehouses and Stock Settings.

    frappe.clear_cache(doctype=s.IMR)
    frappe.clear_cache(doctype=s.MAPPING)
    frappe.clear_cache(doctype=s.PURPOSE_MASTER)
