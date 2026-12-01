"""Server-side finance approval gate. Disabled until the authorised site opts in.

A workflow is a user interface AND a state machine, not a security boundary by
itself. These hooks enforce an independent, named-user approval at submit time.
Do not make DB writes, commits, or bank releases from these hooks.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from html import escape
import json

import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime, get_datetime

FEATURE_FLAG = "okavango_finance_gl_approval_enabled"
SITE_KEY = "okavango_finance_gl_approval_authorized_site"
USERS_KEY = "okavango_finance_gl_approver_users"
PREPARER_ROLE = "Okavango GL Preparer"
PAYMENT_DRAFT_ROLE = "Okavango Payment Entry Operator"
RECEIPT_ROLE = "Sales User"
RECEIPT_CANCEL_ROLE = "Accounts Manager"
RECEIPT_OVERPAYMENT_ACCOUNTS_KEY = "okavango_customer_receipt_overpayment_accounts"
APPROVER_ROLE = "Okavango GL Final Approver"
DRAFT = "Draft"
PENDING = "Pending Executive Approval"
RETURNED = "Returned for Correction"
APPROVED = "Approved"
RECEIPT = "Customer Receipt Posted"
CANCELLED = "Cancelled"
JOURNAL_CANCEL_ACTION = "Cancel Approved Journal Entry"
CONTROLLED_DOCTYPES = ("Payment Entry", "Journal Entry")
AUDIT_FIELDS = (
    "custom_gl_prepared_by", "custom_gl_sent_at", "custom_gl_approved_by",
    "custom_gl_approved_at", "custom_gl_last_rejected_by",
    "custom_gl_last_rejected_at",
)
REASON_FIELD = "custom_gl_rejection_reason"
# Key exclusions must not include financial fields or child rows.
SNAPSHOT_EXCLUDE = {
    "name", "doctype", "owner", "creation", "modified", "modified_by",
    "docstatus", "workflow_state", "_user_tags", "_comments", "_assign",
    "_liked_by", "_seen", "idx", "parent", "parentfield", "parenttype",
    "status", "title", "in_words", "__islocal", "__unsaved",
}


def _enabled():
    return cint(frappe.conf.get(FEATURE_FLAG, 0)) == 1


def _require_site():
    if frappe.conf.get(SITE_KEY) != frappe.local.site:
        frappe.throw(_("GL approval configuration is not authorised for this site."), frappe.PermissionError)


def _approver_users():
    users = frappe.conf.get(USERS_KEY) or []
    if isinstance(users, str):
        try:
            users = json.loads(users)
        except (ValueError, TypeError):
            frappe.throw(_("Approver user configuration must be a JSON list."))
    if (
        not isinstance(users, (list, tuple))
        or len(users) != 2
        or any(not isinstance(user, str) or not user.strip() for user in users)
        or users[0] == users[1]
    ):
        frappe.throw(_("Exactly two distinct COO/CEO user accounts must be configured."))
    return set(users)


def is_authorized_approver(user=None):
    """Exact named-user allowlist AND dedicated role; no Administrator exemption."""
    _require_site()
    user = user or frappe.session.user
    if user in (None, "Guest", "Administrator"):
        return False
    return user in _approver_users() and APPROVER_ROLE in frappe.get_roles(user)


EXPENSE_SOURCE_FIELD = "custom_gl_source_expense_entry"
EXPENSE_AUDIT_FIELDS = ("custom_gl_approved_by", "custom_gl_approved_at")
AUTO_EXPENSE_ACTION = "Auto Post Approved Expense"
# Private, request-local context. Only the approved Expense Entry submit handler
# may establish it, for one newly inserted Journal Entry, inside one DB transaction.
_AUTO_EXPENSE_POST = ContextVar("okavango_finance_auto_expense_post", default=None)


def _require_expense_audit_fields():
    meta = frappe.get_meta("Expense Entry")
    missing = [field for field in EXPENSE_AUDIT_FIELDS if not meta.has_field(field)]
    if missing:
        frappe.throw(
            _("Expense Entry executive audit fields are not installed: {0}").format(", ".join(missing)),
            frappe.PermissionError,
        )


def _expense_approval_for_autopost(doc):
    """Only a signed, independently approved source can post through this JE."""
    context = _AUTO_EXPENSE_POST.get()
    if not context:
        return None
    if (
        doc.doctype != "Journal Entry"
        or context != (doc.name, doc.get(EXPENSE_SOURCE_FIELD), frappe.session.user)
    ):
        frappe.throw(_("Expense autopost context does not match the Journal Entry."), frappe.PermissionError)
    _require_expense_audit_fields()
    expense = _verify_expense_source(doc)
    if (
        not expense
        or not is_authorized_approver(frappe.session.user)
        or expense.owner == frappe.session.user
        or expense.custom_gl_approved_by != frappe.session.user
        or not expense.custom_gl_approved_at
        or doc.owner != frappe.session.user
    ):
        frappe.throw(_("A verified independent Expense Entry executive approval is required."), frappe.PermissionError)
    return expense


@contextmanager
def approved_expense_auto_post(expense_entry, journal_entry):
    """Private, single-JE posting scope; never callable through a whitelisted API."""
    if not _enabled():
        frappe.throw(_("Finance GL approval is inactive."), frappe.PermissionError)
    _require_site()
    if (
        expense_entry.doctype != "Expense Entry"
        or getattr(expense_entry, "_action", None) != "submit"
        or cint(expense_entry.docstatus) != 1
        or expense_entry.status != "Approved"
        or journal_entry.is_new()
        or journal_entry.doctype != "Journal Entry"
        or not journal_entry.name
        or journal_entry.get(EXPENSE_SOURCE_FIELD) != expense_entry.name
    ):
        frappe.throw(_("Expense posting context requires the submitted source and a saved Journal Entry."), frappe.PermissionError)
    _require_expense_audit_fields()
    source = frappe.db.get_value(
        "Expense Entry", expense_entry.name,
        ["owner", "status", "docstatus", "custom_gl_approved_by", "custom_gl_approved_at"],
        as_dict=True,
    )
    if (
        not source
        or cint(source.docstatus) != 1
        or source.status != "Approved"
        or source.owner == frappe.session.user
        or not is_authorized_approver(frappe.session.user)
        or source.custom_gl_approved_by != frappe.session.user
        or not source.custom_gl_approved_at
        or journal_entry.owner != frappe.session.user
    ):
        frappe.throw(_("The Expense Entry has no verified independent executive approval."), frappe.PermissionError)
    if _AUTO_EXPENSE_POST.get() is not None:
        frappe.throw(_("Nested automatic Expense Entry posting is not allowed."), frappe.PermissionError)
    token = _AUTO_EXPENSE_POST.set((journal_entry.name, expense_entry.name, frappe.session.user))
    try:
        yield
    finally:
        _AUTO_EXPENSE_POST.reset(token)



def _verify_expense_source(doc, previous=None):
    """Validate an immutable, submitted Expense Entry source."""
    if doc.doctype != "Journal Entry":
        return None

    source_name = doc.get(EXPENSE_SOURCE_FIELD)

    if previous is not None:
        old_source = previous.get(EXPENSE_SOURCE_FIELD)
        if (source_name or "") != (old_source or ""):
            frappe.throw(
                _("Source Expense Entry cannot be changed or removed."),
                frappe.PermissionError
            )

    if not source_name:
        bill_no = doc.get("bill_no")
        if bill_no and frappe.db.exists("Expense Entry", bill_no):
            frappe.throw(
                _("Journal Entries linked to an Expense Entry must retain the source reference."),
                frappe.PermissionError
            )
        return None

    expense = frappe.db.get_value(
        "Expense Entry",
        source_name,
        ["owner", "status", "docstatus", "company", "custom_gl_approved_by", "custom_gl_approved_at"],
        as_dict=True
    )

    if (
        not expense
        or cint(expense.docstatus) != 1
        or expense.status != "Approved"
        or not expense.owner
    ):
        frappe.throw(
            _("The linked Expense Entry must exist and be submitted and approved."),
            frappe.PermissionError
        )

    if doc.get("company") != expense.company:
        frappe.throw(
            _("Journal Entry and Expense Entry companies must match."),
            frappe.PermissionError
        )

    if doc.get("bill_no") != source_name:
        frappe.throw(
            _("The Journal Entry bill reference must match its source Expense Entry."),
            frappe.PermissionError
        )

    return expense


def _require_approver(doc=None):
    user = frappe.session.user
    if not is_authorized_approver(user):
        frappe.throw(_("Only the named COO or CEO may approve this ledger posting."), frappe.PermissionError)
    if doc and user in (doc.owner, doc.get("custom_gl_prepared_by")):
        frappe.throw(_("You cannot approve a transaction you prepared or created."), frappe.PermissionError)

    if doc and doc.doctype == "Journal Entry":
        expense = _verify_expense_source(doc)
        if expense and user == expense.owner:
            frappe.throw(
                _("You cannot approve a Journal Entry originating from an Expense Entry you created."),
                frappe.PermissionError
            )


def _require_preparer():
    if frappe.session.user in (None, "Guest") or PREPARER_ROLE not in frappe.get_roles():
        frappe.throw(_("An authorised Accounting preparer is required."), frappe.PermissionError)


def _require_receipt_poster():
    """Permit existing Sales Users to post *genuine* customer receipts only.

    This does not grant outgoing payment authority. Payment Entry Submit
    DocPerm, the Sales User workflow action and its Draft editing permission
    still apply separately. Never grant a new dedicated receipt-poster role.
    """
    actor = frappe.session.user
    if actor in (None, "Guest", "Administrator") or RECEIPT_ROLE not in frappe.get_roles(actor):
        frappe.throw(
            _("An authorised Sales User is required for customer receipts."),
            frappe.PermissionError,
        )


def _require_receipt_canceller(doc):
    """Finance cancels an already-posted customer receipt, not Sales staff."""
    actor = frappe.session.user
    if (
        actor in (None, "Guest", "Administrator")
        or RECEIPT_CANCEL_ROLE not in frappe.get_roles(actor)
        or actor == doc.owner
    ):
        frappe.throw(
            _("An independent Accounts Manager must cancel the customer receipt."),
            frappe.PermissionError,
        )


def _account_type(name, company, expected):
    if not name:
        return False
    account = frappe.db.get_value("Account", name, ["company", "account_type", "disabled", "is_group"], as_dict=True)
    return bool(account and account.company == company and account.account_type in expected
                and not account.disabled and not account.is_group)


def _is_incoming_customer_payment(doc):
    """A Receive flag alone must not exempt an alternative bank transfer."""
    return bool(
        doc.doctype == "Payment Entry"
        and doc.get("payment_type") == "Receive"
        and doc.get("party_type") == "Customer"
        and doc.get("party")
        and float(doc.get("paid_amount") or 0) > 0
        and float(doc.get("received_amount") or 0) > 0
        and _account_type(doc.get("paid_from"), doc.get("company"), {"Receivable"})
        and _account_type(doc.get("paid_to"), doc.get("company"), {"Bank", "Cash"})
    )


def genuine_customer_receipt(doc):
    """Allow ordinary receipts and a single liability credit for the exact excess."""
    if not _is_incoming_customer_payment(doc):
        return False

    deductions = doc.get("deductions") or []
    if not deductions:
        return True
    if len(deductions) != 1 or doc.get("taxes") or doc.get("apply_tax_withholding_amount"):
        return False

    deduction = deductions[0]
    company = doc.get("company")
    accounts = frappe.conf.get(RECEIPT_OVERPAYMENT_ACCOUNTS_KEY)
    account_name = accounts.get(company) if isinstance(accounts, dict) else None
    if (
        not account_name
        or deduction.get("account") != account_name
        or deduction.get("is_exchange_gain_loss")
    ):
        return False

    account = frappe.db.get_value(
        "Account", account_name, ["company", "root_type", "disabled", "is_group"], as_dict=True
    )
    if (
        not account
        or account.company != company
        or account.root_type != "Liability"
        or account.disabled
        or account.is_group
    ):
        return False

    precision = doc.precision("base_paid_amount")
    paid = flt(doc.get("base_paid_amount"), precision)
    received = flt(doc.get("base_received_amount"), precision)
    allocated = flt(doc.get("base_total_allocated_amount"), precision)
    amount = flt(deduction.get("amount"), precision)
    return paid == received and 0 < allocated < paid and amount == flt(allocated - paid, precision)


def _clean(value):
    if isinstance(value, dict):
        return {
            key: _clean(val) for key, val in value.items()
            if key not in SNAPSHOT_EXCLUDE
            and not str(key).startswith("custom_gl_")
            and not str(key).startswith("_")
        }
    if isinstance(value, (list, tuple)):
        return [_clean(item) for item in value]
    return value


def _fingerprint(doc):
    """Capture full financial parent/child payload, not merely the grand total."""
    data = doc.as_dict()
    return sha256(json.dumps(_clean(data), sort_keys=True, default=str,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


def _require_fields(doc):
    meta = frappe.get_meta(doc.doctype)
    needed = AUDIT_FIELDS + (REASON_FIELD, "workflow_state")
    if doc.doctype == "Journal Entry":
        needed += (EXPENSE_SOURCE_FIELD,)
    missing = [field for field in needed if not meta.has_field(field)]
    if missing:
        frappe.throw(_("GL workflow is not installed on {0}: {1}").format(
            doc.doctype, ", ".join(missing)))


def _require_support(doc):
    """Supporting evidence on the JE, linked OPR, or source Expense Entry."""
    if frappe.db.exists("File", {"attached_to_doctype": doc.doctype,
                                "attached_to_name": doc.name, "is_folder": 0}):
        return
    if doc.doctype == "Journal Entry" and doc.get(EXPENSE_SOURCE_FIELD):
        source = _verify_expense_source(doc)
        if source and frappe.db.exists("File", {
            "attached_to_doctype": "Expense Entry",
            "attached_to_name": doc.get(EXPENSE_SOURCE_FIELD),
            "is_folder": 0,
        }):
            return
    source_name = doc.get("custom_operational_payment_request") if doc.doctype == "Journal Entry" else None
    if source_name and frappe.db.exists("Operational Payment Request", source_name):
        if frappe.db.exists("File", {"attached_to_doctype": "Operational Payment Request",
                                    "attached_to_name": source_name, "is_folder": 0}):
            return
        if frappe.db.get_value("Operational Payment Request", source_name, "supporting_document"):
            return
    frappe.throw(_("Attach supporting evidence to the entry, linked Expense Entry, or OPR before approval."))



def _check_cancellation_transition(doc, previous):
    """Refuse cancellations that bypass the exact approved workflow path.

    Expense-linked JEs (including historical entries) are held until a
    separately designed coordinated reversal is tested and authorised.
    """
    if doc.doctype == "Journal Entry" and (
        doc.get(EXPENSE_SOURCE_FIELD)
        or (previous and previous.get(EXPENSE_SOURCE_FIELD))
    ):
        frappe.throw(
            _("Expense-linked Journal Entries cannot be cancelled independently. "
              "Use a coordinated expense reversal procedure."),
            frappe.PermissionError,
        )
    if (
        not previous
        or cint(previous.docstatus) != 1
        or cint(doc.docstatus) != 2
        or doc.get("workflow_state") != CANCELLED
    ):
        frappe.throw(_("Cancellation must use an approved workflow action."), frappe.PermissionError)
    if doc.owner != previous.owner or _fingerprint(doc) != _fingerprint(previous):
        frappe.throw(_("Cancellation cannot change posted financial details."), frappe.PermissionError)
    for field in AUDIT_FIELDS + (REASON_FIELD,):
        if doc.get(field) != previous.get(field):
            frappe.throw(_("Cancellation cannot modify the approval audit."), frappe.PermissionError)

    old_state = previous.get("workflow_state")
    if doc.doctype == "Payment Entry" and old_state == RECEIPT:
        if not _is_incoming_customer_payment(previous):
            frappe.throw(_("Only genuine customer receipts use receipt cancellation."), frappe.PermissionError)
        _require_receipt_canceller(doc)
        return
    if old_state == APPROVED:
        if doc.doctype == "Journal Entry" and frappe.session.user == "Administrator":
            from frappe.model.workflow import get_transitions

            if not any(
                transition.action == JOURNAL_CANCEL_ACTION
                and transition.next_state == CANCELLED
                and transition.allowed == APPROVER_ROLE
                for transition in get_transitions(previous)
            ):
                frappe.throw(
                    _("Administrator cancellation requires the Cancel Approved Journal Entry workflow action."),
                    frappe.PermissionError,
                )
            return
        _require_approver(doc)
        return
    frappe.throw(_("Cancellation is unavailable for this workflow state."), frappe.PermissionError)


def validate(doc, method=None):
    """Validate state changes, freeze pending financial amounts, seal audit fields."""
    if not _enabled() or doc.doctype not in CONTROLLED_DOCTYPES:
        return
    _require_site()
    _require_fields(doc)
    previous = doc.get_doc_before_save()
    if previous and cint(previous.docstatus) == 1 and cint(doc.docstatus) == 2:
        _check_cancellation_transition(doc, previous)
        return
    _verify_expense_source(doc, previous)
    state = doc.get("workflow_state") or DRAFT
    old_state = (previous.get("workflow_state") or DRAFT) if previous else None

    if not previous:
        if state != DRAFT:
            frappe.throw(_("New finance transactions must start in Draft."), frappe.PermissionError)
        for field in AUDIT_FIELDS:
            doc.set(field, None)
        doc.set(REASON_FIELD, None)
        return

    # Desk may round read-only Datetime fields to whole seconds.
    # Restore the exact server value; never persist client audit changes.
    for field in AUDIT_FIELDS:
        incoming = doc.get(field)
        stored = previous.get(field)

        if incoming == stored:
            continue

        field_meta = frappe.get_meta(doc.doctype).get_field(field)

        # Browser JSON uses strings; database values may be datetime objects.
        # Equivalent timestamps are not audit modifications.
        if (
            field_meta
            and field_meta.fieldtype == "Datetime"
            and incoming is not None
            and stored is not None
            and get_datetime(incoming) == get_datetime(stored)
        ):
            doc.set(field, stored)
            continue

        if (
            field_meta
            and field_meta.fieldtype == "Datetime"
            and incoming
            and stored
        ):
            incoming_dt = get_datetime(incoming)
            stored_dt = get_datetime(stored)

            if (
                incoming_dt.microsecond == 0
                and abs((incoming_dt - stored_dt).total_seconds()) < 1
            ):
                doc.set(field, stored)
                continue

        frappe.throw(
            _("Approval audit fields are controlled by the server."),
            frappe.PermissionError
        )

    # Financial changes after an approval request require returning for correction.
    if old_state == PENDING and _fingerprint(doc) != _fingerprint(previous):
        frappe.throw(_("Financial details changed during approval; return the draft for correction."))

    if state == old_state:
        if old_state == PENDING and doc.get(REASON_FIELD) != previous.get(REASON_FIELD):
            _require_approver(doc)
        return

    if old_state in (DRAFT, RETURNED) and state == PENDING:
        if cint(doc.docstatus) != 0:
            frappe.throw(_("Pending approval must remain a Draft document."))
        _require_preparer()
        doc.set("custom_gl_prepared_by", frappe.session.user)
        doc.set("custom_gl_sent_at", now_datetime())
        doc.set(REASON_FIELD, None)
        return

    if old_state == PENDING and state == RETURNED:
        _require_approver(doc)
        if cint(doc.docstatus) != 0:
            frappe.throw(_("Returned transactions must remain unsubmitted."))
        if len((doc.get(REASON_FIELD) or "").strip()) < 8:
            frappe.throw(_("Record a clear rejection reason of at least 8 characters before returning."))
        doc.set("custom_gl_last_rejected_by", frappe.session.user)
        doc.set("custom_gl_last_rejected_at", now_datetime())
        return

    if old_state == DRAFT and state == APPROVED and doc.doctype == "Journal Entry":
        # The only direct Draft -> Approved path is for a JE automatically
        # generated inside the on_submit hook of its already-approved Expense.
        expense = _expense_approval_for_autopost(doc)
        if not expense or cint(doc.docstatus) != 1:
            frappe.throw(_("Automatic expense GL posting is not authorised."), frappe.PermissionError)
        if _fingerprint(doc) != _fingerprint(previous):
            frappe.throw(_("Automated posting changed Journal Entry financial details."))
        return

    if old_state == PENDING and state == APPROVED:
        _require_approver(doc)
        if cint(doc.docstatus) != 1:
            frappe.throw(_("Approval must submit and post the document in one transaction."))
        return

    if old_state == DRAFT and state == RECEIPT and doc.doctype == "Payment Entry":
        _require_receipt_poster()
        if not genuine_customer_receipt(doc) or cint(doc.docstatus) != 1:
            frappe.throw(_("Receipt-only posting requires a genuine incoming customer receipt."))
        return

    frappe.throw(_("Unauthorised financial workflow state transition: {0} -> {1}").format(
        old_state, state), frappe.PermissionError)


EXPENSE_RETURN_REASON_FIELD = "custom_gl_expense_return_reason"


def expense_validate_return(doc, method=None):
    """Enforce independent return decisions and a recorded reason."""
    if not _enabled() or doc.doctype != "Expense Entry":
        return
    _require_site()
    prior = doc.get_doc_before_save()
    _require_expense_audit_fields()
    # The validation event runs before before_submit; unsubmitted expenses
    # must never be allowed to store fabricated executive audit values.
    if cint(doc.docstatus) == 0 and any(doc.get(field) for field in EXPENSE_AUDIT_FIELDS):
        frappe.throw(_("Expense approval audit fields are server controlled."), frappe.PermissionError)
    if not prior:
        if doc.get("status") == RETURNED:
            frappe.throw(_("New Expense Entries cannot start Returned."), frappe.PermissionError)
        return

    previous_state = prior.get("status")
    current_state = doc.get("status")
    reason = (doc.get(EXPENSE_RETURN_REASON_FIELD) or "").strip()
    if previous_state == "Pending" and current_state == RETURNED:
        actor = frappe.session.user
        if (
            not prior.owner or actor == prior.owner
            or doc.owner != prior.owner
            or cint(prior.docstatus) != 0
            or cint(doc.docstatus) != 0
        ):
            frappe.throw(_("Independent executive approval required for return."), frappe.PermissionError)
        _require_approver(prior)
        if len(reason) < 8:
            frappe.throw(_("Enter a return reason of at least 8 characters before returning."))
        return

    if current_state == RETURNED and previous_state != RETURNED:
        frappe.throw(_("Invalid Expense Entry return transition."), frappe.PermissionError)

    if previous_state == RETURNED and current_state == RETURNED:
        if doc.get(EXPENSE_RETURN_REASON_FIELD) != prior.get(EXPENSE_RETURN_REASON_FIELD):
            frappe.throw(_("Saved return reasons cannot be silently changed."), frappe.PermissionError)

    if previous_state == RETURNED and current_state == "Pending":
        # Reason is preserved in a timestamped Comment at the moment of return.
        doc.set(EXPENSE_RETURN_REASON_FIELD, None)


def expense_on_update(doc, method=None):
    """Preserve rejection reason as an auditable timeline event."""
    if not _enabled() or doc.doctype != "Expense Entry":
        return
    _require_site()
    prior = doc.get_doc_before_save()
    if not prior or prior.get("status") == RETURNED or doc.get("status") != RETURNED:
        return
    reason = (doc.get(EXPENSE_RETURN_REASON_FIELD) or "").strip()
    frappe.get_doc({
        "doctype": "Comment",
        "comment_type": "Info",
        "reference_doctype": "Expense Entry",
        "reference_name": doc.name,
        "content": escape("Returned for correction | Actor: {0} | At: {1} | Reason: {2}".format(
            frappe.session.user, now_datetime(), reason
        )),
    }).insert(ignore_permissions=True)


def expense_before_submit(doc, method=None):
    """Require independent approval of Expense Entries."""
    if not _enabled():
        return

    _require_site()

    if doc.doctype != "Expense Entry":
        frappe.throw(
            _("Invalid expense approval document."),
            frappe.PermissionError
        )

    actor = frappe.session.user
    _require_expense_audit_fields()
    # Same named CEO/COO allowlist and separation of duties as JE/PE approval.
    _require_approver(doc)

    saved = frappe.db.get_value(
        "Expense Entry",
        doc.name,
        ["owner", "status", "docstatus", "company", "custom_gl_approved_by", "custom_gl_approved_at"],
        as_dict=True
    )

    if (
        not saved
        or cint(saved.docstatus) != 0
        or saved.status != "Pending"
    ):
        frappe.throw(
            _("Only a saved, Pending Expense Entry may be approved."),
            frappe.PermissionError
        )

    if doc.get("status") != "Approved" or cint(doc.docstatus) != 1:
        frappe.throw(
            _("Expense Entry submission requires approval."),
            frappe.PermissionError
        )

    if (
        not saved.owner
        or doc.owner != saved.owner
        or doc.company != saved.company
    ):
        frappe.throw(
            _("Expense Entry ownership or company mismatch."),
            frappe.PermissionError
        )

    if actor == saved.owner:
        frappe.throw(
            _("You cannot approve an Expense Entry you created."),
            frappe.PermissionError
        )
    if any(saved.get(field) or doc.get(field) for field in EXPENSE_AUDIT_FIELDS):
        frappe.throw(_("Expense Entry approval fields must be empty before submission."), frappe.PermissionError)
    if not frappe.db.exists("File", {
        "attached_to_doctype": "Expense Entry", "attached_to_name": doc.name,
        "is_folder": 0,
    }):
        frappe.throw(
            _("Attach supporting evidence to the Expense Entry before executive approval."),
            frappe.PermissionError,
        )
    # Capture the source approval during the actual independently authorised
    # transition. This is persisted before the on_submit automatic JE hook.
    doc.set("custom_gl_approved_by", actor)
    doc.set("custom_gl_approved_at", now_datetime())
    doc.set("approved_by", actor)  # Legacy read-only display field (User ID).


def expense_before_update_after_submit(doc, method=None):
    """Reject any post-submit mutation of expense executive attribution."""
    if not _enabled():
        return
    _require_site()
    _require_expense_audit_fields()
    old = doc.get_doc_before_save()
    if not old or cint(old.docstatus) != 1 or cint(doc.docstatus) != 1:
        frappe.throw(_("Submitted Expense Entry history is required."), frappe.PermissionError)
    if (
        doc.owner != old.owner
        or doc.company != old.company
        or doc.get("status") != old.get("status")
        or doc.get("approved_by") != old.get("approved_by")
    ):
        frappe.throw(_("Submitted Expense Entry approval details are immutable."), frappe.PermissionError)
    if doc.get("custom_gl_approved_by") != old.get("custom_gl_approved_by"):
        frappe.throw(_("Expense executive approver cannot be changed."), frappe.PermissionError)
    # Frappe Desk may present Datetime values rounded to whole seconds.
    incoming_at = doc.get("custom_gl_approved_at")
    stored_at = old.get("custom_gl_approved_at")
    if incoming_at != stored_at:
        if not incoming_at or not stored_at:
            frappe.throw(_("Expense executive approval timestamp cannot be changed."), frappe.PermissionError)
        incoming_dt = get_datetime(incoming_at)
        stored_dt = get_datetime(stored_at)
        if incoming_dt != stored_dt and not (
            incoming_dt.microsecond == 0
            and abs((incoming_dt - stored_dt).total_seconds()) < 1
        ):
            frappe.throw(_("Expense executive approval timestamp cannot be changed."), frappe.PermissionError)
        doc.set("custom_gl_approved_at", stored_at)


def expense_before_cancel(doc, method=None):
    """Do not orphan a linked JE while no coordinated reversal exists."""
    if not _enabled():
        return
    _require_site()
    if (
        frappe.db.exists("Journal Entry", {EXPENSE_SOURCE_FIELD: doc.name})
        or frappe.db.exists("Journal Entry", {"bill_no": doc.name})
    ):
        frappe.throw(
            _("A linked Journal Entry exists. Coordinate the reversal before cancelling this Expense Entry."),
            frappe.PermissionError,
        )
    _require_approver(doc)


def before_submit(doc, method=None):
    """Never trust a submitted workflow-state field without the prior draft."""
    if not _enabled() or doc.doctype not in CONTROLLED_DOCTYPES:
        return
    _require_site()
    _require_fields(doc)
    old = doc.get_doc_before_save()
    if not old or cint(old.docstatus) != 0:
        frappe.throw(_("A saved, unsubmitted transaction is required."), frappe.PermissionError)

    if doc.doctype == "Payment Entry" and genuine_customer_receipt(doc):
        if old.get("workflow_state") != DRAFT or doc.get("workflow_state") != RECEIPT:
            frappe.throw(_("Incoming receipts must use the Customer Receipt workflow action."), frappe.PermissionError)
        _require_receipt_poster()
        return

    if (doc.doctype == "Journal Entry" and old.get("workflow_state") == DRAFT
            and doc.get("workflow_state") == APPROVED):
        expense = _expense_approval_for_autopost(doc)
        if not expense:
            frappe.throw(_("A separate executive approval is required for this Journal Entry."), frappe.PermissionError)
        if _fingerprint(old) != _fingerprint(doc):
            frappe.throw(_("Automatic posting changed Journal Entry financial details."))
        _require_support(doc)
        doc.set("custom_gl_prepared_by", expense.owner)
        doc.set("custom_gl_approved_by", expense.custom_gl_approved_by)
        doc.set("custom_gl_approved_at", expense.custom_gl_approved_at)
        return

    if old.get("workflow_state") != PENDING or doc.get("workflow_state") != APPROVED:
        frappe.throw(_("A pending COO/CEO approval is mandatory before ledger submission."), frappe.PermissionError)
    _require_approver(doc)
    if _fingerprint(old) != _fingerprint(doc):
        frappe.throw(_("Posting values differ from the submitted approval request."))
    _require_support(doc)
    doc.set("custom_gl_approved_by", frappe.session.user)
    doc.set("custom_gl_approved_at", now_datetime())


def before_update_after_submit(doc, method=None):
    """Seal executive audit and source links on updates to posted documents.

    Other permitted post-submit fields remain governed by ERPNext/Frappe.
    """
    if not _enabled() or doc.doctype not in CONTROLLED_DOCTYPES:
        return
    _require_site()
    _require_fields(doc)
    old = doc.get_doc_before_save()
    if not old or cint(old.docstatus) != 1 or cint(doc.docstatus) != 1:
        frappe.throw(_("Posted transaction update requires submitted history."), frappe.PermissionError)
    if doc.owner != old.owner or doc.get("workflow_state") != old.get("workflow_state"):
        frappe.throw(_("Posted transaction owner and approval state are immutable."), frappe.PermissionError)
    for field in AUDIT_FIELDS + (REASON_FIELD,):
        if doc.get(field) != old.get(field):
            frappe.throw(_("Posted approval audit fields cannot be modified."), frappe.PermissionError)
    _verify_expense_source(doc, old)
    if doc.doctype == "Journal Entry" and (
        doc.get("custom_operational_payment_request")
        != old.get("custom_operational_payment_request")
    ):
        frappe.throw(_("Posted OPR source cannot be changed."), frappe.PermissionError)


def before_cancel(doc, method=None):
    if not _enabled() or doc.doctype not in CONTROLLED_DOCTYPES:
        return
    _require_site()
    previous = doc.get_doc_before_save()
    if not previous:
        previous = frappe.get_doc(doc.doctype, doc.name)
    _check_cancellation_transition(doc, previous)


def on_update(doc, method=None):
    """Append explicit timeline notes. Standard Version/Workflow Action add history."""
    if not _enabled() or doc.doctype not in CONTROLLED_DOCTYPES:
        return
    previous = doc.get_doc_before_save()
    if not previous or previous.get("workflow_state") == doc.get("workflow_state"):
        return
    state = doc.get("workflow_state")
    timestamp = now_datetime()
    actor = frappe.session.user
    details = {
        PENDING: "Sent for COO/CEO approval",
        RETURNED: "Returned for correction. Reason: " + str(doc.get(REASON_FIELD) or ""),
        APPROVED: "Approved and submitted to General Ledger",
        RECEIPT: "Incoming customer receipt submitted",
        CANCELLED: "Finance transaction cancelled through the authorised workflow",
    }.get(state, "Workflow changed")
    frappe.get_doc({
        "doctype": "Comment", "comment_type": "Info", "reference_doctype": doc.doctype,
        "reference_name": doc.name,
        "content": escape(f"{details} | Actor: {actor} | Timestamp: {timestamp}"),
    }).insert(ignore_permissions=True)
