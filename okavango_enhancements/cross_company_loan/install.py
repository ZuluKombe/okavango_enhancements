"""Schema install, no payment mode changes or automatic activation."""
import frappe
from frappe.utils import cint
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from .controls import MARKER, RESOLVER_PREFIX, RESOLVER, SETTINGS, SITE, supported_site, configured_settings

FIELDS = {
    "Journal Entry": [
        dict(fieldname="custom_cross_company_loan", label="Cross-company Employee Loan",
             fieldtype="Link", options="Loan", insert_after="mode_of_payment", read_only=1, no_copy=1),
        dict(fieldname="custom_cross_company_due_to", label="OCL Liability Ledger",
             fieldtype="Link", options="Account", insert_after="custom_cross_company_loan", read_only=1, no_copy=1),
    ],
    "Loan Disbursement": [
        dict(fieldname="custom_cross_company_funding_journal", label="OFL Funding Journal",
             fieldtype="Link", options="Journal Entry", insert_after="reference_number", read_only=1, no_copy=1),
    ],
}


def seed_fields():
    # Do not touch native payment mode mappings, loan product accounts or source scripts.
    if not frappe.db.exists("DocType", "Loan Disbursement"):
        return
    # Explicitly restore the standard settings DocType if model sync missed it.
    # Do not reload an existing DocType or reset its permissions/settings.
    if not frappe.db.exists("DocType", SETTINGS):
        frappe.reload_doc("okavango_enhancements", "doctype",
                          "cross_company_loan_settings", force=True)
        frappe.clear_cache(doctype=SETTINGS)
    if not frappe.db.exists("DocType", SETTINGS):
        frappe.throw("Cross Company Loan Settings did not install; migration must stop.")
    meta = frappe.get_meta(SETTINGS)
    if not meta.issingle or any(not meta.has_field(field) for field in
                               ("enabled", "authorized_site", "due_to_account", "due_from_account", "prepare_resolver")):
        frappe.throw("Cross Company Loan Settings schema is incomplete; migration must stop.")
    create_custom_fields(FIELDS, update=False)


def wrap_legacy_resolver(source):
    if source.startswith(MARKER + "\n"):
        if not source.startswith(RESOLVER_PREFIX):
            raise ValueError("Managed resolver wrapper is inconsistent. Review manually.")
        return source
    required = ('if doc.against_loan:', '"Mode of Payment Account"',
                'doc.disbursement_account', 'loan.company',
                '"custom_salary_advance_loan_product"')
    if not all(part in source for part in required):
        raise ValueError("Unexpected resolver version. Review manually before enabling.")
    return MARKER + '\nif not doc.get("custom_cross_company_funding_journal"):\n' + "".join(
        ("    " + line if line.strip() else line) for line in source.splitlines(keepends=True)
    )


@frappe.whitelist(methods=['POST'])
def prepare_resolver():
    if frappe.session.user != "Administrator" or not supported_site():
        frappe.throw("Administrator on an authorized site required.", frappe.PermissionError)
    if configured_settings():
        frappe.throw("Disable the feature before installing the resolver.")
    if frappe.local.site != SITE and (
            frappe.db.get_single_value(SETTINGS, "authorized_site") != frappe.local.site
            or cint(frappe.db.get_single_value(SETTINGS, "enabled")) == 1):
        frappe.throw("Save the actual site binding with funding disabled before preparing the resolver.")
    doc = frappe.get_doc("Server Script", RESOLVER)
    if doc.disabled or doc.reference_doctype != "Loan Disbursement" or doc.doctype_event != "Before Validate":
        frappe.throw("Unexpected resolver state; no change made.")
    source = wrap_legacy_resolver(doc.script)
    if source != doc.script:
        doc.script = source
        doc.save()
    return "Resolver prepared; configure both intercompany ledgers before enabling."
