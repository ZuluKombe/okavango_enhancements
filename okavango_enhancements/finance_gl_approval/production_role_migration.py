"""Production receipt-role planning only.

Does not create roles, assign users or alter permissions.
"""

from copy import deepcopy

RECEIPT_ROLE = "Okavango Customer Receipt Poster"


class RoleMigrationMismatch(ValueError):
    pass


def stage_receipt_role(existing_roles, approved_users=None):
    """Propose minimal receipt-role setup without modifying ERPNext.

    approved_users is a list of explicitly approved user records.
    Every record must confirm Sales User membership and Payment
    Entry Submit permission from an independent access review.
    """

    if not isinstance(existing_roles, dict):
        raise RoleMigrationMismatch("Invalid role inventory")

    if approved_users is None:
        approved_users = []

    if not isinstance(approved_users, list):
        raise RoleMigrationMismatch("Invalid user mapping")

    actions = []
    blockers = []
    seen = set()

    if not existing_roles.get(RECEIPT_ROLE, False):
        actions.append({
            "action": "PROPOSE_CREATE_ROLE",
            "role": RECEIPT_ROLE,
            "desk_access": False,
            "automatic": False,
        })

    for entry in approved_users:
        if not isinstance(entry, dict):
            raise RoleMigrationMismatch("Invalid user record")

        user = entry.get("user")

        if not isinstance(user, str) or not user.strip():
            raise RoleMigrationMismatch("Missing user identity")

        if user in ("Administrator", "Guest"):
            raise RoleMigrationMismatch(
                "System account cannot be a receipt poster"
            )

        if user in seen:
            raise RoleMigrationMismatch(
                "Duplicate receipt user: " + user
            )

        seen.add(user)

        if entry.get("explicitly_approved") is not True:
            raise RoleMigrationMismatch(
                "Receipt-poster assignment lacks approval"
            )

        if entry.get("has_sales_user") is not True:
            raise RoleMigrationMismatch(
                "Receipt user must have Sales User role"
            )

        if entry.get("payment_entry_submit_verified") is not True:
            raise RoleMigrationMismatch(
                "Payment Entry Submit permission not verified"
            )

        if entry.get("already_has_receipt_role") is not True:
            actions.append({
                "action": "PROPOSE_USER_ROLE_ASSIGNMENT",
                "user": user,
                "role": RECEIPT_ROLE,
                "automatic": False,
            })

    if not approved_users:
        blockers.append(
            "Approved receipt-poster user list not supplied"
        )

    return {
        "mode": "PREVIEW_ONLY",
        "database_written": False,
        "automatic_role_assignment": False,
        "actions": deepcopy(actions),
        "blockers": blockers,
    }
