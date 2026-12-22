# OKAVANGO_REQUESTER_HANDOVER_V1
import frappe

from . import (
    api, submission, fulfilment, handover,
    permissions as security
)

require = submission.require

INTERFACE_READY = True


def ready(company=None):

    return (
        INTERFACE_READY
        and handover.ready(company)
    )


def validate_request_name(value):

    require(
        isinstance(value, str)
        and value.startswith("REP-")
        and 4 < len(value) <= 140,
        "Invalid replacement request reference."
    )

    return value


def require_dispatch_role():

    access = fulfilment.handover_access()

    companies, customer_care, dispatch = access

    if not companies or not (customer_care or dispatch):

        frappe.throw(
            "Authorised handover employee required.",
            frappe.PermissionError
        )

    return access


@frappe.whitelist(methods=["GET"])
def can_release(request_name):

    if not ready():

        return {"allowed": False}

    try:

        name = validate_request_name(request_name)

        request = frappe.get_doc(
            api.DOCTYPE, name
        )

        request.check_permission("read")
        request.check_permission("write")

        submission.require_store_company(
            request.company
        )

        allowed = (
            ready(request.company)
            and request.docstatus == 0
            and request.replacement_status == "Completed"
            and request.fulfilment_status == "Not Released"
            and request.completed_by == frappe.session.user
            and not request.fulfilment_manifest
        )

        if allowed:
            from .history import active
            docs = active(frappe.get_doc("Sales Invoice", request.sales_invoice))
            allowed = bool(docs and docs[-1].name == request.name)
        return {"allowed": bool(allowed)}

    except (
        frappe.PermissionError,
        frappe.ValidationError,
        frappe.DoesNotExistError
    ):

        frappe.clear_messages()

        return {"allowed": False}


@frappe.whitelist(methods=["POST"])
def release_replacement(
    request_name,
    expected_modified,
    release_evidence
):

    require(
        ready(),
        "Replacement interface is disabled."
    )

    name = validate_request_name(request_name)

    require(
        isinstance(expected_modified, str)
        and isinstance(release_evidence, str),
        "Invalid release parameters."
    )

    return fulfilment.release_for_dispatch(
        name,
        expected_modified,
        release_evidence
    )


@frappe.whitelist(methods=["GET"])
def dispatch_queue(company=None, offset=0):

    require(
        ready(),
        "Replacement interface is disabled."
    )

    allowed, customer_care, dispatch = require_dispatch_role()

    if company:

        require(
            isinstance(company, str)
            and company in allowed,
            "Company is not available for this user."
        )

        allowed = {company}

    companies = sorted(
        name for name in allowed
        if ready(name)
    )

    if not companies:

        return {
            "records": [],
            "next_offset": None
        }

    try:

        offset = int(offset)

    except (ValueError, TypeError):

        frappe.throw("Invalid queue offset.")

    require(
        0 <= offset <= 10000,
        "Invalid queue offset."
    )

    user = frappe.session.user

    # Explicit company and employee restrictions.
    # No general replacement-document permission
    # is granted to the Dispatch role.

    # Scope the queue before pagination.
    # Customer Care sees own consent-confirmed requests.
    # Dedicated Dispatch retains independent company access.

    rows = frappe.db.sql(
        """
        SELECT
            name,
            company,
            sales_invoice,
            modified,
            fulfilment_released_on
        FROM `tabOkavango Item Replacement`
        WHERE company IN %(companies)s
          AND docstatus = 0
          AND replacement_status = 'Completed'
          AND fulfilment_status = 'Ready for Dispatch'
          AND customer_confirmed = 1
          AND TRIM(COALESCE(confirmation_reference, '')) <> ''
          AND COALESCE(requested_by, '') <> ''
          AND COALESCE(confirmed_by, '') <> ''
          AND COALESCE(physically_verified_by, '')
              NOT IN ('', %(user)s)
          AND COALESCE(completed_by, '')
              NOT IN ('', %(user)s)
          AND COALESCE(fulfilment_released_by, '')
              NOT IN ('', %(user)s)
          AND (
              (
                  %(customer_care)s = 1
                  AND requested_by = %(user)s
                  AND confirmed_by = %(user)s
              )
              OR
              (
                  %(dispatch)s = 1
                  AND requested_by <> %(user)s
                  AND confirmed_by <> %(user)s
              )
          )
        ORDER BY fulfilment_released_on ASC, name ASC
        LIMIT 101 OFFSET %(offset)s
        """,
        {
            "companies": tuple(companies),
            "user": user,
            "customer_care": int(customer_care),
            "dispatch": int(dispatch),
            "offset": offset
        },
        as_dict=True
    )

    records = [
        {
            "request": row.name,
            "company": row.company,
            "sales_invoice": row.sales_invoice,
            "modified": str(row.modified),
            "released_on": str(
                row.fulfilment_released_on
            ),
            "fulfilment_status": "Ready for Dispatch"
        }
        for row in rows[:100]
    ]

    return {
        "records": records,
        "next_offset": (
            offset + 100
            if len(rows) > 100 else None
        )
    }


@frappe.whitelist(methods=["GET"])
def get_manifest(request_name):

    require(
        ready(),
        "Replacement interface is disabled."
    )

    require_dispatch_role()

    return handover.get_dispatch_manifest(
        validate_request_name(request_name)
    )


@frappe.whitelist(methods=["POST"])
def confirm_dispatch(
    request_name,
    expected_modified,
    mode,
    handover_reference
):

    require(
        ready(),
        "Replacement interface is disabled."
    )

    require_dispatch_role()

    name = validate_request_name(request_name)

    require(
        isinstance(expected_modified, str)
        and isinstance(handover_reference, str),
        "Invalid handover parameters."
    )

    return handover.confirm_handover(
        name,
        expected_modified,
        mode,
        handover_reference
    )
