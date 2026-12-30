"""Transactionally queued messages; deduplicated per request and event."""
import hashlib

import frappe
from frappe.utils import cint, now_datetime, get_datetime, escape_html
from . import service as s

LOG = "IMR Notification Log"


def users_with_role(role, company):
    candidates = frappe.get_all("Has Role", filters={"role":role,"parenttype":"User"}, pluck="parent")
    return {user for user in candidates
            if (employee := s.employee_for(user, required=False))
            and (employee.company == company or s.ocl_group_role(user, role, company, employee))}


def notify(doc, event, event_key=None):
    settings = frappe.get_single(s.SETTINGS)
    if not cint(settings.notifications_enabled):
        return
    roles = {
        "pending": (s.APPROVER,), "approval_reminder": (s.APPROVER,),
        "approved": (s.STORES,), "rejected": (), "issue_reminder": (s.STORES,),
        "cancelled": (s.STORES, s.FINANCE), "issued": (), "receipt_reminder": (),
        "issue_escalation": (), "day_end": ()
    }
    users = set()
    for role in roles[event]:
        users.update(users_with_role(role, doc.company))
    if event in ("approved","rejected","issued","cancelled","receipt_reminder"):
        users.add(doc.requested_by)
    if event in ("pending","approval_reminder"):
        users.discard(doc.requested_by)
    operations = settings.ocl_operations_escalation_user if doc.company == s.OCL else settings.operations_escalation_user
    executive = settings.ocl_coo_escalation_user if doc.company == s.OCL else settings.coo_escalation_user
    if event in ("issue_escalation","day_end") and operations:
        users.add(operations)
    if event == "day_end" and executive:
        users.add(executive)
    # Native Workflow sends the first approval alert when enabled; avoid duplicate.
    if event == "pending" and frappe.db.get_value("Workflow",
            {"document_type":s.IMR,"is_active":1},"send_email_alert"):
        return
    recipients = sorted({
        frappe.db.get_value("User", user, "email")
        for user in users if (employee := s.employee_for(user, required=False))
        and (employee.company == doc.company or (
            event in ("pending", "approval_reminder", "issue_escalation", "day_end")
            and s.ocl_group_role(user, s.APPROVER, doc.company, employee)))
    } - {None, ""})
    if not recipients:
        return
    key = event_key or event
    name = "IMR-NOTICE-" + hashlib.sha256(f"{doc.name}|{key}".encode()).hexdigest()
    if frappe.db.exists(LOG, name):
        return
    titles = {
      "pending":"Approval required","approval_reminder":"Approval overdue",
      "approved":"Approved items ready for issue","rejected":"Request rejected",
      "issue_reminder":"Physical issue outstanding","issued":"Items issued",
      "receipt_reminder":"Receipt acknowledgement outstanding",
      "issue_escalation":"Physical issue escalated","day_end":"End-of-day fulfilment exception",
      "cancelled":"Request cancelled"
    }
    title = titles[event]
    e = escape_html
    details = "<br>".join(f"{e(row.item_name or row.item_code)}: {e(str(row.qty))} {e(row.uom)}" for row in doc.items)
    message = (f"<p>{e(title)}</p><p>Request: {e(doc.name)}<br>Requester: {e(doc.employee_name or '')}"
        f"<br>Department: {e(doc.department)}<br>Purpose: {e(doc.request_purpose)}"
        f"<br>Beneficiary: {e(doc.beneficiary)}<br>Required date: {e(str(doc.required_date))}</p>"
        f"<p>{details}</p><p>Justification: {e(doc.justification)}</p>"
        f'<p><a href="{e(frappe.utils.get_url_to_form(s.IMR,doc.name))}">Open request in ERPNext</a></p>')
    if event in ("approved","issue_reminder"):
        message += "<p>Release the allocated items and batches. Confirm physical issue. Do not create another Stock Entry.</p>"
    # Insert log and delayed Email Queue in the same transaction as the state
    # transition. Neither is visible to the email worker before commit.
    frappe.get_doc(dict(doctype=LOG,request=doc.name,event_key=key,queued_on=now_datetime())).insert(ignore_permissions=True)
    frappe.sendmail(recipients=recipients,subject=f"{doc.name} – {title}",message=message,
                    reference_doctype=s.IMR,reference_name=doc.name,delayed=True,now=False)


def reminders():
    settings = frappe.get_single(s.SETTINGS)
    if not cint(settings.notifications_enabled):
        return
    current = now_datetime()
    candidates = frappe.get_all(s.IMR, filters={"company":["in",s.COMPANIES],"workflow_state":["in",[s.PENDING,s.APPROVED]]},
        pluck="name",limit_page_length=0)
    for name in candidates:
        s.lock_request(name)
        doc = frappe.get_doc(s.IMR,name,for_update=True)
        if doc.workflow_state == s.PENDING and doc.pending_on:
            if (current-get_datetime(doc.pending_on)).total_seconds() >= 3600*cint(settings.approval_reminder_hours):
                notify(doc,"approval_reminder")
        elif doc.workflow_state == s.APPROVED:
            if doc.fulfilment_status == "Awaiting Physical Issue" and doc.stock_posted_on:
                seconds = (current-get_datetime(doc.stock_posted_on)).total_seconds()
                if seconds >= 60*cint(settings.issue_reminder_minutes):
                    notify(doc,"issue_reminder")
                if seconds >= 7200:
                    notify(doc,"issue_escalation")
                if current.hour >= 17:
                    notify(doc,"day_end",f"day_end:{current.date().isoformat()}")
            elif doc.fulfilment_status == "Issued" and doc.issued_on:
                if (current-get_datetime(doc.issued_on)).total_seconds() >= 14400:
                    notify(doc,"receipt_reminder")
                if current.hour >= 17:
                    notify(doc,"day_end",f"day_end:{current.date().isoformat()}")
