"""IMR stock posting. No explicit commits and no direct ledger writes."""
from collections import defaultdict
from contextlib import contextmanager
import math

import frappe
from frappe.utils import cint, flt, getdate, nowdate, nowtime

IMR = "Internal Material Request"
SETTINGS = "Internal Material Request Settings"
MAPPING = "Internal Material Request Account Mapping"
PURPOSE_MASTER = "IMR Request Purpose"
COMPANY = "Okavango Foods Limited"
OCL = "Okavango Catering Limited"
COMPANIES = (COMPANY, OCL)
STOCK_ENTRY_TYPE = "Gifts and Donations"
REFERENCE = "custom_internal_material_request"
PURPOSE_FIELD = "custom_internal_request_purpose"
DRAFT, PENDING, APPROVED, REJECTED, CANCELLED = (
    "Draft", "Pending Approval", "Approved – Stock Posted", "Rejected", "Cancelled"
)
PURPOSES = (
    "Visitors & Meetings", "Staff Meetings", "Gifts", "Donations",
    "Product Sampling", "Staff Welfare", "Other Internal Consumption"
)
REQUESTER, APPROVER, STORES, FINANCE, CANCELLER, CONFIG = (
    "IMR Requester", "IMR Approver", "IMR Stores Officer",
    "IMR Finance Reviewer", "IMR Canceller", "IMR Configuration Manager"
)
ROLES = (REQUESTER, APPROVER, STORES, FINANCE, CANCELLER, CONFIG)
TOLERANCE = 1e-8
OCL_GROUP_APPROVER_FIELDS = (
    "ocl_ceo_approver", "ocl_coo_approver", "ocl_operations_approver"
)


def deny(message):
    frappe.throw(message, frappe.PermissionError)


def ocl_enabled():
    return bool(cint(frappe.db.get_single_value(SETTINGS, "enable_ocl_imr")))


def require_company(company):
    if company not in COMPANIES:
        deny("Invalid IMR company.")
    return company


def require_ocl_activation(company):
    require_company(company)
    if company == OCL and not ocl_enabled():
        deny("OCL Internal Material Requests are not enabled.")


def employee_for(user, required=True):
    rows = frappe.get_all("Employee", filters={
        "user_id": user, "company": ["in", COMPANIES], "status": "Active"
    }, fields=["name", "employee_name", "department", "company"], limit_page_length=2)
    if (not user or user == "Guest" or not cint(frappe.db.get_value("User", user, "enabled"))
        or len(rows) != 1 or not rows[0].department or rows[0].company not in COMPANIES
        or (rows[0].company == OCL and
            frappe.db.get_value("Department", rows[0].department, "company") != OCL)):
        if required:
            deny("A single active OFL or OCL Employee with a valid department and enabled user is required.")
        return None
    return rows[0]


def ocl_group_approvers():
    """Administrator-controlled allowlist; no implicit grant from executive titles."""
    if not cint(frappe.db.get_single_value(SETTINGS, "enable_ocl_group_approval")):
        return set()
    return {frappe.db.get_single_value(SETTINGS, field)
            for field in OCL_GROUP_APPROVER_FIELDS} - {None, "", "Guest", "Administrator"}


def ocl_group_role(user, role, company, employee=None):
    """Only existing approval/cancellation roles cross OFL -> OCL."""
    if company != OCL or role not in (APPROVER, CANCELLER) or not user:
        return False
    if user not in ocl_group_approvers() or role not in frappe.get_roles(user):
        return False
    record = employee or employee_for(user, required=False)
    return bool(record and record.company == COMPANY
                and frappe.db.get_value("Department", record.department, "company") == COMPANY)


def require_role(role, employee=True, company=None, activation=True):
    user = frappe.session.user
    if user in ("Guest", None) or role not in frappe.get_roles(user):
        deny(f"You require the {role} role.")
    if employee and user == "Administrator" and role == APPROVER and company is not None:
        if not administrator_approval_enabled(company):
            deny("Administrator IMR approval is not enabled for this company.")
        # The built-in Administrator has no Employee; approved_by records the real actor.
        return None
    if employee:
        record = employee_for(user)
        if company is not None and record.company != company and not ocl_group_role(
                user, role, company, employee=record):
            deny("Your employee company does not match this request.")
        if activation:
            require_ocl_activation(company or record.company)
        return record
    if not cint(frappe.db.get_value("User", user, "enabled")):
        deny("An enabled user is required.")


