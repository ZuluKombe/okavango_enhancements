"""Targeted installation of Okavango Item Replacement."""

from pathlib import Path

import frappe
from frappe.utils import cint


SETTINGS = "Okavango Item Replacement Settings"
REQUEST = "Okavango Item Replacement"
COMPANY = "Okavango Foods Limited"

EXPENSE = "5152 - Stock Adjustment - OFL"
COST_CENTER = "Stores Department - OFL"

ROLES = (
    "Okavango Replacement Customer Care",
    "Okavango Replacement Stores",
    "Okavango Replacement Dispatch",
)

SCRIPTS = (
    (
        "Okavango - Invoice Item Replacement",
        "Sales Invoice",
        "sales_invoice.js",
    ),
    (
        "Okavango - Stores Stock Replacement Completion",
        REQUEST,
        "stores_action.js",
    ),
    (
        "Okavango - Replacement Release for Dispatch",
        REQUEST,
        "release_action.js",
    ),
    (
        "Okavango - Withdraw Item Replacement",
        REQUEST,
        "withdrawal_action.js",
    ),
    (
        "Okavango - Retired Replacement Stock Entry",
        "Stock Entry",
        "retired_stock_entry.js",
    ),
)

FIELDS = (
    {
        "fieldname": "custom_okavango_replacement_request",
        "label": "Item Replacement Request",
        "fieldtype": "Link",
        "options": REQUEST,
        "insert_after": "sales_invoice_no",
        "read_only": 1,
        "no_copy": 1,
    },
    {
        "fieldname": "custom_okavango_restoration_request",
        "label": "Item Replacement Restoration Request",
        "fieldtype": "Link",
        "options": REQUEST,
        "insert_after": "custom_okavango_replacement_request",
        "read_only": 1,
        "no_copy": 1,
    },
)


def require(condition, message):

    if not condition:
        frappe.throw(message)


def require_administrator():

    require(
        frappe.session.user == "Administrator",
        "Installation requires Administrator authority.",
    )


def require_master_off():

    if frappe.db.exists("DocType", SETTINGS):

        require(
            not cint(frappe.db.get_single_value(
                SETTINGS, "enable_item_replacement"
            )),
            "Disable Item Replacement before installation.",
        )


def validate_roles():

    missing = []

    for role in ROLES:

        if not frappe.db.exists("Role", role):

            missing.append(role)
            continue

        doc = frappe.get_doc("Role", role)

        require(
            not cint(doc.disabled)
            and cint(doc.desk_access),
            f"Existing role requires review: {role}",
        )

    retired = "Okavango Replacement Finance"

    if frappe.db.exists("Role", retired):

        require(
            cint(frappe.db.get_value(
                "Role", retired, "disabled"
            )),
            "Retired Replacement Finance role is enabled.",
        )

    return missing


def prepare_roles():
    """Create only the dedicated replacement roles."""

    require_administrator()
    require_master_off()

    created = []

    for role in validate_roles():

        frappe.get_doc({
            "doctype": "Role",
            "role_name": role,
            "desk_access": 1,
            "disabled": 0,
        }).insert(ignore_permissions=True)

        created.append(role)

    return {"created_roles": created}


def validate_invoice_dependencies():

    invoice_meta = frappe.get_meta("Sales Invoice")

    expected = {
        "custom_order_status": "Select",
        "custom_actual_delivery_time": "Datetime",
        "custom_smart_invoice_no": "Data",
    }

    for fieldname, fieldtype in expected.items():

        field = invoice_meta.get_field(fieldname)

        require(
            field and field.fieldtype == fieldtype,
            f"Missing or incompatible Sales Invoice field: "
            f"{fieldname}",
        )

        require(
            frappe.db.has_column(
                "Sales Invoice", fieldname
            ),
            f"Missing database column: {fieldname}",
        )

    statuses = set(
        invoice_meta.get_field(
            "custom_order_status"
        ).options.splitlines()
    )

    require(
        {
            "Ordered",
            "Delayed",
            "Ready",
            "Picked Up",
            "Dispatched",
        }.issubset(statuses),
        "Existing Sales Invoice order statuses are incompatible.",
    )

    require(
        frappe.get_meta("Stock Entry").get_field(
            "sales_invoice_no"
        )
        and frappe.db.has_column(
            "Stock Entry", "sales_invoice_no"
        ),
        "Existing Stock Entry invoice link is missing.",
    )


def validate_accounts():

    require(
        frappe.db.exists("Company", COMPANY),
        "Okavango Foods Limited is missing.",
    )

    account = frappe.get_doc("Account", EXPENSE)
    center = frappe.get_doc("Cost Center", COST_CENTER)

    require(
        account.company == COMPANY
        and not cint(account.is_group)
        and account.root_type == "Expense"
        and not cint(account.get("disabled")),
        "OFL replacement expense account is incompatible.",
    )

    require(
        center.company == COMPANY
        and not cint(center.is_group)
        and not cint(center.get("disabled")),
        "OFL replacement cost centre is incompatible.",
    )


