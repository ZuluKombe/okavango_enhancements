"""Site-authorized, native Lending + executive-approved funding Journal Entry.

Never initiate a real bank transfer. No direct GL inserts or explicit commits.
Both vouchers post or roll back in the same request transaction.
"""
from contextvars import ContextVar
from decimal import Decimal

import frappe
from frappe.utils import cint, getdate

from .accounting import Ledger, expected_movements

SETTINGS = "Cross Company Loan Settings"
OWNER = "Okavango Catering Limited"
FUNDER = "Okavango Foods Limited"
SITE = "okavango-staging.fsn.frappe.cloud"
VERSION = "1.1.2"
JE_LOAN = "custom_cross_company_loan"
JE_DUE_TO = "custom_cross_company_due_to"
LD_JE = "custom_cross_company_funding_journal"
RESOLVER = "SA - Resolve Disbursement Payment Mode"
MARKER = "# OKAVANGO CROSS COMPANY LOAN V1: managed route"
RESOLVER_PREFIX = MARKER + '\nif not doc.get("custom_cross_company_funding_journal"):\n'
_SCOPE = ContextVar("okavango_cross_company_loan_scope", default=None)


def deny(message):
    frappe.throw(message, frappe.PermissionError)


def supported_site():
    """Reuse the existing finance site's authorization, never a request hostname.

    Staging retains its original site gate. Other sites must already have the
    independently authorized legacy executive GL policy; this feature cannot
    configure or override that policy.
    """
    site = frappe.local.site
    return bool(site and (site == SITE or (
        cint(frappe.conf.get("okavango_finance_gl_approval_enabled", 0)) == 1
        and frappe.conf.get("okavango_finance_gl_approval_authorized_site") == site
    )))


def binding_matches(s):
    bound = s.get("authorized_site")
    # Preserve the existing explicitly enabled V1 staging setting on upgrade.
    # A blank or staging-bound value can NEVER activate a different site.
    site = frappe.local.site
    return bool(site and (bound == site or (not bound and site == SITE)))


def site_bound(s):
    return supported_site() and binding_matches(s)


def configured_settings():
    # Keep routing restrictions while the central GL policy is temporarily
    # unavailable, but never apply another site's copied configuration.
    if not frappe.db.exists("DocType", SETTINGS):
        return None
    s = frappe.get_single(SETTINGS)
    return s if cint(s.enabled) == 1 and binding_matches(s) else None


def settings():
    return configured_settings() if supported_site() else None


def require_config():
    s = settings()
    if not s or not site_bound(s):
        deny("Cross-company loan funding is disabled or this site is not authorized.")
    if not resolver_ready():
        deny("Managed salary advance resolver is not installed.")
    gl = require_gl_policy()
    gl._require_site()
    return s


def validate_settings(doc):
    """Administrator-only configuration; no implicit activation or settings writes."""
    if frappe.session.user != "Administrator":
        deny("Administrator required.")
    bound = doc.get("authorized_site")
    if bound and (not supported_site() or bound != frappe.local.site):
        # Allow a copied database to be disabled/cleared, never activated.
        deny("Enter the actual authorized server site, or clear the site binding.")
    enabled = cint(doc.get("enabled")) == 1
    if frappe.local.site != SITE and bound:
        previous = frappe.db.get_single_value(SETTINGS, "authorized_site")
        if previous != bound:
            if enabled:
                deny("Save the new production site binding with funding disabled before activation.")
            if frappe.get_meta("Journal Entry").has_field(JE_LOAN) and frappe.db.exists(
                    "Journal Entry", {JE_LOAN: ["is", "set"], "docstatus": ["<", 2]}):
                deny("Reconcile active managed funding journals before rebinding this site.")
    if not enabled:
        return
    if not supported_site() or bound != frappe.local.site:
        deny("Explicit authorization for the current server site is required.")
    require_account_shape(doc.get("due_to_account"), OWNER, "Liability")
    require_account_shape(doc.get("due_from_account"), FUNDER, "Asset")
    if not resolver_ready():
        frappe.throw("Prepare the existing salary advance resolver first.")
    gl = require_gl_policy()
    gl._require_site()
    gl._approver_users()