def administrator_enabled(user=None):
    user = frappe.session.user if user is None else user
    return user == "Administrator" and bool(cint(frappe.db.get_value("User", user, "enabled")))


def administrator_delegation_enabled(company=None, user=None):
    if not administrator_enabled(user):
        return False
    if company is None:
        return (administrator_delegation_enabled(COMPANY, user)
                or administrator_delegation_enabled(OCL, user))
    if company == COMPANY:
        return bool(cint(frappe.db.get_single_value(SETTINGS, "allow_administrator_request_creation")))
    if company == OCL:
        return bool(cint(frappe.db.get_single_value(SETTINGS, "allow_administrator_ocl_request_creation"))) and ocl_enabled()
    return False


def administrator_approval_enabled(company, user=None):
    return (company in COMPANIES and administrator_enabled(user)
            and bool(cint(frappe.db.get_single_value(SETTINGS, "allow_administrator_approval")))
            and (company != OCL or ocl_enabled()))


def require_administrator_delegation(company=None):
    if not administrator_delegation_enabled(company):
        deny("Administrator delegated IMR creation is not enabled for this company.")


def delegated_employee(employee_name):
    """Select the real, enabled requester; never manufacture an Employee."""
    require_administrator_delegation()
    if not employee_name or not isinstance(employee_name, str):
        frappe.throw("Select the OFL or OCL employee on whose behalf you are requesting.")
    user = frappe.db.get_value("Employee", employee_name, "user_id")
    if not user or user in ("Administrator", "Guest"):
        deny("The selected employee must have a valid linked user.")
    employee = employee_for(user)
    require_administrator_delegation(employee.company)
    if (employee.name != employee_name or REQUESTER not in frappe.get_roles(user)):
        deny("The selected employee must be an active IMR Requester.")
    if frappe.db.get_value("Department", employee.department, "company") != employee.company:
        deny("The selected employee must belong to a department in their company.")
    return employee, user


def draft_requester(employee_name, requested_by=None, created_by=None):
    """Resolve the actor on a draft without changing approval/stock role checks."""
    if frappe.session.user == "Administrator":
        if requested_by is not None and created_by != "Administrator":
            deny("Administrator may edit only drafts created through delegation.")
        employee, user = delegated_employee(employee_name)
        if requested_by is not None and user != requested_by:
            deny("The selected requester has changed.")
        return employee, user
    employee = require_role(REQUESTER)
    return employee, frappe.session.user


def lock_request(name):
    rows = frappe.db.sql(
        "SELECT name, docstatus, workflow_state, modified FROM `tabInternal Material Request` "
        "WHERE name=%s FOR UPDATE", (name,), as_dict=True)
    if not rows:
        frappe.throw("Internal Material Request not found.")
    return rows[0]


def numeric(value, label):
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        frappe.throw(f"Invalid {label}.")
    if not math.isfinite(number) or number <= 0:
        frappe.throw(f"{label} must be a finite positive quantity.")
    return number


def eligible_item(code, user=None):
    if not code:
        frappe.throw("Select an Item.")
    item = frappe.get_doc("Item", code)
    if cint(item.disabled) or not cint(item.is_stock_item):
        frappe.throw(f"{code} is disabled or is not a stock item.")
    if user and not any(frappe.has_permission("Item", p, item, user=user)
                        for p in ("select", "read")):
        deny("You are not authorised to select this item.")
    return item