def validate_fields():

    missing = []

    for expected in FIELDS:

        name = frappe.db.get_value(
            "Custom Field",
            {
                "dt": "Stock Entry",
                "fieldname": expected["fieldname"],
            },
            "name",
        )

        if not name:

            require(
                not frappe.get_meta(
                    "Stock Entry"
                ).get_field(expected["fieldname"]),
                "Conflicting Stock Entry field exists.",
            )

            require(
                not frappe.db.has_column(
                    "Stock Entry",
                    expected["fieldname"],
                ),
                "Orphaned Stock Entry column requires review.",
            )

            missing.append(expected["fieldname"])
            continue

        field = frappe.get_doc("Custom Field", name)

        for key in (
            "fieldtype",
            "options",
            "insert_after",
        ):

            require(
                field.get(key) == expected[key],
                f"Incompatible field: {name} / {key}",
            )

        require(
            cint(field.read_only)
            and cint(field.no_copy),
            f"Field protection is missing: {name}",
        )

        require(
            frappe.db.has_column(
                "Stock Entry", expected["fieldname"]
            ),
            f"Database column missing: {name}",
        )

    return missing


def validate_scripts():

    directory = Path(__file__).parent
    plan = []

    for name, doctype, filename in SCRIPTS:

        source = (directory / filename).read_text(
            encoding="utf-8"
        )

        require(
            bool(source.strip()),
            f"Empty Client Script source: {filename}",
        )

        if frappe.db.exists("Client Script", name):

            doc = frappe.get_doc("Client Script", name)

            require(
                doc.dt == doctype
                and doc.view == "Form"
                and (doc.script or "").strip()
                == source.strip(),
                f"Conflicting existing Client Script: {name}",
            )

            action = (
                "unchanged"
                if cint(doc.enabled)
                else "enable"
            )

        else:

            action = "create_and_enable"

        plan.append({
            "name": name,
            "action": action,
        })

    return plan


def preflight():
    """Read-only deployment compatibility assessment."""

    require_administrator()
    require_master_off()

    for doctype in (
        SETTINGS,
        REQUEST,
        "Okavango Item Replacement Detail",
    ):

        require(
            frappe.db.exists("DocType", doctype),
            f"Run model migration first: {doctype}",
        )

    require(
        frappe.db.table_exists(REQUEST),
        "Replacement database table is missing.",
    )

    require(
        frappe.db.table_exists(
            "Okavango Item Replacement Detail"
        ),
        "Replacement detail database table is missing.",
    )

    validate_invoice_dependencies()
    validate_accounts()

    settings = frappe.get_doc(SETTINGS)

    require(
        not cint(settings.enable_for_ocl),
        "OCL replacement processing must remain disabled.",
    )

    require(
        not settings.ofl_expense_account
        or settings.ofl_expense_account == EXPENSE,
        "Existing OFL expense mapping differs.",
    )

    require(
        not settings.ofl_cost_center
        or settings.ofl_cost_center == COST_CENTER,
        "Existing OFL cost centre mapping differs.",
    )

    page = frappe.get_doc(
        "Page", "okavango-replacement-dispatch"
    )

    report = frappe.get_doc(
        "Report",
        "Okavango Stock Replacement Accountability",
    )

    require(
        {row.role for row in page.roles} == {
            "Okavango Replacement Dispatch",
            "Customer Care Agent",
            "Customer Care Shift Supervisor",
        },
        "Dispatch page role configuration differs.",
    )

    require(
        {row.role for row in report.roles} == {
            "Stores Inspector",
            "Stores Officer",
            "System Manager",
        },
        "Accountability report role configuration differs.",
    )

    return {
        "site": frappe.local.site,
        "master_switch": 0,
        "company": COMPANY,
        "roles_to_create": validate_roles(),
        "fields_to_create": validate_fields(),
        "client_scripts": validate_scripts(),
        "expense_account": EXPENSE,
        "cost_center": COST_CENTER,
        "enable_for_ofl": 1,
        "enable_for_ocl": 0,
        "user_roles_automatically_assigned": False,
    }