def resolver_ready():
    source = frappe.db.get_value("Server Script", RESOLVER,
        ["script", "disabled", "reference_doctype", "doctype_event"], as_dict=True)
    return bool(source and not source.disabled
                and source.reference_doctype == "Loan Disbursement"
                and source.doctype_event == "Before Validate"
                and isinstance(source.script, str) and source.script.startswith(RESOLVER_PREFIX))


def reject_staging_qa_value(value):
    """Known QA names/references are not valid on non-staging sites."""
    if frappe.local.site != SITE and str(value or "").strip().lower().startswith(("qa-", "qa ", "qa_")):
        frappe.throw("Staging QA mappings and payment references are not permitted on this site.")


def ledger(name):
    reject_staging_qa_value(name)
    if not name:
        frappe.throw("Required ledger mapping is missing.")
    a = frappe.db.get_value("Account", name,
        ["name", "company", "root_type", "account_type", "account_currency", "is_group", "disabled"],
        as_dict=True)
    if not a:
        frappe.throw("Mapped account does not exist.")
    return Ledger(a.name, a.company, a.root_type, a.account_type or "",
                  a.account_currency, bool(a.is_group), bool(a.disabled))


def require_account_shape(name, company, root):
    a = ledger(name)
    if (a.company, a.root_type, a.currency) != (company, root, "ZMW") or a.is_group or a.disabled:
        frappe.throw("Account must be an enabled ZMW posting ledger in the designated company.")
    if a.account_type in ("Bank", "Cash", "Receivable", "Payable"):
        frappe.throw("Intercompany ledger must be a non-party, non-bank posting account.")
    return a


def lock_loan(name):
    if not name:
        frappe.throw("Loan is required.")
    if not frappe.db.sql("select name from `tabLoan` where name=%s for update", (name,)):
        frappe.throw("Loan not found.")


def resolve_approved_product(loan, app):
    """Resolve the exact approved product, including legacy salary advances.

    Older salary advances leave both native Link fields empty and store the
    product name on the submitted application. Do not backfill historical
    records or accept a conflicting native/custom selection.
    """
    loan_product = loan.get("loan_product")
    application_product = app.get("loan_product")
    custom_product = app.get("custom_loan_product_name")
    legacy = not loan_product or not application_product
    if legacy and not custom_product:
        frappe.throw("Approved salary advance has no verified loan product mapping.")
    name = application_product or custom_product
    if not name or any(value and value != name for value in
                       (loan_product, application_product, custom_product)):
        frappe.throw("Native and approved custom loan products disagree.")
    product = frappe.get_doc("Loan Product", name)
    if (product.name != name or product.company != OWNER or product.disabled
            or product.loan_account != loan.loan_account or product.get("loan_charges")
            or Decimal(str(product.rate_of_interest or 0)) != 0):
        frappe.throw("Loan product configuration is unsupported or inconsistent.")
    if legacy and (not loan.get("payment_account")
                   or product.get("payment_account") != loan.get("payment_account")
                   or amount(app.get("loan_amount")) != amount(loan.loan_amount)
                   or cint(app.get("is_term_loan")) != cint(loan.is_term_loan)
                   or cint(app.get("is_secured_loan")) != cint(loan.is_secured_loan)
                   or amount(app.get("rate_of_interest")) != amount(loan.rate_of_interest)):
        frappe.throw("Legacy product or approved loan terms do not match the sanctioned loan.")
    return product


def loan_and_application(name):
    loan = frappe.get_doc("Loan", name)
    if (loan.company != OWNER or loan.applicant_type != "Employee" or loan.docstatus != 1
            or loan.status != "Sanctioned" or not loan.repay_from_salary
            or loan.disbursed_amount or loan.is_secured_loan or not loan.is_term_loan
            or Decimal(str(loan.rate_of_interest or 0)) != 0 or not loan.loan_application):
        frappe.throw("V1 requires an undisbursed, approved, unsecured OCL employee salary advance.")
    app = frappe.get_doc("Loan Application", loan.loan_application)
    if (app.docstatus != 1 or app.workflow_state != "Approved" or app.company != OWNER
            or app.applicant_type != "Employee" or app.applicant != loan.applicant
            or app.custom_created_loan != loan.name
            or app.custom_payment_status != "Ready for Payment" or app.custom_disbursement_reference):
        frappe.throw("Application is not the linked approved advance ready for payment.")
    if frappe.db.get_value("Employee", loan.applicant, "company") != OWNER:
        frappe.throw("Employee belongs to a different company.")
    resolve_approved_product(loan, app)
    return loan, app