def item_data(code, uom, qty, user=None, company=COMPANY):
    require_company(company)
    item = eligible_item(code, user)
    qty = numeric(qty, "Quantity")
    if uom == item.stock_uom:
        factor = 1.0
    else:
        matches = [r for r in item.uoms if r.uom == uom]
        if len(matches) != 1:
            frappe.throw(f"Invalid or ambiguous UOM {uom} for {code}.")
        factor = numeric(matches[0].conversion_factor, "UOM conversion factor")
    defaults = [r for r in item.item_defaults if r.company == company]
    if len(defaults) != 1 or not defaults[0].default_warehouse:
        frappe.throw(f"Configure exactly one company default warehouse for {code} in {company}.")
    warehouse = frappe.get_doc("Warehouse", defaults[0].default_warehouse)
    if warehouse.company != company or cint(warehouse.is_group) or cint(warehouse.disabled):
        frappe.throw(f"Invalid source warehouse for {code}.")
    raw_stock_qty = numeric(qty * factor, "Stock quantity")
    stock_qty = flt(raw_stock_qty, 9)
    if not stock_qty or abs(stock_qty - raw_stock_qty) > TOLERANCE:
        frappe.throw(f"Stock quantity for {code} exceeds supported precision.")
    for unit, quantity in ((uom, qty), (item.stock_uom, stock_qty)):
        if cint(frappe.db.get_value("UOM", unit, "must_be_whole_number")) and abs(quantity-round(quantity)) > TOLERANCE:
            frappe.throw(f"{unit} requires whole number quantities for {code}.")
    if abs(flt(factor, 9)-factor) > TOLERANCE or flt(factor, 9) <= 0:
        frappe.throw(f"UOM conversion for {code} exceeds supported precision.")
    return frappe._dict(item_code=code, item_name=item.item_name,
        description=item.description or item.item_name, qty=qty, uom=uom,
        stock_uom=item.stock_uom, conversion_factor=factor, stock_qty=stock_qty,
        warehouse=warehouse.name, has_batch_no=cint(item.has_batch_no),
        has_serial_no=cint(item.has_serial_no), allow_negative_stock=cint(item.get("allow_negative_stock")))


def prohibited_accounts():
    return {r.account for r in frappe.get_single(SETTINGS).prohibited_accounts if r.account}


def validate_account(expense_account, cost_center, require_config=False, company=COMPANY):
    require_company(company)
    account = frappe.get_doc("Account", expense_account)
    if (account.company != company or cint(account.is_group) or account.root_type != "Expense"
        or cint(account.get("disabled")) or account.account_type == "Stock Adjustment"):
        frappe.throw("The configured expense account is invalid.")
    prohibited = prohibited_accounts()
    if require_config and (not prohibited or (company == OCL and not any(
            frappe.db.get_value("Account", name, "company") == OCL for name in prohibited))):
        frappe.throw("Finance must configure prohibited accounts before posting.")
    if expense_account in prohibited or any(word in account.name.lower() for word in
            ("suspense", "stock adjustment", "stock reconciliation", "reconciliation")):
        frappe.throw("This expense account is prohibited for internal consumption.")
    cc = frappe.get_doc("Cost Center", cost_center)
    if cc.company != company or cint(cc.is_group) or cint(cc.get("disabled")):
        frappe.throw("The configured cost centre is invalid.")

def validate_request_purpose(purpose, require_enabled=True):
    if not purpose:
        frappe.throw("Request Purpose is required.")

    record = frappe.db.get_value(
        PURPOSE_MASTER,
        purpose,
        ["name", "enabled"],
        as_dict=True
    )

    if not record:
        frappe.throw("Invalid IMR Request Purpose.")

    if require_enabled and not cint(record.enabled):
        frappe.throw(
            f"Request Purpose '{purpose}' is disabled."
        )

    return record



def account_mapping(purpose, department, company=COMPANY):
    require_company(company)
    if company == OCL and frappe.db.get_value("Department", department, "company") != OCL:
        deny("Department must belong to OCL.")
    validate_request_purpose(purpose)

    rows = frappe.get_all(
        MAPPING,
        filters={
            "company": company,
            "request_purpose": purpose,
            "department": department,
            "enabled": 1
        },
        fields=["expense_account", "cost_center"],
        limit_page_length=2
    )

    if len(rows) != 1:
        frappe.throw(
            f"Exactly one enabled IMR account mapping is required "
            f"for {purpose} / {department}. "
            "Contact the IMR Configuration Manager."
        )

    mapping = rows[0]

    validate_account(
        mapping.expense_account,
        mapping.cost_center,
        require_config=True, company=company
    )

    return mapping