def install():
    """Explicit, repeatable replacement-only installation."""

    plan = preflight()

    prepare_roles()

    from frappe.custom.doctype.custom_field.custom_field \
        import create_custom_fields

    missing = set(plan["fields_to_create"])

    fields = [
        dict(field)
        for field in FIELDS
        if field["fieldname"] in missing
    ]

    if fields:

        create_custom_fields(
            {"Stock Entry": fields},
            update=False,
        )

        frappe.clear_cache(
            doctype="Stock Entry"
        )

    directory = Path(__file__).parent

    for name, doctype, filename in SCRIPTS:

        if frappe.db.exists("Client Script", name):

            doc = frappe.get_doc("Client Script", name)

            if not cint(doc.enabled):

                doc.enabled = 1
                doc.save(ignore_permissions=True)

        else:

            frappe.get_doc({
                "doctype": "Client Script",
                "name": name,
                "dt": doctype,
                "view": "Form",
                "enabled": 1,
                "script": (
                    directory / filename
                ).read_text(encoding="utf-8"),
            }).insert(ignore_permissions=True)

    settings = frappe.get_doc(SETTINGS)

    desired = {
        "enable_item_replacement": 0,
        "enable_for_ofl": 1,
        "enable_for_ocl": 0,
        "ofl_expense_account": EXPENSE,
        "ofl_cost_center": COST_CENTER,
    }

    changed = False

    for fieldname, value in desired.items():

        if settings.get(fieldname) != value:

            settings.set(fieldname, value)
            changed = True

    if changed:

        settings.save(ignore_permissions=True)

    frappe.clear_document_cache(
        SETTINGS, SETTINGS
    )

    result = preflight()

    require(
        not result["roles_to_create"],
        "Required replacement roles are missing.",
    )

    require(
        not result["fields_to_create"],
        "Required replacement fields are missing.",
    )

    require(
        all(
            row["action"] == "unchanged"
            for row in result["client_scripts"]
        ),
        "Client Script installation incomplete.",
    )

    require_master_off()

    return result


def upgrade_invoice_picker():
    """Upgrade only the known previous script, preserving local customisations."""
    import hashlib
    require_administrator()
    require_master_off()
    name = "Okavango - Invoice Item Replacement"
    doc = frappe.get_doc("Client Script", name, for_update=True)
    require(doc.dt == "Sales Invoice" and doc.view == "Form" and cint(doc.enabled),
            "Expected an enabled Sales Invoice form script.")
    source = Path(__file__).with_name("sales_invoice.js").read_text(encoding="utf-8")
    if (doc.script or "").strip() == source.strip():
        return "unchanged"
    old = (doc.script or "").replace("\r\n", "\n").strip()
    require(hashlib.sha256(old.encode()).hexdigest() ==
            "121753d65ad61eaa319f0f30c2813cddf27acdedd9df243e191272369ac4d25c",
            "Custom script differs. Review before upgrading.")
    doc.script = source
    doc.save()
    return "updated"


def upgrade_order_delivery():
    """Refresh both known V1 scripts together. Stop on local customisations."""
    import hashlib
    require_administrator()
    require_master_off()
    hashes = ['c47bee0f39f6c1c7e22d97a3dec028de956fb4d442cfe707037b93dc2c6cbad6', 'ae0fb6b9a5f607681ae34cda8b70496948ac4e9d7954cd803ecdb1eaf7473f13']
    updates = []
    for (name, dt, filename), digest in zip(SCRIPTS[:2], hashes):
        doc = frappe.get_doc("Client Script", name, for_update=True)
        require(doc.dt == dt and doc.view == "Form" and cint(doc.enabled),
                f"Expected an enabled form script: {name}")
        current = (doc.script or "").replace("\r\n", "\n").strip()
        source = Path(__file__).with_name(filename).read_text(encoding="utf-8")
        if current == source.strip():
            continue
        require(hashlib.sha256(current.encode()).hexdigest() == digest,
                f"Unexpected local changes to {name}. Review before upgrading.")
        updates.append((doc, source))
    for doc, source in updates:
        doc.script = source
        doc.save()
    return {"updated": [d.name for d, _ in updates], "check": preflight()}


def upgrade_flexible():
    """Only replace known V3 form scripts, with the master switch off."""
    import hashlib
    require_administrator()
    require_master_off()
    previous = {'sales_invoice.js': 'd150ab2cbf987fc910e13d4e4303a421daccf0aca72a17d60e1cf569b93e0435', 'stores_action.js': '7e131ef30e3fe965b9cb51d6f65765fec146dcff450f5dee570971fe8b550b3c'}
    changes = []
    for name, dt, filename in SCRIPTS[:2]:
        doc = frappe.get_doc("Client Script", name, for_update=True)
        require(doc.dt == dt and doc.view == "Form" and cint(doc.enabled), name)
        current = (doc.script or "").replace("\r\n", "\n").strip()
        target = Path(__file__).with_name(filename).read_text(encoding="utf-8")
        if current == target.strip():
            continue
        require(hashlib.sha256(current.encode()).hexdigest() == previous[filename],
                f"Local customisation or unexpected previous version of {name}.")
        changes.append((doc, target))
    for doc, target in changes:
        doc.script = target
        doc.save()
    return {"updated": [doc.name for doc, _ in changes], "check": preflight()}