def bank_for_mode(mode):
    if not mode or not cint(frappe.db.get_value("Mode of Payment", mode, "enabled")):
        frappe.throw("Select an enabled payment mode.")
    rows = frappe.get_all("Mode of Payment Account",
        filters={"parent": mode, "parenttype": "Mode of Payment", "company": FUNDER},
        fields=["default_account"])
    if len(rows) != 1 or not rows[0].default_account:
        frappe.throw("Exactly one OFL payment account must be configured for this mode.")
    return rows[0].default_account


def expected(loan, mode, s):
    due_to = require_account_shape(s.due_to_account, OWNER, "Liability")
    due_from = require_account_shape(s.due_from_account, FUNDER, "Asset")
    loan_ledger = ledger(loan.loan_account)
    if loan_ledger.account_type in ("Receivable", "Payable"):
        frappe.throw("V1 supports non-party employee advance ledgers only.")
    try:
        return expected_movements(loan_company=OWNER, funding_company=FUNDER, currency="ZMW",
            amount=str(loan.loan_amount), loan_receivable=loan_ledger, due_to=due_to,
            due_from=due_from, bank=ledger(bank_for_mode(mode)))
    except ValueError as exc:
        frappe.throw(str(exc))


@frappe.whitelist(methods=["GET"])
def staging_readiness(loan_name, mode_of_payment):
    """Read-only deployment smoke test; never posts, locks or changes a record."""
    if frappe.session.user != "Administrator" or not supported_site():
        deny("Administrator on an authorized site required.")
    s = require_config()
    loan, app = loan_and_application(loan_name)
    product = resolve_approved_product(loan, app)
    moves = expected(loan, mode_of_payment, s)
    return {
        "version": VERSION,
        "product": product.name,
        "legacy_product_mapping": not bool(loan.get("loan_product") and app.get("loan_product")),
        "active_funding_journal_exists": bool(existing_funding(loan.name)),
        "submitted_disbursement_exists": bool(frappe.db.exists("Loan Disbursement", {
            "against_loan": loan.name, "docstatus": 1})),
        "expected_gl": [{"company": row.company, "account": row.account,
                         "debit": str(row.debit), "credit": str(row.credit)} for row in moves],
    }


@frappe.whitelist(methods=["GET"])
def site_readiness():
    """Report configuration before activation without modifying records."""
    if frappe.session.user != "Administrator" or not supported_site():
        deny("Administrator on an authorized site required.")
    from okavango_enhancements.finance_gl_approval import controls as gl
    s = frappe.get_single(SETTINGS) if frappe.db.exists("DocType", SETTINGS) else None
    gl_ready = False
    if gl._enabled():
        gl._require_site()
        gl._approver_users()
        gl_ready = True
    resolver_ok = resolver_ready()
    bound = bool(s and site_bound(s))
    enabled = bool(s and cint(s.enabled) == 1)
    return {
        "version": VERSION,
        "site": frappe.local.site,
        "configured_site": s.get("authorized_site") if s else None,
        "site_binding_valid": bound,
        "configured_enabled": enabled,
        "resolver_ready": resolver_ok,
        "executive_gl_policy_ready": gl_ready,
        "processing_gate_ready": bool(bound and enabled and resolver_ok and gl_ready),
        "due_to_account": s.get("due_to_account") if s else None,
        "due_from_account": s.get("due_from_account") if s else None,
    }


