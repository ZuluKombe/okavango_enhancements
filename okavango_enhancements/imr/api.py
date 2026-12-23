import frappe
from frappe.utils import (
    now_datetime,
    escape_html,
    flt,
    cint,
    getdate,
    nowdate
)

from . import service as s
from .notifications import notify


@frappe.whitelist()
def get_request_context():
    employee = s.require_role(s.REQUESTER)

    return dict(
        company=s.COMPANY,
        requested_by=frappe.session.user,
        employee=employee.name,
        employee_name=employee.employee_name,
        department=employee.department
    )


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_available_request_purposes(
    doctype,
    txt,
    searchfield,
    start,
    page_len,
    filters=None
):
    employee = s.require_role(s.REQUESTER)

    if doctype != s.PURPOSE_MASTER:
        frappe.throw("Invalid request purpose search.")

    if not employee.department:
        frappe.throw(
            "Your employee record has no assigned department."
        )

    mappings = frappe.get_all(
        s.MAPPING,
        filters={
            "company": s.COMPANY,
            "department": employee.department,
            "enabled": 1
        },
        fields=["request_purpose"],
        order_by="request_purpose asc"
    )

    available = []
    seen = set()
    search_text = (txt or "").strip().casefold()

    for mapping in mappings:
        purpose = mapping.request_purpose

        if not purpose or purpose in seen:
            continue

        seen.add(purpose)

        if search_text not in purpose.casefold():
            continue

        if not frappe.db.get_value(
            s.PURPOSE_MASTER,
            purpose,
            "enabled"
        ):
            continue

        try:
            s.account_mapping(
                purpose,
                employee.department
            )
        except frappe.ValidationError:
            frappe.clear_messages()
            continue

        available.append((purpose,))

    offset = max(0, cint(start))
    limit = max(1, min(cint(page_len), 100))

    return available[offset:offset + limit]


@frappe.whitelist()
def get_item_defaults(item_code):
    s.require_role(s.REQUESTER)

    item = s.eligible_item(
        item_code,
        frappe.session.user
    )

    return dict(
        item_code=item.name,
        item_name=item.item_name,
        stock_uom=item.stock_uom,
        uoms=sorted(set(
            [item.stock_uom] +
            [
                r.uom
                for r in item.uoms
                if flt(r.conversion_factor) > 0
            ]
        ))
    )


def locked_approved(name):
    s.lock_request(name)

    doc = frappe.get_doc(
        s.IMR,
        name,
        for_update=True
    )

    doc.check_permission("read")

    if (
        doc.company != s.COMPANY
        or doc.docstatus != 1
        or doc.workflow_state != s.APPROVED
    ):
        frappe.throw(
            "Request is not approved and posted."
        )

    entry = frappe.get_doc(
        "Stock Entry",
        doc.stock_entry,
        for_update=True
    )

    if (
        entry.docstatus != 1
        or entry.get(s.REFERENCE) != doc.name
        or entry.company != s.COMPANY
    ):
        frappe.throw(
            "Linked Stock Entry is invalid."
        )

    return doc, entry


def picking_rows(entry):
    out = []

    for row in entry.items:
        bundles = []

        if row.serial_and_batch_bundle:
            bundle = frappe.get_doc(
                "Serial and Batch Bundle",
                row.serial_and_batch_bundle
            )

            for r in bundle.entries:
                expiry = (
                    frappe.db.get_value(
                        "Batch",
                        r.batch_no,
                        "expiry_date"
                    )
                    if r.batch_no else None
                )

                bundles.append(dict(
                    batch_no=r.batch_no,
                    serial_no=r.serial_no,
                    qty=abs(flt(r.qty)),
                    expiry_date=expiry
                ))

        out.append(dict(
            item_code=row.item_code,
            item_name=row.item_name,
            qty=row.qty,
            uom=row.uom,
            stock_qty=row.transfer_qty,
            stock_uom=row.stock_uom,
            warehouse=row.s_warehouse,
            batches=bundles
        ))

    return out


@frappe.whitelist()
def get_picking_list(name):
    s.require_role(s.STORES)

    doc = frappe.get_doc(s.IMR, name)
    doc.check_permission("read")

    if (
        doc.company != s.COMPANY
        or doc.docstatus != 1
        or doc.workflow_state != s.APPROVED
    ):
        frappe.throw("Request is not approved.")

    entry = frappe.get_doc(
        "Stock Entry",
        doc.stock_entry
    )

    if (
        entry.docstatus != 1
        or entry.get(s.REFERENCE) != doc.name
    ):
        frappe.throw(
            "Invalid generated Stock Entry."
        )

    return picking_rows(entry)


@frappe.whitelist(methods=["POST"])
def confirm_issue(name, remarks):
    s.require_role(s.STORES)

    doc, entry = locked_approved(name)

    if doc.fulfilment_status != "Awaiting Physical Issue":
        frappe.throw(
            "This request is not awaiting physical issue."
        )

    if (
        not isinstance(remarks, str)
        or not remarks.strip()
    ):
        frappe.throw(
            "Confirm all quantities and allocated batches "
            "have physically been released."
        )

    for row in picking_rows(entry):
        for batch in row["batches"]:
            if (
                batch["expiry_date"]
                and getdate(batch["expiry_date"])
                <= getdate(nowdate())
            ):
                frappe.throw(
                    "Allocated batch is no longer eligible "
                    "for physical issue; escalate for correction."
                )

    frappe.db.set_value(
        s.IMR,
        doc.name,
        dict(
            fulfilment_status="Issued",
            issued_by=frappe.session.user,
            issued_on=now_datetime(),
            issue_remarks=remarks.strip()
        )
    )

    doc.add_comment(
        "Info",
        "Physical issue confirmed by "
        + escape_html(frappe.session.user)
        + ": "
        + escape_html(remarks.strip())
    )

    notify(
        frappe.get_doc(s.IMR, doc.name),
        "issued"
    )

    return {"status": "Issued"}


@frappe.whitelist(methods=["POST"])
def acknowledge_receipt(name, remarks=None):
    s.require_role(s.REQUESTER)

    doc, entry = locked_approved(name)

    if doc.requested_by != frappe.session.user:
        s.deny(
            "Only the original requester can acknowledge receipt."
        )

    if doc.fulfilment_status != "Issued":
        frappe.throw(
            "Items have not been confirmed as issued."
        )

    if (
        remarks is not None
        and not isinstance(remarks, str)
    ):
        frappe.throw("Invalid receipt remarks.")

    frappe.db.set_value(
        s.IMR,
        doc.name,
        dict(
            fulfilment_status="Receipt Acknowledged",
            received_by=frappe.session.user,
            received_on=now_datetime(),
            receipt_remarks=(remarks or "").strip()
        )
    )

    doc.add_comment(
        "Info",
        "Receipt acknowledged by "
        + escape_html(frappe.session.user)
    )

    return {"status": "Receipt Acknowledged"}
