import frappe
import erpnext

from frappe import _
from frappe.utils import cint, flt, today


def invoice_total(doc):
    return flt(
        doc.get("rounded_total")
        or doc.get("grand_total"),
        2
    )


def require(condition, message):
    if not condition:
        frappe.throw(_(message))


def validate_reconciliation(
    original,
    credit,
    replacement,
    account,
    company_currency
):

    documents = [original, credit, replacement]

    require(
        len({doc.name for doc in documents}) == 3,
        "Three distinct invoice references are required."
    )

    require(
        all(cint(doc.docstatus) == 1 for doc in documents),
        "All reconciliation invoices must be submitted."
    )

    require(
        not cint(original.is_return)
        and cint(credit.is_return)
        and not cint(replacement.is_return),
        "Invalid original, credit or replacement invoice."
    )

    require(
        credit.return_against == original.name,
        "Credit Note is not linked to the original invoice."
    )

    require(
        len({doc.company for doc in documents}) == 1,
        "Cross-company reconciliation is not permitted."
    )

    require(
        len({doc.customer for doc in documents}) == 1,
        "Customer references do not match."
    )

    require(
        len({doc.debit_to for doc in documents}) == 1,
        "Receivable accounts do not match."
    )

    require(
        company_currency == "ZMW"
        and all(
            doc.currency == company_currency
            for doc in documents
        ),
        "Foreign currency reconciliation requires review."
    )

    require(
        account.name == original.debit_to
        and account.company == original.company
        and account.account_currency == company_currency
        and account.account_type == "Receivable"
        and not cint(account.disabled)
        and not cint(account.is_group),
        "Invalid company receivable account."
    )

    require(
        not any(
            cint(doc.get("is_pos"))
            or doc.get("loyalty_program")
            or flt(doc.get("loyalty_points"))
            for doc in documents
        ),
        "POS or loyalty reconciliation requires review."
    )

    require(
        invoice_total(original) > 0
        and invoice_total(credit) < 0
        and invoice_total(replacement) > 0,
        "Invalid invoice values."
    )

    require(
        abs(flt(original.outstanding_amount)) < 0.005,
        "Original invoice is not fully settled."
    )

    credit_value = abs(invoice_total(credit))
    replacement_value = invoice_total(replacement)

    require(
        credit_value <= invoice_total(original),
        "Credit exceeds original invoice value."
    )

    require(
        abs(credit_value - replacement_value) < 0.005,
        "Unequal replacement values require Finance review."
    )

    require(
        abs(
            flt(credit.outstanding_amount)
            + credit_value
        ) < 0.005,
        "Credit has already been allocated or changed."
    )

    require(
        abs(
            flt(replacement.outstanding_amount)
            - replacement_value
        ) < 0.005,
        "Replacement outstanding balance has changed."
    )

    return credit_value


def build_journal(
    original,
    credit,
    replacement,
    account,
    company_currency,
    cost_center
):

    amount = validate_reconciliation(
        original,
        credit,
        replacement,
        account,
        company_currency
    )

    require(
        bool(cost_center),
        "Company cost centre is not configured."
    )

    journal = frappe.new_doc("Journal Entry")

    journal.company = original.company
    journal.posting_date = today()
    journal.voucher_type = "Credit Note"
    journal.multi_currency = 0

    journal.user_remark = (
        f"Item replacement reconciliation: "
        f"Original {original.name}; "
        f"Credit {credit.name}; "
        f"Replacement {replacement.name}"
    )

    common = {
        "account": account.name,
        "party_type": "Customer",
        "party": original.customer,
        "account_currency": company_currency,
        "exchange_rate": 1,
        "reference_type": "Sales Invoice",
        "cost_center": cost_center
    }

    journal.append("accounts", {
        **common,
        "reference_name": replacement.name,
        "credit_in_account_currency": amount
    })

    journal.append("accounts", {
        **common,
        "reference_name": credit.name,
        "debit_in_account_currency": amount
    })

    return journal


def prepare_reconciliation(
    original_name,
    credit_name,
    replacement_name
):

    # Internal preparation only.
    # Not exposed as a whitelisted API.
    # Does not insert, submit, approve or commit.

    user = frappe.session.user

    if (
        user in (None, "Guest", "Administrator")
        or "Okavango GL Preparer"
        not in frappe.get_roles(user)
    ):
        frappe.throw(
            _("An authorised Finance preparer is required."),
            frappe.PermissionError
        )

    original = frappe.get_doc(
        "Sales Invoice", original_name
    )

    credit = frappe.get_doc(
        "Sales Invoice", credit_name
    )

    replacement = frappe.get_doc(
        "Sales Invoice", replacement_name
    )

    for doc in [original, credit, replacement]:
        doc.check_permission("read")

    account = frappe.get_doc(
        "Account", original.debit_to
    )

    account.check_permission("read")

    currency = erpnext.get_company_currency(
        original.company
    )

    cost_center = erpnext.get_default_cost_center(
        original.company
    )

    journal = build_journal(
        original,
        credit,
        replacement,
        account,
        currency,
        cost_center
    )

    journal.check_permission("create")

    return journal
