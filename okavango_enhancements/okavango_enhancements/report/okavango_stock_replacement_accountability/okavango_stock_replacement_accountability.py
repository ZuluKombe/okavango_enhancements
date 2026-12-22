import frappe

from frappe import _
from frappe.utils import (
    add_days, getdate, today, flt
)

from okavango_enhancements.item_replacement import (
    api, permissions as security
)


REPORT_ROLES = (
    security.STORES_ROLES
    | security.OVERSIGHT_ROLES
)


def require_access(company):

    user = frappe.session.user

    if (
        security.access_scope(user)
        not in ("all", "company")
        or company not in security.allowed_companies(user)
        or not frappe.has_permission(api.DOCTYPE, "read")
        or not frappe.has_permission(api.DOCTYPE, "report")
    ):

        frappe.throw(
            _("Not authorised for this replacement report."),
            frappe.PermissionError
        )


def execute(filters=None):

    filters = frappe._dict(filters or {})

    company = filters.get("company")

    if not company:

        frappe.throw(_("Select a company."))

    require_access(company)

    start = getdate(
        filters.get("from_date")
        or add_days(today(), -30)
    )

    end = getdate(
        filters.get("to_date")
        or today()
    )

    if start > end:

        frappe.throw(
            _("From Date cannot exceed To Date.")
        )

    if (end - start).days > 366:

        frappe.throw(
            _("Select a reporting period within 366 days.")
        )

    conditions = [
        ["company", "=", company],
        ["creation", ">=", str(start)],
        ["creation", "<", str(add_days(end, 1))]
    ]

    status = filters.get("replacement_status")

    if status:

        permitted = {
            "Pending Stores",
            "Pending Approval",
            "Returned for Correction",
            "Completed",
            "Rejected",
            "Cancelled"
        }

        if status not in permitted:

            frappe.throw(_("Invalid replacement status."))

        conditions.append([
            "replacement_status", "=", status
        ])

    if filters.get("sales_invoice"):

        conditions.append([
            "sales_invoice", "=",
            filters.sales_invoice
        ])

    if filters.get("completed_by"):

        conditions.append([
            "completed_by", "=",
            filters.completed_by
        ])

    # Use permission-aware document retrieval.
    # Never use unrestricted SQL for the report.

    requests = frappe.get_list(
        api.DOCTYPE,
        filters=conditions,
        fields=["name"],
        order_by="creation desc, name desc",
        limit_page_length=2001
    )

    if len(requests) > 2000:

        frappe.throw(
            _("Too many records. Shorten the reporting period.")
        )

    data = []

    for record in requests:

        doc = frappe.get_doc(
            api.DOCTYPE, record.name
        )

        doc.check_permission("read")

        if doc.company != company:

            frappe.throw(
                _("Company restriction failed."),
                frappe.PermissionError
            )

        completed = (
            doc.replacement_status == "Completed"
            and bool(doc.stock_posting_evidence)
        )

        original = []
        replacement = []
        warehouses = []
        verified = []

        for row in doc.items:

            original.append(
                f"{row.original_item}: "
                f"{flt(row.qty_to_replace):g} "
                f"{row.original_uom or ''}"
            )

            replacement.append(
                f"{row.replacement_item}: "
                f"{flt(row.replacement_qty):g} "
                f"{row.replacement_uom or ''}"
            )

            warehouses.append(
                f"{row.original_warehouse or '-'} -> "
                f"{row.replacement_warehouse or '-'}"
            )

            verified.append(
                f"{flt(row.verified_qty):g} "
                f"{row.replacement_uom or ''}"
            )

        # One report row per request, preventing
        # duplication of total costs for multi-item requests.

        data.append({
            "request": doc.name,
            "company": doc.company,
            "request_date": doc.creation,
            "sales_invoice": doc.sales_invoice,
            "replacement_status":
                doc.replacement_status,
            "original_items": " | ".join(original),
            "replacement_items":
                " | ".join(replacement),
            "warehouses": " | ".join(warehouses),
            "verified_quantities": " | ".join(verified),
            "requested_by": doc.requested_by,
            "verified_by": doc.physically_verified_by,
            "completed_by": doc.completed_by,
            "completed_on": doc.completed_on,
            "stock_correction_route":
                doc.stock_correction_route,
            "original_stock_restoration":
                doc.original_stock_restoration,
            "replacement_stock_entry":
                doc.stock_entry,
            "stock_accounting_currency":
                doc.stock_accounting_currency,
            "restored_value": (
                flt(doc.original_stock_restored_value)
                if completed else None
            ),
            "issued_value": (
                flt(doc.replacement_stock_issued_value)
                if completed else None
            ),
            "net_expense_change": (
                flt(doc.net_stock_expense_change)
                if completed else None
            ),
        })

    completed_rows = [
        row for row in data
        if row["replacement_status"] == "Completed"
    ]

    valued_rows = [
        row for row in completed_rows
        if row["issued_value"] is not None
        and row["stock_accounting_currency"] == "ZMW"
    ]

    pending = sum(
        row["replacement_status"] == "Pending Stores"
        for row in data
    )

    restored = sum(
        row["restored_value"]
        for row in valued_rows
    )

    issued = sum(
        row["issued_value"]
        for row in valued_rows
    )

    net = sum(
        row["net_expense_change"]
        for row in valued_rows
    )

    summary = [
        {
            "label": _("Total Requests"),
            "value": len(data),
            "datatype": "Int",
            "indicator": "Blue"
        },
        {
            "label": _("Pending Stores"),
            "value": pending,
            "datatype": "Int",
            "indicator": "Orange"
        },
        {
            "label": _("Completed"),
            "value": len(completed_rows),
            "datatype": "Int",
            "indicator": "Green"
        },
        {
            "label": _("Stock Value Restored"),
            "value": restored,
            "datatype": "Currency",
            "currency": "ZMW"
        },
        {
            "label": _("Replacement Stock Cost"),
            "value": issued,
            "datatype": "Currency",
            "currency": "ZMW"
        },
        {
            "label": _("Net Inventory Expense Change"),
            "value": net,
            "datatype": "Currency",
            "currency": "ZMW",
            "indicator": (
                "Green" if net < 0 else "Blue"
            )
        }
    ]

    message = _(
        "Costs represent recorded stock posting values, "
        "not customer refunds or selling price differences."
    )

    if len(valued_rows) != len(completed_rows):

        message += " " + _(
            "Some completed requests lack verified ZMW "
            "stock accounting evidence and are excluded "
            "from the monetary summary."
        )

    return (
        get_columns(),
        data,
        message,
        None,
        summary
    )