def existing_funding(loan, exclude=None, *, current=False):
    if not current:
        # Read-only readiness must not acquire any locks.
        filters = {JE_LOAN: loan, "docstatus": ["<", 2]}
        if exclude:
            filters["name"] = ["!=", exclude]
        return frappe.db.exists("Journal Entry", filters)

    # A normal existence lookup can use a stale REPEATABLE READ snapshot
    # even after lock_loan has waited for another request to commit.
    query = """select name from `tabJournal Entry`
        where custom_cross_company_loan=%s and docstatus<2"""
    params = (loan,)
    if exclude:
        query += " and name!=%s"
        params += (exclude,)
    rows = frappe.db.sql(query + " limit 1 for update", params)
    return rows[0][0] if rows else None


def reject_duplicate_reference(mode, reference, exclude=None):
    if not mode or not reference:
        frappe.throw("Payment mode and reference required.")
    reject_staging_qa_value(reference)
    # Serialize the same payment mode across loans until the enclosing
    # request commits or rolls back; never release this lock early.
    if not frappe.db.sql("select name from `tabMode of Payment` where name=%s for update", (mode,)):
        frappe.throw("Payment mode not found.")
    # A second transaction may already have established a consistent-read
    # snapshot before waiting on the mode row. Use a locking/current read
    # here too, not db.exists, so it sees the first committed draft.
    query = """select name from `tabJournal Entry`
        where company=%s and mode_of_payment=%s and cheque_no=%s
        and custom_cross_company_loan is not null
        and custom_cross_company_loan!='' and docstatus<2"""
    params = (FUNDER, mode, reference)
    if exclude:
        query += " and name!=%s"
        params += (exclude,)
    if frappe.db.sql(query + " limit 1 for update", params):
        frappe.throw("This payment reference is already assigned to a managed funding journal.")


def require_finance():
    if frappe.session.user in ("Guest", "Administrator") or "Salary Advance Finance" not in frappe.get_roles():
        deny("Salary Advance Finance role required.")


def require_gl_policy():
    from okavango_enhancements.finance_gl_approval import controls as gl
    if not gl._enabled():
        deny("Existing GL approval is disabled; managed funding cannot proceed.")
    return gl


def require_executive(doc):
    # Apply the central named-user, site and separation-of-duties policy.
    require_gl_policy()._require_approver(doc)


def require_funding_cancellation(doc):
    # Cancellation has a distinct central policy, including the existing
    # Administrator-only workflow exception. Do not reuse approval checks.
    require_gl_policy().before_cancel(doc)


def amount(value):
    return Decimal(str(value or 0))


def require_matching_rows(doc, targets):
    if (doc.company != FUNDER or doc.voucher_type != "Journal Entry" or doc.multi_currency
            or doc.get("custom_operational_payment_request") or doc.get("custom_gl_source_expense_entry")
            or not doc.cheque_no or not str(doc.cheque_no).strip() or not doc.cheque_date):
        frappe.throw("Invalid approved loan funding journal or missing payment confirmation reference.")
    if getdate(doc.cheque_date) != getdate(doc.posting_date):
        frappe.throw("Payment reference date and posting date must match.")
    if len(doc.accounts) != 2:
        frappe.throw("Funding journal must have exactly two lines.")
    actual = {}
    for r in doc.accounts:
        if (r.account in actual or r.party or r.party_type or r.reference_type or r.reference_name
                or r.get("account_currency") not in (None, "", "ZMW")
                or amount(r.exchange_rate or 1) != 1):
            frappe.throw("Unexpected funding journal allocation or currency.")
        if amount(r.debit) != amount(r.debit_in_account_currency) or amount(r.credit) != amount(r.credit_in_account_currency):
            frappe.throw("Funding journal account and base amounts disagree.")
        actual[r.account] = (amount(r.debit), amount(r.credit))
    if actual != {r.account: (r.debit, r.credit) for r in targets[2:]}:
        frappe.throw("Funding journal does not match the sanctioned loan and payment mapping.")


