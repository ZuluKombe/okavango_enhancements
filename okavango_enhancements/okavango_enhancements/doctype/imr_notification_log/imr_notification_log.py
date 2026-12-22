import hashlib
from frappe.model.document import Document


class IMRNotificationLog(Document):
    def autoname(self):
        self.name = "IMR-NOTICE-" + hashlib.sha256(f"{self.request}|{self.event_key}".encode()).hexdigest()
