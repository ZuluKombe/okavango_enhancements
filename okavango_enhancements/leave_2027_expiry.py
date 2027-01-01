"""Guard managed 2027 annual expiry; leave other HRMS allocations native.

The upstream expiry RPC updates zero-balance allocations directly, without a
ledger event. This override checks the canonical record before any native write.
The batch endpoint is deliberately unscheduled; activation is a separate step.
"""

import frappe
from frappe.utils import getdate, flt, add_months, add_days
from hrms.hr.doctype.leave_ledger_entry.leave_ledger_entry import (
    expire_allocation as native_expire_allocation,
    get_remaining_leaves,
)

START = getdate("2027-01-01")
END = getdate("2027-12-31")
COMPANIES = {
    "OFL - Annual Leave": "Okavango Foods Limited",
    "OCL - Annual Leave": "Okavango Catering Limited",
}


def _managed(doc):
    return (doc.leave_type in COMPANIES and getdate(doc.from_date) <= END
            and getdate(doc.to_date) >= START)


def _canonical_allocation(allocation):
    # Never trust employee, company, dates or balance supplied by the caller.
    value = frappe.parse_json(allocation) if isinstance(allocation, str) else allocation
    name = value.get("name") if hasattr(value, "get") else None
    if not isinstance(name, str) or not name:
        frappe.throw("Leave allocation name is required.")
    doc = frappe.get_doc("Leave Allocation", name, for_update=True)
    doc.check_permission("write")
    return doc


def _validate_managed(doc, expiry_date=None):
    if doc.docstatus != 1 or doc.company != COMPANIES[doc.leave_type]:
        frappe.throw("OKAVANGO EXPIRY: Invalid allocation identity.")
    if getdate(doc.from_date) != START or getdate(doc.to_date) != END:
        frappe.throw("OKAVANGO EXPIRY: Partial-year allocation requires HR review.")
    if getdate() <= END:
        frappe.throw("OKAVANGO EXPIRY: Annual allocation cannot expire before year-end.")
    if expiry_date and getdate(expiry_date) != END:
        frappe.throw("OKAVANGO EXPIRY: Expiry date must match the allocation end date.")
    if doc.carry_forward:
        frappe.throw("OKAVANGO EXPIRY: Carry-forward requires separate review.")
    if doc.expired:
        if flt(doc.new_leaves_allocated) or flt(doc.total_leaves_allocated):
            frappe.throw("OKAVANGO EXPIRY: Inconsistent expired allocation.")
        return False
    # Fail closed if December or another month was never credited. The initial
    # ledger entry may contain accrued months at a late full-year assignment.
    entries = frappe.get_all("Leave Ledger Entry", filters={
        "transaction_type": "Leave Allocation", "transaction_name": doc.name,
        "docstatus": 1,
    }, fields=["employee", "company", "leave_type", "from_date", "to_date",
               "leaves", "is_expired", "is_carry_forward"], limit_page_length=0)
    initial = []
    monthly = []
    for entry in entries:
        if (entry.employee != doc.employee or entry.company != doc.company
                or entry.leave_type != doc.leave_type or entry.is_expired
                or entry.is_carry_forward or getdate(entry.to_date) != END):
            frappe.throw("OKAVANGO EXPIRY: Invalid annual ledger identity.")
        date = getdate(entry.from_date)
        if date == START:
            initial.append(flt(entry.leaves))
        else:
            if flt(entry.leaves) != 2 or date in monthly:
                frappe.throw("OKAVANGO EXPIRY: Invalid monthly ledger credit.")
            monthly.append(date)
    if (len(initial) != 1 or not 0 <= initial[0] <= 24 or initial[0] % 2
            or initial[0] != flt(doc.new_leaves_allocated)):
        frappe.throw("OKAVANGO EXPIRY: Invalid initial annual balance.")
    months = int(initial[0] / 2)
    expected = [getdate(add_days(add_months(START, i), -1)) for i in range(months + 1, 13)]
    if sorted(monthly) != expected or flt(doc.total_leaves_allocated) != 24:
        frappe.throw("OKAVANGO EXPIRY: Annual credits incomplete; reconcile before expiry.")
    balance = flt(get_remaining_leaves(doc))
    if balance < 0 or balance > 24:
        frappe.throw("OKAVANGO EXPIRY: Remaining balance requires reconciliation.")
    return True


@frappe.whitelist(methods=["POST"])
def expire_allocation(allocation, expiry_date=None):
    """Replacement for the standard HRMS RPC; no role/permission changes."""
    doc = _canonical_allocation(allocation)
    if not _managed(doc):
        return native_expire_allocation(doc, expiry_date=expiry_date)
    if _validate_managed(doc, expiry_date):
        return native_expire_allocation(doc, expiry_date=END)
    return None


@frappe.whitelist(methods=["POST"])
def expire_managed_annual_allocations(mode="preview"):
    """Administrator-only, actual-date, explicit batch; no calendar override."""
    if frappe.session.user != "Administrator":
        frappe.throw("Administrator required.", frappe.PermissionError)
    if mode not in ("preview", "apply"):
        frappe.throw("Expiry mode must be preview or apply.")
    result = {"mode": mode, "as_of": str(getdate()), "planned": [], "expired": [],
              "already_expired": [], "status": "Not due"}
    if getdate() <= END:
        return result
    rows = frappe.get_all("Leave Allocation", filters={
        "leave_type": ["in", list(COMPANIES)], "from_date": str(START),
        "to_date": str(END), "docstatus": 1,
    }, fields=["name"], order_by="name asc", limit_page_length=0)
    # Validate the whole batch before writing any expiry. Any subsequent error
    # propagates out of the POST, so Frappe rolls back the entire transaction.
    planned = []
    for row in rows:
        doc = _canonical_allocation(row)
        if _validate_managed(doc, END):
            planned.append(doc)
            result["planned"].append(doc.name)
        else:
            result["already_expired"].append(doc.name)
    if mode == "apply":
        for doc in planned:
            native_expire_allocation(doc, expiry_date=END)
            result["expired"].append(doc.name)
    result["status"] = "Completed"
    return result