@frappe.whitelist(methods=["POST"])
def prepare_funding(loan_name, mode_of_payment, payment_reference, payment_date):
    """Create one draft funding JE; regular executive workflow is still required."""
    require_finance()
    s = require_config()
    lock_loan(loan_name)
    loan, app = loan_and_application(loan_name)
    loan.check_permission("read")
    app.check_permission("read")
    if not frappe.has_permission("Journal Entry", "create"):
        deny("Journal Entry create permission required.")
    if not payment_date or not isinstance(payment_reference, str) or not payment_reference.strip():
        frappe.throw("Confirmed payment reference required.")
    date = getdate(payment_date)
    if date > getdate() or date < getdate(loan.posting_date):
        frappe.throw("Payment date must be between loan sanction and today.")
    reject_duplicate_reference(mode_of_payment, payment_reference.strip())
    if existing_funding(loan_name, current=True):
        frappe.throw("An active funding journal already exists for this loan.")
    moves = expected(loan, mode_of_payment, s)
    je = frappe.get_doc({"doctype": "Journal Entry", "company": FUNDER,
        "voucher_type": "Journal Entry", "posting_date": date, "cheque_date": date,
        "cheque_no": payment_reference.strip(), "mode_of_payment": mode_of_payment,
        "user_remark": "Cross-company employee advance funding: " + loan.name,
        JE_LOAN: loan.name, JE_DUE_TO: s.due_to_account,
        "accounts": [{"account": r.account, "debit_in_account_currency": float(r.debit),
                      "credit_in_account_currency": float(r.credit)} for r in moves[2:]]})
    token = _SCOPE.set(("prepare", loan.name))
    try:
        je.insert()
    finally:
        _SCOPE.reset(token)
    return je.name


def guard_journal(doc, method=None):
    old = doc.get_doc_before_save()
    linked = doc.get(JE_LOAN)
    if old and old.get(JE_LOAN) and (linked != old.get(JE_LOAN)
                                    or doc.get(JE_DUE_TO) != old.get(JE_DUE_TO)):
        deny("Managed funding source and liability mapping are immutable.")
    if not linked:
        if doc.get(JE_DUE_TO):
            deny("Managed funding liability mapping requires a linked loan.")
        return
    if doc.is_new() and _SCOPE.get() != ("prepare", linked):
        deny("Use the authorised Prepare OFL Funding action.")
    if not old and not doc.is_new():
        old = frappe.get_doc("Journal Entry", doc.name)
    if old and not old.get(JE_LOAN):
        deny("Existing journals cannot be converted into loan funding.")
    s = require_config()
    lock_loan(linked)
    loan, app = loan_and_application(linked)
    reject_duplicate_reference(doc.mode_of_payment, doc.cheque_no, doc.name)
    if doc.get(JE_DUE_TO) != s.due_to_account or existing_funding(linked, doc.name, current=True):
        frappe.throw("Funding configuration changed or duplicate funding exists.")
    moves = expected(loan, doc.mode_of_payment, s)
    require_matching_rows(doc, moves)
    if cint(doc.docstatus) == 1:
        require_executive(doc)


def verify_gl(voucher_type, voucher, targets):
    rows = frappe.get_all("GL Entry", filters={"voucher_type": voucher_type,
        "voucher_no": voucher, "is_cancelled": 0}, fields=["company", "account", "debit", "credit"])
    actual = {}
    for r in rows:
        k = (r.company, r.account)
        d, c = actual.get(k, (Decimal(0), Decimal(0)))
        actual[k] = (d + amount(r.debit), c + amount(r.credit))
    target = {(r.company, r.account): (r.debit, r.credit) for r in targets}
    if actual != target:
        frappe.throw("GL reconciliation failed; both vouchers must roll back.")


