from frappe.model.document import Document
from okavango_enhancements.finance_gl_approval.desk_settings import validate_settings


class OkavangoGLApprovalSettings(Document):
    def validate(self):
        validate_settings(self)
