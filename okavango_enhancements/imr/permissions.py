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


def scope(user, company=None):
    if not user or user == "Guest":
        return "none"
    if user == "Administrator":
        return "all" if company is None or company in s.COMPANIES else "none"
    if (company is None or company == s.COMPANY) and cross_company_monitor(user):
        return "all"
    employee = s.employee_for(user, required=False)
    if not employee:
        return "none"
    roles = set(frappe.get_roles(user))
    if company is not None and company != employee.company:
        return "all" if any(s.ocl_group_role(user, role, company, employee)
                            for role in (s.APPROVER, s.CANCELLER)) else "none"
    if roles & READ_ALL:
        return "all"
    return "own" if s.REQUESTER in roles else "none"



def roles_for_company(user, company):
    """Never carry unrelated OFL roles into the designated OCL exception."""
    roles = set(frappe.get_roles(user))
    if company == s.OCL and user != "Administrator":
        employee = s.employee_for(user, required=False)
        if employee and employee.company == s.COMPANY:
            return {role for role in (s.APPROVER, s.CANCELLER)
                    if s.ocl_group_role(user, role, company, employee)}
    return roles


def report_company(user, requested=None, own=False):
    if not requested:
        employee = s.employee_for(user, required=False) if user != "Administrator" else None
        requested = (employee.company if employee and (own or not cross_company_monitor(user))
                     else s.COMPANY)
    if requested not in s.COMPANIES or scope(user, requested) == "none":
        s.deny("You are not authorised for this IMR company.")
    return requested


def query_conditions(user=None):
    user = user or frappe.session.user
    clauses = []
    for company in s.COMPANIES:
        access = scope(user, company)
        base = "`tabInternal Material Request`.company = " + frappe.db.escape(company)
        if access == "all":
            clauses.append(base)
        elif access == "own":
            clauses.append(base + " AND `tabInternal Material Request`.requested_by = " + frappe.db.escape(user))
    return "((" + ") OR (".join(clauses) + "))" if clauses else "1=0"


def has_permission(doc, user=None, permission_type=None, **kwargs):
    user = user or frappe.session.user
    ptype = kwargs.get("ptype") or permission_type or "read"
    roles = set(frappe.get_roles(user))
    if ptype in ("share", "delete", "amend", "import"):
        return False
    new = doc.is_new()
    saved = None
    if not new:
        saved = frappe.db.get_value(s.IMR, doc.name,
            ["company", "docstatus", "workflow_state", "requested_by", "created_by"], as_dict=True)
        if not saved or saved.company not in s.COMPANIES or doc.company != saved.company:
            return False
    employee = s.employee_for(user, required=False) if user != "Administrator" else None
    company = saved.company if saved else (doc.company or (employee.company if employee else s.COMPANY if user == "Administrator" else None))
    if company not in s.COMPANIES:
        return False
    access = scope(user, company)
    read_only = ptype in ("read", "select", "print", "export", "report")
    # The existing OCL manager exception grants monitoring of OFL, never OFL mutations.
    if not read_only and user != "Administrator":
        if not employee:
            return False
        if company != employee.company:
            # The exception never applies to creation or editing requester drafts.
            if new or not saved:
                return False
            if ptype == "submit" or (ptype == "write" and saved.docstatus == 0 and saved.workflow_state == s.PENDING):
                role = s.APPROVER
            elif ptype == "cancel" or (ptype == "write" and saved.docstatus == 1 and saved.workflow_state == s.APPROVED):
                role = s.CANCELLER
            else:
                return False
            if not s.ocl_group_role(user, role, company, employee):
                return False
        if company == s.OCL and not s.ocl_enabled() and (
            new or ptype == "submit" or (ptype == "write" and saved.docstatus == 0)
        ):
            return False
    if new and ptype in ("create", "write"):
        if user == "Administrator":
            return None if s.administrator_delegation_enabled(company, user) else False
        return None if access != "none" and s.REQUESTER in roles and employee else False
    if access == "none" or (access == "own" and (saved.requested_by if saved else doc.requested_by) != user):
        return False
    if ptype == "write":
        if not saved:
            return False
        if saved.docstatus == 0 and saved.workflow_state == s.DRAFT:
            if user == "Administrator":
                return None if saved.created_by == user and s.administrator_delegation_enabled(company, user) else False
            return None if s.REQUESTER in roles and saved.requested_by == user else False
        if saved.docstatus == 0 and saved.workflow_state == s.PENDING:
            if user == "Administrator" and not s.administrator_approval_enabled(company, user):
                return False
            return None if s.APPROVER in roles and user not in (saved.requested_by, saved.created_by) else False
        if saved.docstatus == 1 and saved.workflow_state == s.APPROVED:
            return None if s.CANCELLER in roles else False
        return False
    if ptype == "submit":
        if user == "Administrator" and not s.administrator_approval_enabled(company, user):
            return False
        return None if saved and s.APPROVER in roles and user not in (saved.requested_by, saved.created_by) else False
    if ptype == "cancel":
        return None if s.CANCELLER in roles else False
    if ptype == "export":
        return None if s.FINANCE in roles_for_company(user, company) else False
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
    companies = [c for c in s.COMPANIES if scope(user, c) == "all"]
    companies = [c for c in companies if roles_for_company(user, c) & COST_ROLES]
    if companies:
        allowed = ", ".join(frappe.db.escape(c) for c in companies)
        predicate = f"({predicate} OR ({table}.company IN ({allowed}) AND EXISTS (SELECT 1 FROM `tabInternal Material Request` r WHERE r.name={table}.{s.REFERENCE} AND r.stock_entry={table}.name AND r.company={table}.company)))"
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
    if ptype not in ("read", "select", "print") or scope(user, doc.company) != "all" or not (roles_for_company(user, doc.company) & COST_ROLES):
        return False
    request = frappe.db.get_value(s.IMR, ref, ["company", "stock_entry"], as_dict=True)
    if not request or request.company not in s.COMPANIES or doc.company != request.company or request.stock_entry != doc.name:
        return False
    return previous


def protect_share(doc, method=None):
    if doc.share_doctype == s.IMR or (
        doc.share_doctype == "Stock Entry" and frappe.get_meta("Stock Entry").has_field(s.REFERENCE)
        and frappe.db.get_value("Stock Entry", doc.share_name, s.REFERENCE)
    ):
        s.deny("Internal Material Requests and their Stock Entries cannot be shared.")