def get_columns():

    def col(name, label, kind="Data", width=150, options=None):

        result = {
            "fieldname": name,
            "label": _(label),
            "fieldtype": kind,
            "width": width
        }

        if options:
            result["options"] = options

        return result

    return [
        col("request", "Replacement Request",
            "Link", 175, api.DOCTYPE),

        col("company", "Company",
            "Link", 180, "Company"),

        col("request_date", "Requested On",
            "Datetime", 160),

        col("sales_invoice", "Original Invoice",
            "Link", 145, "Sales Invoice"),

        col("replacement_status", "Status",
            "Data", 145),

        col("original_items", "Original Items",
            "Data", 260),

        col("replacement_items", "Replacement Items",
            "Data", 260),

        col("warehouses", "Warehouses",
            "Data", 250),

        col("verified_quantities", "Verified Quantities",
            "Data", 150),

        col("requested_by", "Requested By",
            "Link", 200, "User"),

        col("verified_by", "Stores Verified By",
            "Link", 200, "User"),

        col("completed_by", "Stores Completed By",
            "Link", 200, "User"),

        col("completed_on", "Completed On",
            "Datetime", 160),

        col("stock_correction_route", "Processing Route",
            "Data", 250),

        col("original_stock_restoration", "Restoration Entry",
            "Link", 180, "Stock Entry"),

        col("replacement_stock_entry", "Replacement Entry",
            "Link", 180, "Stock Entry"),

        col("stock_accounting_currency", "Currency",
            "Link", 90, "Currency"),

        col("restored_value", "Stock Value Restored",
            "Currency", 150, "stock_accounting_currency"),

        col("issued_value", "Replacement Stock Cost",
            "Currency", 150, "stock_accounting_currency"),

        col("net_expense_change", "Net Expense Change",
            "Currency", 150, "stock_accounting_currency"),

    ]