def on_funding_submit(doc, method=None):
    if not doc.get(JE_LOAN):
        return
    require_executive(doc)
    if doc.workflow_state != "Approved" or doc.get("custom_gl_approved_by") != frappe.session.user:
        deny("Funding journal must be approved and stamped by the existing executive workflow.")
    s = require_config()
    lock_loan(doc.get(JE_LOAN))
    loan, app = loan_and_application(doc.get(JE_LOAN))
    moves = expected(loan, doc.mode_of_payment, s)
    require_matching_rows(doc, moves)
    verify_gl("Journal Entry", doc.name, moves[2:])
    if frappe.db.exists("Loan Disbursement", {LD_JE: doc.name, "docstatus": ["<", 2]}):
        frappe.throw("Funding journal already has a loan disbursement.")
    ld = frappe.get_doc({"doctype": "Loan Disbursement", "against_loan": loan.name,
        "company": OWNER, "applicant_type": "Employee", "applicant": loan.applicant,
        # Native Lending fetches this field from the Loan. Legacy loans have
        # no native product link; the exact approved custom product was
        # validated above. Keep the optional native link faithful to its source.
        "loan_product": loan.get("loan_product"), "is_term_loan": loan.is_term_loan,
        "posting_date": doc.posting_date, "disbursement_date": doc.posting_date,
        "loan_account": loan.loan_account, "disbursement_account": s.due_to_account,
        "custom_mode_of_payment": doc.mode_of_payment, "reference_number": doc.cheque_no,
        "reference_date": doc.cheque_date, "disbursed_amount": loan.loan_amount,
        "cost_center": loan.cost_center, LD_JE: doc.name})
    token = _SCOPE.set(("post", doc.name, loan.name))
    try:
        # Scoped delegation from an independently approved finance document;
        # no role or persistent user permission changes.
        ld.insert(ignore_permissions=True)
        ld.flags.ignore_permissions = True
        ld.submit()
        verify_gl("Loan Disbursement", ld.name, moves[:2])
        updated = frappe.get_doc("Loan", loan.name)
        if updated.status != "Disbursed" or amount(updated.disbursed_amount) != amount(loan.loan_amount):
            frappe.throw("Native loan balance was not updated; both vouchers must roll back.")
        frappe.db.set_value("Loan Application", app.name,
            {"custom_disbursement_reference": ld.name, "custom_payment_status": "Disbursed"})
    finally:
        _SCOPE.reset(token)


def guard_disbursement(doc, method=None):
    old = doc.get_doc_before_save()
    linked = doc.get(LD_JE)
    if old and old.get(LD_JE) and old.get(LD_JE) != linked:
        deny("Managed funding journal is immutable.")
    if linked:
        if _SCOPE.get() != ("post", linked, doc.against_loan):
            deny("Managed disbursement can only be generated by approved funding journal.")
        s = require_config()
        journal = frappe.get_doc("Journal Entry", linked)
        loan, app = loan_and_application(doc.against_loan)
        if (journal.docstatus != 1 or journal.workflow_state != "Approved"
                or journal.get(JE_LOAN) != loan.name or journal.get(JE_DUE_TO) != s.due_to_account
                or doc.company != OWNER or doc.applicant != loan.applicant
                or doc.applicant_type != "Employee"
                or (doc.get("loan_product") or "") != (loan.get("loan_product") or "")
                or doc.loan_account != loan.loan_account or doc.disbursement_account != s.due_to_account
                or doc.get("bank_account") or doc.get("mode_of_payment") or doc.get("withhold_security_deposit")
                or doc.get("loan_disbursement_charges") or doc.get("loan_partner")
                or amount(doc.disbursed_amount) != amount(loan.loan_amount)
                or doc.custom_mode_of_payment != journal.mode_of_payment
                or getdate(doc.disbursement_date) != getdate(journal.posting_date)):
            deny("Managed loan disbursement parameters differ from the approved journal.")
        return
    # Only enabled OCL employee salary advances are routed to OFL. Legacy
    # submitted loan disbursements remain untouched.
    if not doc.against_loan:
        return
    # Enforce the route even if the central policy temporarily stops posting.
    active = configured_settings()
    has_link = frappe.get_meta("Journal Entry").has_field(JE_LOAN)
    if not active and not has_link:
        return
    loan = frappe.db.get_value("Loan", doc.against_loan,
        ["company", "applicant_type", "repay_from_salary"], as_dict=True)
    if not loan or loan.company != OWNER or loan.applicant_type != "Employee" or not loan.repay_from_salary:
        return
    if active:
        deny("Use the OFL-funded payment journal for OCL employee salary advances.")
    # Pausing new funding must not let a pending or submitted managed journal
    # be bypassed by a direct native disbursement. Use the same loan lock and
    # current read as managed funding to avoid stale transaction snapshots.
    if has_link:
        lock_loan(doc.against_loan)
        if existing_funding(doc.against_loan, current=True):
            deny("An active managed funding journal exists for this loan.")


