import frappe

from frappe import _


DOCTYPE = "Okavango Item Replacement"

COMPANIES = {
    "Okavango Foods Limited",
    "Okavango Catering Limited"
}

CUSTOMER_CARE_ROLES = {
    "Customer Care Agent",
    "Customer Care Shift Supervisor"
}

STORES_ROLES = {
    "Stores Officer",
    "Stores Inspector"
}

OVERSIGHT_ROLES = {
    "System Manager"
}


# OKAVANGO_REPLACEMENT_SECURITY_V1
# OKAVANGO_ADMINISTRATOR_ACCESS_V1

REPLACEMENT_CUSTOMER_CARE_ROLE = (
    "Okavango Replacement Customer Care"
)

REPLACEMENT_STORES_ROLE = (
    "Okavango Replacement Stores"
)


def has_replacement_customer_care(user=None):

    user = user or frappe.session.user

    if user == "Administrator":
        return True

    if user in ("Guest", None):
        return False

    if not allowed_companies(user):
        return False

    roles = set(frappe.get_roles(user))

    return bool(
        roles.intersection(CUSTOMER_CARE_ROLES)
        and REPLACEMENT_CUSTOMER_CARE_ROLE in roles
    )


def has_replacement_stores(user=None):

    user = user or frappe.session.user

    if user == "Administrator":
        return True

    if user in ("Guest", None):
        return False

    if not allowed_companies(user):
        return False

    roles = set(frappe.get_roles(user))

    return bool(
        roles.intersection(STORES_ROLES)
        and REPLACEMENT_STORES_ROLE in roles
    )


def allowed_companies(user=None):

    user = user or frappe.session.user

    if user == "Administrator":
        return set(COMPANIES)

    if not user or user == "Guest":
        return set()

    if not frappe.db.get_value("User", user, "enabled"):
        return set()

    companies = frappe.get_all(
        "Employee",
        filters={
            "user_id": user,
            "status": "Active"
        },
        pluck="company",
        limit_page_length=0
    )

    return set(companies).intersection(COMPANIES)


def access_scope(user=None):

    user = user or frappe.session.user

    if user == "Administrator":
        return "all"

    if not allowed_companies(user):
        return "none"

    roles = set(frappe.get_roles(user))

    if (
        has_replacement_stores(user)
        or roles.intersection(OVERSIGHT_ROLES)
    ):
        return "company"

    if has_replacement_customer_care(user):
        return "own"

    return "none"


def require_customer_care_company(company):

    user = frappe.session.user

    if (
        user in ("Guest", None)
        or not has_replacement_customer_care(user)
        or company not in allowed_companies(user)
    ):

        frappe.throw(
            _("Customer Care is not authorised for this company."),
            frappe.PermissionError
        )


def query_conditions(user=None):

    user = user or frappe.session.user

    scope = access_scope(user)

    if scope == "all":
        return ""

    companies = allowed_companies(user)

    if not companies or scope == "none":
        return "1 = 0"

    escaped = ", ".join(
        frappe.db.escape(company)
        for company in sorted(companies)
    )

    table = "`tabOkavango Item Replacement`"

    condition = f"{table}.company IN ({escaped})"

    if scope == "own":

        escaped_user = frappe.db.escape(user)

        condition += (
            f" AND {table}.owner = {escaped_user}"
        )

    return "(" + condition + ")"


def has_permission(
    doc,
    user=None,
    permission_type=None,
    **kwargs
):

    user = user or frappe.session.user

    ptype = (
        kwargs.get("ptype")
        or permission_type
        or "read"
    )

    if user == "Administrator":
        return None

    scope = access_scope(user)

    if scope == "none":
        return False

    if doc.company not in allowed_companies(user):
        return False

    if scope == "own" and doc.owner != user:
        return False

    if ptype in ("read", "select", "print", "email"):

        # Preserve ordinary Frappe role permissions.
        # This hook restricts access but does not grant it.
        return None

    if ptype == "write":

        if not has_replacement_stores(user):
            return False

        return None

    if ptype in (
        "create", "submit", "cancel",
        "delete", "amend", "share"
    ):
        return False

    return None


