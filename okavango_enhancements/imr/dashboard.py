from collections import defaultdict

import frappe
from frappe.utils import nowdate, getdate, add_months, get_first_day, flt

from . import service as s
from .permissions import scope, report_company, roles_for_company


@frappe.whitelist()
def get_dashboard(company=None):
    company = report_company(frappe.session.user, company)
    roles = roles_for_company(frappe.session.user, company)

    if scope(frappe.session.user, company) != "all" or (
        frappe.session.user != "Administrator"
        and not roles & {
            s.APPROVER,
            s.STORES,
            s.FINANCE,
            s.CANCELLER
        }
    ):
        s.deny("Management dashboard access is restricted.")

    first = get_first_day(nowdate())

    rows = frappe.get_list(
        s.IMR,
        filters={"company": company},
        fields=[
            "name",
            "workflow_state",
            "docstatus",
            "fulfilment_status",
            "approved_on"
        ],
        limit_page_length=0
    )

    result = dict(
        pending=sum(
            r.workflow_state == s.PENDING for r in rows
        ),
        approved_month=sum(
            bool(
                r.docstatus == 1
                and r.approved_on
                and getdate(r.approved_on) >= first
            )
            for r in rows
        ),
        awaiting=sum(
            r.docstatus == 1
            and r.fulfilment_status == "Awaiting Physical Issue"
            for r in rows
        )
    )

    if (
        frappe.session.user == "Administrator"
        or roles & {s.FINANCE, s.CANCELLER}
    ):
        names = [
            r.name for r in rows
            if r.docstatus == 1
        ]

        totals = defaultdict(float)
        purposes = defaultdict(float)

        if names:
            entries = frappe.get_all(
                "Stock Entry",
                filters={
                    s.REFERENCE: ["in", names],
                    "company": company,
                    "docstatus": 1,
                    "posting_date": [
                        ">=",
                        add_months(first, -5)
                    ]
                },
                fields=[
                    s.REFERENCE,
                    s.PURPOSE_FIELD,
                    "posting_date",
                    "name"
                ],
                limit_page_length=0
            )

            for entry in entries:
                month = getdate(
                    entry.posting_date
                ).strftime("%Y-%m")

                value = sum(s.posted_item_costs(frappe.get_doc("Stock Entry", entry.name)).values())

                totals[month] += value

                if getdate(entry.posting_date) >= first:
                    purpose = (
                        entry.get(s.PURPOSE_FIELD)
                        or "Other Internal Consumption"
                    )

                    purposes[purpose] += value

        configured_purposes = frappe.get_all(
            s.PURPOSE_MASTER,
            filters={"enabled": 1},
            pluck="name",
            order_by="name asc",
            limit_page_length=0
        )

        purpose_labels = sorted(
            set(configured_purposes) | set(purposes.keys())
        )

        months = [
            getdate(
                add_months(first, offset)
            ).strftime("%Y-%m")
            for offset in range(-5, 1)
        ]

        result.update(
            cost=totals[months[-1]],
            purpose_labels=purpose_labels,
            purpose_values=[
                purposes[purpose]
                for purpose in purpose_labels
            ],
            month_labels=months,
            month_values=[
                totals[month]
                for month in months
            ]
        )

    return result
