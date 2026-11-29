"""Finance GL production audit-field migration preparation.

Generates proposed Custom Field documents only.
No database writes, role changes, or workflow activation.
"""

from copy import deepcopy


class FieldMigrationMismatch(ValueError):
    pass


FIELD_DEFINITIONS = (
    {
        "doctype": "Custom Field",
        "dt": "Expense Entry",
        "fieldname": "custom_gl_approved_by",
        "label": "GL Approved By",
        "fieldtype": "Link",
        "options": "User",
        "insert_after": "approved_by",
        "read_only": 1,
        "no_copy": 1,
        "print_hide": 1,
        "allow_on_submit": 0,
    },
    {
        "doctype": "Custom Field",
        "dt": "Expense Entry",
        "fieldname": "custom_gl_approved_at",
        "label": "GL Approved At",
        "fieldtype": "Datetime",
        "options": "",
        "insert_after": "custom_gl_approved_by",
        "read_only": 1,
        "no_copy": 1,
        "print_hide": 1,
        "allow_on_submit": 0,
    },
)


def stage_expense_audit_fields(existing):
    """Return only missing field definitions; reject mismatches."""

    if not isinstance(existing, dict):
        raise FieldMigrationMismatch(
            "Existing field mapping must be a dictionary"
        )

    actions = []

    for definition in FIELD_DEFINITIONS:
        fieldname = definition["fieldname"]
        current = existing.get(fieldname)

        if current is None:
            actions.append({
                "action": "CREATE_MISSING_CUSTOM_FIELD",
                "document": deepcopy(definition),
            })
            continue

        if current.get("fieldtype") != definition["fieldtype"]:
            raise FieldMigrationMismatch(
                "Incorrect field type: " + fieldname
            )

        if (current.get("options") or "") != (
            definition.get("options") or ""
        ):
            raise FieldMigrationMismatch(
                "Incorrect link target: " + fieldname
            )

        if int(current.get("read_only") or 0) != 1:
            raise FieldMigrationMismatch(
                "Audit field not read-only: " + fieldname
            )

        if int(current.get("no_copy") or 0) != 1:
            raise FieldMigrationMismatch(
                "Audit field permits copying: " + fieldname
            )

    return {
        "mode": "PREVIEW_ONLY",
        "database_written": False,
        "actions": actions,
        "ready": len(actions) == 0,
    }