STOCK_LINK = "custom_okavango_replacement_request"



RESTORATION_LINK = "custom_okavango_restoration_request"


def stock_entry_query_conditions(user=None):

    user = user or frappe.session.user

    if user == "Administrator":
        return ""

    table = "`tabStock Entry`"

    issue_empty = (
        f"COALESCE({table}.{STOCK_LINK}, '') = ''"
    )

    receipt_empty = (
        f"COALESCE({table}.{RESTORATION_LINK}, '') = ''"
    )

    ordinary = f"({issue_empty} AND {receipt_empty})"

    companies = allowed_companies(user)

    if not companies or access_scope(user) != "company":
        return ordinary

    escaped = ", ".join(
        frappe.db.escape(company)
        for company in sorted(companies)
    )

    issue = f"""
        (
            {receipt_empty}
            AND EXISTS (
                SELECT 1
                FROM `tabOkavango Item Replacement` r
                WHERE r.name = {table}.{STOCK_LINK}
                  AND r.stock_entry = {table}.name
                  AND r.company = {table}.company
                  AND r.company IN ({escaped})
            )
        )
    """

    receipt = f"""
        (
            {issue_empty}
            AND EXISTS (
                SELECT 1
                FROM `tabOkavango Item Replacement` r
                WHERE r.name = {table}.{RESTORATION_LINK}
                  AND r.original_stock_restoration = {table}.name
                  AND r.company = {table}.company
                  AND r.company IN ({escaped})
            )
        )
    """

    return f"({ordinary} OR {issue} OR {receipt})"


def stock_entry_has_permission(
    doc, user=None, permission_type=None, **kwargs
):

    user = user or frappe.session.user

    ptype = (
        kwargs.get("ptype")
        or permission_type
        or "read"
    )

    if user == "Administrator":
        return None

    issue = doc.get(STOCK_LINK)
    receipt = doc.get(RESTORATION_LINK)

    if doc.name and not doc.is_new():

        persisted = frappe.db.get_value(
            "Stock Entry",
            doc.name,
            [STOCK_LINK, RESTORATION_LINK],
            as_dict=True
        ) or {}

        issue = persisted.get(STOCK_LINK) or issue

        receipt = (
            persisted.get(RESTORATION_LINK) or receipt
        )

    if not issue and not receipt:
        return None

    # No Stock Entry may have both managed references.

    if issue and receipt:
        return False

    reverse_field = (
        "stock_entry"
        if issue else
        "original_stock_restoration"
    )

    request = frappe.db.get_value(
        DOCTYPE,
        issue or receipt,
        ["company", reverse_field],
        as_dict=True
    )

    if (
        not request
        or request.get(reverse_field) != doc.name
        or request.company != doc.company
        or request.company not in allowed_companies(user)
        or access_scope(user) != "company"
    ):
        return False

    if ptype in ("read", "select", "print"):
        return None

    # Restoration processing remains locked until
    # the combined posting service is implemented.

    if receipt:
        from .combined_posting import receipt_permission

        if receipt_permission(doc, user, ptype):
            return None

        return False

    if ptype in ("write", "submit"):

        if not has_replacement_stores(user):
            return False

        return None

    return False


def protect_replacement_share(doc, method=None):

    doctype = doc.get("share_doctype")
    name = doc.get("share_name")

    managed = doctype == DOCTYPE

    if doctype == "Stock Entry" and name:

        links = frappe.db.get_value(
            "Stock Entry",
            name,
            [STOCK_LINK, RESTORATION_LINK],
            as_dict=True
        ) or {}

        managed = bool(
            links.get(STOCK_LINK)
            or links.get(RESTORATION_LINK)
        )

    if managed:

        frappe.throw(
            _("Managed replacement records cannot be shared."),
            frappe.PermissionError
        )