def protect_managed_journal(doc, method=None):
    old = doc.get_doc_before_save()
    if doc.get(JE_LOAN) or (old and old.get(JE_LOAN)):
        if method == "on_trash" and cint(doc.docstatus) == 0:
            require_finance()
            return
        deny("Managed funding journal cannot be changed or removed through this action.")


def direct_update_guard(doc, method=None):
    field = JE_LOAN if doc.doctype == "Journal Entry" else LD_JE
    if not doc.meta.has_field(field) or not doc.name or doc.is_new():
        return
    if doc.doctype == "Journal Entry":
        protected = (JE_LOAN, JE_DUE_TO, "company", "mode_of_payment", "cheque_no",
                     "cheque_date", "posting_date", "docstatus", "workflow_state")
    else:
        protected = (LD_JE, "company", "against_loan", "applicant", "applicant_type",
                     "loan_product", "loan_account", "disbursement_account", "disbursed_amount", "docstatus")
    stored = frappe.db.get_value(doc.doctype, doc.name, list(protected), as_dict=True) or {}
    if not (stored.get(field) or doc.get(field)):
        return
    scope = _SCOPE.get()
    if doc.doctype == "Loan Disbursement" and scope in (
            ("post", doc.get(LD_JE), doc.against_loan),
            ("cancel", doc.get(LD_JE), doc.against_loan)):
        return
    if any(str(doc.get(k) or "") != str(stored.get(k) or "") for k in protected):
        deny("Managed loan funding cannot be modified by direct field updates.")


def protect_managed_ld(doc, method=None):
    old = doc.get_doc_before_save()
    link = doc.get(LD_JE) or (old and old.get(LD_JE))
    if link and _SCOPE.get() != ("cancel", link, doc.against_loan):
        deny("Use coordinated cancellation of the approved funding journal.")


def before_funding_cancel(doc, method=None):
    if not doc.get(JE_LOAN):
        return
    require_funding_cancellation(doc)
    lock_loan(doc.get(JE_LOAN))
    if frappe.db.exists("Loan Repayment", {"against_loan": doc.get(JE_LOAN), "docstatus": 1}):
        frappe.throw("A repayment exists; coordinated Finance reversal is required.")
    rows = frappe.get_all("Loan Disbursement", filters={LD_JE: doc.name, "docstatus": 1}, pluck="name")
    if len(rows) != 1:
        frappe.throw("Exactly one submitted managed disbursement required for reversal.")
    ld = frappe.get_doc("Loan Disbursement", rows[0])
    if ld.against_loan != doc.get(JE_LOAN):
        deny("Managed loan link does not match funding journal.")
    token = _SCOPE.set(("cancel", doc.name, ld.against_loan))
    try:
        ld.flags.ignore_permissions = True
        ld.cancel()
        loan = frappe.get_doc("Loan", ld.against_loan)
        if amount(loan.disbursed_amount) or loan.status != "Sanctioned":
            frappe.throw("Loan reversal failed; funding cancellation rolled back.")
        frappe.db.set_value("Loan Application", loan.loan_application,
            {"custom_disbursement_reference": None, "custom_payment_status": "Ready for Payment"})
    finally:
        _SCOPE.reset(token)

def after_funding_cancel(doc, method=None):
    if not doc.get(JE_LOAN):
        return
    if frappe.db.exists("GL Entry", {"voucher_type": "Journal Entry", "voucher_no": doc.name, "is_cancelled": 0}):
        frappe.throw("Active funding GL remains after cancellation.")
    linked = frappe.get_all("Loan Disbursement", filters={LD_JE: doc.name}, fields=["name", "docstatus"])
    if len(linked) != 1 or linked[0].docstatus != 2:
        frappe.throw("Managed disbursement was not reversed.")
    if frappe.db.exists("GL Entry", {"voucher_type": "Loan Disbursement", "voucher_no": linked[0].name, "is_cancelled": 0}):
        frappe.throw("Active disbursement GL remains after cancellation.")
