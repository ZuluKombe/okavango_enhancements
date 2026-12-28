import frappe
from frappe.model.document import Document
from frappe.utils import flt, getdate, get_datetime, nowdate, now_datetime

from okavango_enhancements.imr import service as s


REQUEST_FIELDS = (
    "required_date",
    "request_purpose",
    "beneficiary",
    "justification",
    "supporting_document"
)

PROTECTED = (
    "company", "request_date", "requested_by", "employee",
    "employee_name", "department",
    "approved_by", "approved_on", "rejected_by",
    "rejected_on", "pending_on",
    "stock_entry", "stock_posted_on", "total_issue_cost",
    "expense_account", "cost_center",
    "fulfilment_status", "issued_by", "issued_on",
    "issue_remarks", "received_by", "received_on",
    "receipt_remarks", "cancelled_by", "cancelled_on", "created_by"
)


def equivalent(doc, field, old):
    a, b = doc.get(field), old.get(field)

    if a == b or (a in (None, "") and b in (None, "")):
        return True

    df = doc.meta.get_field(field)

    if df and a and b:
        if df.fieldtype == "Datetime":
            return get_datetime(a) == get_datetime(b)

        if df.fieldtype == "Date":
            return getdate(a) == getdate(b)

    return False


def check_fields(doc, old, fields):
    for field in fields:
        if not equivalent(doc, field, old):
            s.deny(
                f"Protected request field cannot be changed: {field}"
            )


def signature(doc):
    return [
        (
            row.name,
            row.item_code,
            row.item_name,
            flt(row.qty),
            row.uom,
            row.stock_uom,
            flt(row.conversion_factor),
            flt(row.stock_qty),
            row.item_remarks or ""
        )
        for row in doc.items
    ]


def freeze(doc, old):
    check_fields(doc, old, REQUEST_FIELDS)

    if signature(doc) != signature(old):
        s.deny(
            "Requested items cannot be altered after requesting approval."
        )


def lock_previous(doc):
    locked = s.lock_request(doc.name)
    old = doc.get_doc_before_save()

    if not old or (
        locked.docstatus != old.docstatus
        or locked.workflow_state != old.workflow_state
        or get_datetime(locked.modified) != get_datetime(old.modified)
    ):
        frappe.throw("This request has changed. Reload and try again.")

    return old


