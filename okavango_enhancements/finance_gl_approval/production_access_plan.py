"""Finance GL production access planning.

Reads roles and effective DocType permission rows.
Never creates roles, assigns users, changes permissions,
or enables workflows.
"""

import frappe

ROLES = (
    "Okavango GL Final Approver",
    "Okavango GL Preparer",
    "Okavango Payment Entry Operator",
    "Okavango Customer Receipt Poster",
    "Sales User",
    "Accounts User",
    "Accounts Manager",
    "System Manager",
    "Expense Approver",
)

DOCTYPES = (
    "Payment Entry",
    "Journal Entry",
    "Expense Entry",
)

PERMISSIONS = (
    "read", "create", "write", "submit", "cancel"
)


def _rows(doctype):
    rows = []

    for perm in frappe.get_meta(doctype).permissions:
        role = perm.get("role")

        if role not in ROLES:
            continue

        if int(perm.get("permlevel") or 0) != 0:
            continue

        row = {"role": role}

        for permission in PERMISSIONS:
            row[permission] = bool(
                int(perm.get(permission) or 0)
            )

        rows.append(row)

    return sorted(rows, key=lambda x: x["role"])


def _has_submit(rows, role):
    return any(
        row["role"] == role and row["submit"]
        for row in rows
    )


def inspect():
    role_exists = {
        role: bool(frappe.db.exists("Role", role))
        for role in ROLES
    }

    permission_rows = {
        doctype: _rows(doctype)
        for doctype in DOCTYPES
    }

    actions = []
    warnings = []

    if not role_exists[
        "Okavango Customer Receipt Poster"
    ]:
        actions.append(
            "Create dedicated customer receipt poster role"
        )

    if not role_exists["Okavango GL Final Approver"]:
        warnings.append(
            "Executive GL approver role is missing"
        )

    if not _has_submit(
        permission_rows["Payment Entry"],
        "Sales User",
    ):
        warnings.append(
            "Sales User has no level-zero Payment Entry "
            "Submit permission in inspected metadata"
        )

    if _has_submit(
        permission_rows["Payment Entry"],
        "Sales User",
    ):
        warnings.append(
            "Sales User has Payment Entry Submit permission; "
            "server controls must distinguish customer receipts "
            "from outgoing payments"
        )

    for doctype in DOCTYPES:
        if _has_submit(
            permission_rows[doctype], "Accounts Manager"
        ):
            warnings.append(
                "Accounts Manager has Submit permission: "
                + doctype
            )

        if _has_submit(
            permission_rows[doctype], "System Manager"
        ):
            warnings.append(
                "System Manager has Submit permission: "
                + doctype
            )

    if _has_submit(
        permission_rows["Expense Entry"], "Accounts User"
    ):
        warnings.append(
            "Accounts User has Expense Entry Submit permission; "
            "independent approval must be enforced server-side"
        )

    actions.extend([
        "Approve an explicit receipt-poster user mapping",
        "Verify CEO/COO named-user allowlist and approval role",
        "Review Finance preparer elevated roles",
        "Verify server-side prevention of self-approval",
        "Verify required Submit permissions for lawful posting",
        "Test outgoing payment, transfer, receipt and expense paths",
    ])

    return {
        "site": frappe.local.site,
        "mode": "READ_ONLY",
        "database_written": False,
        "roles": role_exists,
        "permissions": permission_rows,
        "proposed_actions": actions,
        "warnings": warnings,
        "automatic_role_changes": False,
        "automatic_permission_changes": False,
        "ready_for_live_activation": False,
    }