def validate_stock(lines):
    required = defaultdict(float)
    for r in lines:
        if r.allow_negative_stock:
            frappe.throw(f"Negative stock is enabled for {r.item_code}. IMR posting is blocked.")
        required[(r.item_code, r.warehouse)] += r.stock_qty
    for (item, warehouse), qty in sorted(required.items()):
        # Native Stock Entry is the final availability/locking authority.
        actual = flt(frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty"))
        if actual + TOLERANCE < qty:
            frappe.throw(f"Insufficient stock for {item}. Required {qty:g}; available {actual:g}.")


def validate_batch_settings(lines):
    if not any(r.has_batch_no or r.has_serial_no for r in lines):
        return
    settings = frappe.get_single("Stock Settings")
    if not cint(settings.get("auto_create_serial_and_batch_bundle_for_outward")):
        frappe.throw("Enable native automatic outward Serial and Batch Bundles before tracked IMR posting.")
    if cint(settings.get("allow_negative_stock_for_batch")):
        frappe.throw("Negative batch stock is enabled. Tracked IMR posting is blocked.")


def validate_posted(entry, lines, mapping, company=COMPANY):
    require_company(company)
    if len(entry.items) != len(lines) or entry.purpose != "Material Issue" or entry.company != company:
        frappe.throw("Stock Entry changed during native validation.")
    for detail, line in zip(entry.items, lines):
        if (detail.item_code != line.item_code or detail.s_warehouse != line.warehouse or detail.t_warehouse
            or abs(flt(detail.transfer_qty)-line.stock_qty) > TOLERANCE
            or detail.expense_account != mapping.expense_account or detail.cost_center != mapping.cost_center):
            frappe.throw("Posted stock movement or accounting does not match the approved request.")
        if not (line.has_batch_no or line.has_serial_no):
            continue
        if not detail.serial_and_batch_bundle:
            frappe.throw(f"Missing outward bundle for {line.item_code}.")
        bundle = frappe.get_doc("Serial and Batch Bundle", detail.serial_and_batch_bundle)
        if (bundle.item_code != line.item_code or bundle.warehouse != line.warehouse
            or bundle.type_of_transaction != "Outward" or not bundle.entries
            or bundle.voucher_type != "Stock Entry" or bundle.voucher_no != entry.name):
            frappe.throw("Invalid outward bundle or voucher reference.")
        if abs(sum(abs(flt(r.qty)) for r in bundle.entries)-line.stock_qty) > TOLERANCE:
            frappe.throw("Batch allocation quantity mismatch.")
        for r in bundle.entries:
            if flt(r.qty) >= 0:
                frappe.throw("Outward batch allocation must reduce stock.")
            if line.has_serial_no and not r.serial_no:
                frappe.throw("Required serial number is missing.")
            if line.has_batch_no:
                if not r.batch_no:
                    frappe.throw("Required batch number is missing.")
                batch = frappe.get_doc("Batch", r.batch_no)
                if batch.item != line.item_code or cint(batch.disabled):
                    frappe.throw("Incorrect or disabled batch.")
                if batch.expiry_date and getdate(batch.expiry_date) <= getdate(entry.posting_date):
                    frappe.throw(f"Batch {batch.name} has reached its expiry date.")


@contextmanager
def stock_context(entry, request):
    previous = frappe.flags.get("imr_stock_context")
    try:
        frappe.flags.imr_stock_context = (entry, request)
        yield
    finally:
        frappe.flags.imr_stock_context = previous


def create_stock_entry(request):
    company = require_company(request.company)
    require_role(APPROVER, company=company)
    if frappe.session.user in (request.requested_by, request.get("created_by")):
        deny("Self-approval, including approval by the actual creator, is prohibited.")
    if request.workflow_state != APPROVED:
        frappe.throw("Request is not authorised for IMR posting.")
    if company == COMPANY and not cint(frappe.db.get_single_value(SETTINGS, "enabled")):
        frappe.throw("IMR posting is disabled pending configuration and staging acceptance.")
    if cint(frappe.db.get_single_value("Stock Settings", "allow_negative_stock")):
        frappe.throw("IMR posting is disabled while Allow Negative Stock is enabled.")
    if frappe.db.get_value("Stock Entry Type", STOCK_ENTRY_TYPE, "purpose") != "Material Issue":
        frappe.throw("Gifts and Donations must exist as a Material Issue Stock Entry Type.")
    if frappe.db.sql(f"SELECT name FROM `tabStock Entry` WHERE {REFERENCE}=%s FOR UPDATE", (request.name,)):
        frappe.throw("A Stock Entry already exists for this request.")
    mapping = account_mapping(request.request_purpose, request.department, company=company)
    lines = []
    for row in request.items:
        line = item_data(row.item_code, row.uom, row.qty, request.requested_by, company=company)
        if (row.stock_uom != line.stock_uom or abs(flt(row.conversion_factor)-line.conversion_factor)>TOLERANCE
            or abs(flt(row.stock_qty)-line.stock_qty)>TOLERANCE):
            frappe.throw("The item's UOM conversion changed. Reject and recreate the request.")
        lines.append(line)
    validate_stock(lines)
    validate_batch_settings(lines)
    entry = frappe.new_doc("Stock Entry")
    entry.update(dict(stock_entry_type=STOCK_ENTRY_TYPE, purpose="Material Issue", company=company,
        set_posting_time=1, posting_date=nowdate(), posting_time=nowtime(),
        from_warehouse=None, to_warehouse=None,
        remarks=f"Internal Material Request: {request.name}\nPurpose: {request.request_purpose}\nApproved by: {frappe.session.user}"))
    entry.set(REFERENCE, request.name)
    entry.set(PURPOSE_FIELD, request.request_purpose)
    for line in lines:
        detail = entry.append("items", dict(item_code=line.item_code, item_name=line.item_name,
            description=line.description, qty=line.qty,uom=line.uom,stock_uom=line.stock_uom,
            conversion_factor=line.conversion_factor,s_warehouse=line.warehouse,t_warehouse=None,
            expense_account=mapping.expense_account,cost_center=mapping.cost_center))
        if detail.meta.has_field("use_serial_batch_fields"):
            detail.use_serial_batch_fields = 0
    with stock_context(entry, request.name):
        entry.flags.ignore_permissions = True
        entry.insert()
        entry.submit()
        if entry.docstatus != 1:
            frappe.throw("Stock Entry was not submitted.")
        # Reload to verify the exact persisted outward bundles and valuation.
        entry.reload()
        if entry.get(REFERENCE) != request.name or entry.stock_entry_type != STOCK_ENTRY_TYPE:
            frappe.throw("IMR Stock Entry traceability was changed.")
        validate_posted(entry, lines, mapping, company=company)
    return entry


def posted_item_costs(entry):
    """Current native outward valuation, keyed by Stock Entry Detail."""
    if entry.docstatus != 1 or entry.company not in COMPANIES or entry.purpose != "Material Issue":
        frappe.throw("IMR valuation requires a submitted OFL or OCL Material Issue.")
    details = {d.name: d for d in entry.items}
    costs = defaultdict(float)
    quantities = defaultdict(float)
    rows = frappe.get_all("Stock Ledger Entry", filters={
        "voucher_type": "Stock Entry", "voucher_no": entry.name,
        "is_cancelled": 0
    }, fields=["voucher_detail_no", "item_code", "warehouse", "actual_qty",
               "stock_value_difference"], limit_page_length=0)
    for row in rows:
        detail = details.get(row.voucher_detail_no)
        if not detail or row.item_code != detail.item_code or row.warehouse != detail.s_warehouse:
            frappe.throw("IMR Stock Ledger detail reference mismatch.")
        quantities[detail.name] += flt(row.actual_qty)
        costs[detail.name] -= flt(row.stock_value_difference)
    for name, detail in details.items():
        if name not in quantities or abs(quantities[name] + flt(detail.transfer_qty)) > TOLERANCE:
            frappe.throw("IMR Stock Ledger quantity mismatch; reconcile before reporting.")
    return dict(costs)
