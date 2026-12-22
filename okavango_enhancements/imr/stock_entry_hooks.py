import frappe
from . import service as s


def protect_generated_stock_entry(doc, method=None):
    if not doc.meta.has_field(s.REFERENCE):
        return
    fields = [s.REFERENCE, s.PURPOSE_FIELD, "company", "stock_entry_type", "purpose", "docstatus"]
    old = (frappe.db.get_value("Stock Entry", doc.name, fields, as_dict=True)
           if doc.name and not doc.is_new() else None) or {}
    reference = old.get(s.REFERENCE) or doc.get(s.REFERENCE)
    if not reference:
        if doc.get(s.PURPOSE_FIELD):
            s.deny("An IMR purpose cannot be assigned to an ordinary Stock Entry.")
        return
    if old.get(s.REFERENCE) and doc.get(s.REFERENCE) != old.get(s.REFERENCE):
        s.deny("The IMR reference cannot be removed or changed.")
    if doc.get("custom_okavango_replacement_request") or doc.get("custom_okavango_restoration_request"):
        s.deny("An IMR Stock Entry cannot also be a replacement transaction.")
    context = frappe.flags.get("imr_stock_context")
    if context and context[1] == reference and (context[0] is doc or
            (context[0].name and context[0].name == doc.name)):
        if method == "on_trash":
            s.deny("Generated Stock Entries cannot be deleted.")
        return
    # Native valuation reposting may db_set calculated totals. It must never change
    # the managed identity, purpose, company, or document status.
    if method == "before_change" and old and all(
            (doc.get(field) or "") == (old.get(field) or "") for field in fields):
        return
    s.deny("This Stock Entry is controlled by its Internal Material Request.")


def protect_direct_request_update(doc, method=None):
    # Dedicated fulfilment API writes audited operational fields under a request lock.
    # Generic Document.db_set is not an approval, cancellation, or fulfilment workflow.
    if doc.name and not doc.is_new():
        s.deny("Use the authorised Internal Material Request workflow and fulfilment actions.")