class InternalMaterialRequest(Document):

    def before_insert(self):
        self.initialize_request()

    def initialize_request(self):
        employee, requester = s.draft_requester(self.employee)

        self.company = employee.company
        # Native if_owner/workflow permissions belong to the represented requester.
        # The immutable created_by field independently records the actual actor.
        self.owner = requester
        self.requested_by = requester
        self.request_date = nowdate()
        self.employee = employee.name
        self.employee_name = employee.employee_name
        self.department = employee.department
        self.workflow_state = s.DRAFT

        for field in PROTECTED[6:]:
            self.set(field, None)

        self.created_by = frappe.session.user
        self.fulfilment_status = "Not Applicable"
        self.total_issue_cost = 0
        self.rejection_reason = None
        self.cancellation_reason = None

    def before_validate(self):
        if self.is_new():
            self.initialize_request()
        else:
            lock_previous(self)

    def validate(self):
        s.require_company(self.company)

        s.validate_request_purpose(
            self.request_purpose,
            require_enabled=False
        )

        if not (self.beneficiary or "").strip() or not (
            self.justification or ""
        ).strip():
            frappe.throw(
                "Beneficiary / event and justification are required."
            )

        if not self.required_date or (
            getdate(self.required_date) < getdate(self.request_date)
        ):
            frappe.throw(
                "Required Date cannot precede Request Date."
            )

        if not self.items:
            frappe.throw("At least one item is required.")

        old = self.get_doc_before_save()

        if not old:
            if self.docstatus != 0:
                frappe.throw(
                    "New requests must be saved as drafts."
                )

            s.validate_request_purpose(self.request_purpose)
            self.populate_items()
            return

        check_fields(
            self,
            old,
            PROTECTED + ("owner", "cancellation_reason")
        )

        actor = frappe.session.user
        previous = old.workflow_state
        current = self.workflow_state

        if previous == s.DRAFT:
            employee, requester = s.draft_requester(
                old.employee, old.requested_by, old.created_by
            )

            if (
                requester != old.requested_by
                or employee.company != self.company
                or employee.name != self.employee
                or employee.department != self.department
            ):
                s.deny(
                    "Only the original, active requester in the "
                    "same department can edit a draft."
                )

            if current not in (s.DRAFT, s.PENDING) or self.docstatus != 0:
                frappe.throw("Invalid draft transition.")

            check_fields(self, old, ("rejection_reason",))

            s.validate_request_purpose(self.request_purpose)
            self.populate_items()

            if current == s.PENDING:
                if self.company == s.OCL and frappe.db.get_value(
                    "Workflow", {"document_type": s.IMR, "is_active": 1}, "send_email_alert"
                ):
                    frappe.throw("Native IMR workflow emails must be disabled for OCL.")
                s.account_mapping(
                    self.request_purpose,
                    self.department, company=self.company
                )

                self.pending_on = now_datetime()

        elif previous == s.PENDING:
            s.require_role(s.APPROVER, company=self.company)

            if actor in (old.requested_by, old.created_by):
                s.deny(
                    "Self-approval and self-rejection are prohibited."
                )

            freeze(self, old)

            if current not in (
                s.PENDING,
                s.APPROVED,
                s.REJECTED
            ):
                frappe.throw("Invalid approval transition.")

            if current == s.APPROVED:
                if self.docstatus != 1:
                    frappe.throw(
                        "Approval must submit the request."
                    )

                self.rejection_reason = None

            elif self.docstatus != 0:
                frappe.throw("Invalid document status.")

            if current == s.REJECTED:
                if not (self.rejection_reason or "").strip():
                    frappe.throw(
                        "Save a rejection reason before rejecting."
                    )

                self.rejected_by = actor
                self.rejected_on = now_datetime()

        else:
            frappe.throw(
                "This request is closed and cannot be edited."
            )

    def populate_items(self):
        for row in self.items:
            # Requester must be allowed to select the item.
            # Server owns all calculated values.
            line = s.item_data(
                row.item_code,
                row.uom,
                row.qty,
                self.requested_by, company=self.company
            )

            row.item_name = line.item_name
            row.stock_uom = line.stock_uom
            row.conversion_factor = line.conversion_factor
            row.stock_qty = line.stock_qty

    def before_submit(self):
        s.require_role(s.APPROVER, company=self.company)

        old = lock_previous(self)

        if (
            old.docstatus != 0
            or old.workflow_state != s.PENDING
            or self.workflow_state != s.APPROVED
        ):
            frappe.throw(
                "Request is not eligible for approval."
            )

        if frappe.session.user in (self.requested_by, self.created_by) or self.stock_entry:
            s.deny(
                "Self-approval or repeated posting is prohibited."
            )

        employee = s.employee_for(self.requested_by)

        if (
            employee.company != self.company
            or employee.name != self.employee
            or employee.department != self.department
        ):
            frappe.throw(
                "The requester or department changed. "
                "Reject and recreate the request."
            )

        if getdate(self.required_date) > getdate(nowdate()):
            frappe.throw(
                "Future-dated requests cannot deduct stock "
                "before their required date."
            )

        entry = s.create_stock_entry(self)

        self.approved_by = frappe.session.user
        self.approved_on = now_datetime()
        self.stock_entry = entry.name
        self.stock_posted_on = now_datetime()
        self.total_issue_cost = flt(sum(s.posted_item_costs(entry).values()))
        self.expense_account = entry.items[0].expense_account
        self.cost_center = entry.items[0].cost_center
        self.fulfilment_status = "Awaiting Physical Issue"

    def before_update_after_submit(self):
        s.require_role(
            s.CANCELLER,
            employee=(frappe.session.user != "Administrator"),
            company=self.company, activation=False
        )
        if not frappe.db.get_value(
            "User", frappe.session.user, "enabled"
        ):
            s.deny("Cancellation requires an enabled user.")

        old = lock_previous(self)

        if (
            old.workflow_state != s.APPROVED
            or self.workflow_state != s.APPROVED
            or old.fulfilment_status != "Awaiting Physical Issue"
        ):
            frappe.throw(
                "Only a cancellation reason may be saved "
                "before physical issue."
            )

        check_fields(
            self,
            old,
            PROTECTED + ("owner", "rejection_reason")
        )

        freeze(self, old)

    def before_cancel(self):
        s.require_role(
            s.CANCELLER,
            employee=(frappe.session.user != "Administrator"),
            company=self.company, activation=False
        )
        if not frappe.db.get_value(
            "User", frappe.session.user, "enabled"
        ):
            s.deny("Cancellation requires an enabled user.")

        old = lock_previous(self)

        if (
            old.docstatus != 1
            or old.workflow_state != s.APPROVED
            or self.workflow_state != s.CANCELLED
            or old.fulfilment_status != "Awaiting Physical Issue"
        ):
            frappe.throw(
                "Cancellation is only allowed before physical issue. "
                "Otherwise use a controlled return."
            )

        if not (old.cancellation_reason or "").strip() or not old.stock_entry:
            frappe.throw(
                "Save a cancellation reason; linked Stock Entry is required."
            )

        check_fields(
            self,
            old,
            PROTECTED + (
                "owner",
                "rejection_reason",
                "cancellation_reason"
            )
        )

        freeze(self, old)

        self.cancelled_by = frappe.session.user
        self.cancelled_on = now_datetime()
        self.fulfilment_status = "Cancelled"

    def on_cancel(self):
        entry = frappe.get_doc(
            "Stock Entry",
            self.stock_entry,
            for_update=True
        )

        if (
            entry.get(s.REFERENCE) != self.name
            or entry.company != self.company
            or entry.docstatus != 1
        ):
            frappe.throw(
                "Linked Stock Entry is not eligible for reversal."
            )

        with s.stock_context(entry, self.name):
            entry.flags.ignore_permissions = True
            entry.cancel()

            if entry.docstatus != 2:
                frappe.throw("Stock Entry reversal failed.")

        from okavango_enhancements.imr.notifications import notify

        notify(self, "cancelled")

    def on_update(self):
        from okavango_enhancements.imr.notifications import notify

        old = self.get_doc_before_save()

        if old and self.workflow_state != old.workflow_state:
            if self.workflow_state == s.PENDING:
                notify(self, "pending")

            elif self.workflow_state == s.REJECTED:
                notify(self, "rejected")

            elif self.workflow_state == s.APPROVED:
                notify(self, "approved")

    def on_trash(self):
        frappe.throw(
            "Internal Material Requests cannot be deleted."
        )
