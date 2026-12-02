import frappe
from frappe import _
from frappe.model.document import Document

from okavango_enhancements.operational_payment.controls import validate_payment_account


class OPRFinanceSettings(Document):
    def validate(self):
        field = frappe.get_meta("Operational Payment Request").get_field("payment_method")
        methods = {
            value.strip()
            for value in (field.options or "").splitlines()
            if value.strip()
        }
        configured = set()

        for row in self.payment_accounts:
            row.payment_method = (row.payment_method or "").strip()
            if row.payment_method not in methods:
                frappe.throw(_("Row {0}: Use a Requested Payment Method from the OPR form.").format(row.idx))

            key = (row.company, row.payment_method)
            if key in configured:
                frappe.throw(_("Row {0}: This company and payment method already have a ledger.").format(row.idx))

            validate_payment_account(row.account, row.company)
            configured.add(key)
