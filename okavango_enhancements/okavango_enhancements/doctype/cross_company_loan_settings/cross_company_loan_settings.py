from frappe.model.document import Document

from okavango_enhancements.cross_company_loan.controls import validate_settings


class CrossCompanyLoanSettings(Document):
    def validate(self):
        validate_settings(self)
