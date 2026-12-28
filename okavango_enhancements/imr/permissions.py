import frappe
from . import service as s
from okavango_enhancements.item_replacement import permissions as replacement

READ_ALL = {s.APPROVER, s.STORES, s.FINANCE, s.CANCELLER}
COST_ROLES = {s.FINANCE, s.CANCELLER}


def cross_company_monitor(user):
    if not user or user in ("Guest", "Administrator"):
        return False
    if not {"System Manager", s.CONFIG, s.FINANCE}.issubset(set(frappe.get_roles(user))):
        return False
    if frappe.db.get_single_value("Internal Material Request Settings", "allow_cross_company_imr_monitoring") not in (1, "1", True):
        return False
    if not frappe.db.get_value("User", user, "enabled"):
        return False
    rows = frappe.get_all("Employee", filters={
        "user_id": user, "status": "Active"
    }, fields=["company", "department"], limit_page_length=2)
    return len(rows) == 1 and rows[0].company == "Okavango Catering Limited" and bool(rows[0].department)


def scope(user):
    if user == "Administrator":
        return "all"
    if cross_company_monitor(user):
        return "all"
    if not user or user == "Guest" or not s.employee_for(user, required=False):
        return "none"
    roles = set(frappe.get_roles(user))
    if roles & READ_ALL:
        return "all"
    return "own" if s.REQUESTER in roles else "none"


def query_conditions(user=None):
    user = user or frappe.session.user
    access = scope(user)
    base = "`tabInternal Material Request`.company = " + frappe.db.escape(s.COMPANY)
    return base if access == "all" else (
        base + " AND `tabInternal Material Request`.requested_by = " + frappe.db.escape(user)
        if access == "own" else "1=0")


def has_permission(doc, user=None, permission_type=None, **kwargs):
    user = user or frappe.session.user
    ptype = kwargs.get("ptype") or permission_type or "read"
    roles = set(frappe.get_roles(user))
    access = scope(user)
    if ptype in ("share", "delete", "amend", "import"):
        return False
    if doc.company and doc.company != s.COMPANY:
        return False
    if cross_company_monitor(user) and ptype not in ("read", "select", "print", "export", "report"):
        return False
    if doc.is_new() and ptype == "create":
        if user == "Administrator":
            return None if s.administrator_delegation_enabled() else False
        return None if access != "none" and s.REQUESTER in roles else False
    if access == "none" or (access == "own" and doc.requested_by != user):
        return False
    if ptype == "write":
        if doc.is_new():
            if user == "Administrator":
                return None if s.administrator_delegation_enabled() else False
            return None if s.REQUESTER in roles else False
        saved = frappe.db.get_value(s.IMR, doc.name, ["docstatus", "workflow_state", "requested_by", "created_by"], as_dict=True)
        if not saved:
            return False
        if saved.docstatus == 0 and saved.workflow_state == s.DRAFT:
            if user == "Administrator":
                return None if saved.created_by == user and s.administrator_delegation_enabled() else False
            return None if s.REQUESTER in roles and saved.requested_by == user else False
        if saved.docstatus == 0 and saved.workflow_state == s.PENDING:
            return None if s.APPROVER in roles and user not in (saved.requested_by, saved.created_by) else False
        if saved.docstatus == 1 and saved.workflow_state == s.APPROVED:
            return None if s.CANCELLER in roles else False
        return False
    if ptype == "submit":
        return None if s.APPROVER in roles and user not in (doc.requested_by, doc.created_by) else False
    if ptype == "cancel":
        return None if s.CANCELLER in roles else False
    if ptype == "export":
        return None if s.FINANCE in roles else False
    return None


def stock_query(user=None):
    user = user or frappe.session.user
    previous = replacement.stock_entry_query_conditions(user)
    if not frappe.get_meta("Stock Entry").has_field(s.REFERENCE):
        return previous
    if user == "Administrator":
        return previous
    table = "`tabStock Entry`"
    predicate = f"COALESCE({table}.{s.REFERENCE}, '') = ''"
    if scope(user) == "all" and set(frappe.get_roles(user)) & COST_ROLES:
        predicate = f"({predicate} OR ({table}.company={frappe.db.escape(s.COMPANY)} AND EXISTS (SELECT 1 FROM `tabInternal Material Request` r WHERE r.name={table}.{s.REFERENCE} AND r.stock_entry={table}.name AND r.company={table}.company)))"
    return f"({previous}) AND ({predicate})" if previous else predicate


def stock_permission(doc, user=None, permission_type=None, **kwargs):
    user = user or frappe.session.user
    previous = replacement.stock_entry_has_permission(doc, user, permission_type, **kwargs)
    if previous is False or not frappe.get_meta("Stock Entry").has_field(s.REFERENCE):
        return previous
    ref = doc.get(s.REFERENCE)
    if doc.name and not doc.is_new():
        ref = frappe.db.get_value("Stock Entry", doc.name, s.REFERENCE) or ref
    if not ref:
        return previous
    if user == "Administrator":
        return previous
    ptype = kwargs.get("ptype") or permission_type or "read"
    if ptype not in ("read", "select", "print") or scope(user) != "all" or not (set(frappe.get_roles(user)) & COST_ROLES):
        return False
    request = frappe.db.get_value(s.IMR, ref, ["company", "stock_entry"], as_dict=True)
    if not request or request.company != s.COMPANY or doc.company != s.COMPANY or request.stock_entry != doc.name:
        return False
    return previous


def protect_share(doc, method=None):
    if doc.share_doctype == s.IMR or (
        doc.share_doctype == "Stock Entry" and frappe.get_meta("Stock Entry").has_field(s.REFERENCE)
        and frappe.db.get_value("Stock Entry", doc.share_name, s.REFERENCE)
    ):
        s.deny("Internal Material Requests and their Stock Entries cannot be shared.")
