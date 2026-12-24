"""Customer-only asynchronous Rename Tool compatibility backport."""
import frappe
from frappe.model.rename_doc import bulk_rename
from frappe.utils.background_jobs import get_job, get_redis_conn
from frappe.utils.csvutils import read_csv_content

JOB_ID = "okavango-customer-bulk-rename"
ACTIVE = {"queued", "started", "deferred", "scheduled"}
TIMEOUT = 14400


def authorize():
    if frappe.session.user not in ("Administrator", "zulukombe@gmail.com"):
        frappe.throw("Not authorized", frappe.PermissionError)
    if frappe.db.get_single_value("Customer Duplicate Scan Settings", "enabled") not in (1, "1", True):
        frappe.throw("Customer duplicate scanning is disabled")
    for dt in ("Rename Tool", "Customer"):
        frappe.has_permission(dt, "write", throw=True)


def validate_rows(rows):
    if not 1 <= len(rows) <= 500:
        frappe.throw("Upload between 1 and 500 merge rows")
    sources = set()
    destinations = set()
    for row in rows:
        if len(row) != 3 or row[2].lower() not in ("1", "true"):
            frappe.throw("Each row must contain source, destination and merge=1")
        source, destination = row[:2]
        if not source or not destination or source == destination or source in sources:
            frappe.throw("Invalid or repeated source")
        for name in (source, destination):
            if not frappe.db.exists("Customer", name):
                frappe.throw("Customer missing; regenerate the batch")
            frappe.get_doc("Customer", name).check_permission("write")
        sources.add(source)
        destinations.add(destination)
    if sources & destinations:
        frappe.throw("Source/destination overlap is not allowed")


@frappe.whitelist(methods=["POST"])
def schedule(file_to_rename):
    authorize()
    if not file_to_rename:
        frappe.throw("Attach a CSV first")
    file_name = frappe.db.get_value("File", {
        "attached_to_doctype": "Rename Tool",
        "attached_to_name": "Rename Tool",
        "file_url": file_to_rename,
    }, "name")
    if not file_name:
        frappe.throw("Attachment must belong to Rename Tool")
    file = frappe.get_doc("File", file_name)
    file.check_permission("read")
    if not file.file_name.lower().endswith(".csv"):
        frappe.throw("CSV required")
    rows = read_csv_content(file.get_content())
    validate_rows(rows)
    # Redis lock serializes submissions; no database changes before enqueue.
    with get_redis_conn().lock(f"{frappe.local.site}:okavango-rename-submit", timeout=60, blocking_timeout=5):
        job = get_job(JOB_ID)
        if job and job.get_status() in ACTIVE:
            frappe.throw("A customer merge job is already active")
        if job:
            job.delete()
        job = frappe.enqueue(
            run, queue="long", timeout=TIMEOUT, job_id=JOB_ID,
            rows=rows,
        )
    return {"job_id": job.id, "rows": len(rows)}


def run(rows):
    authorize()
    validate_rows(rows)
    result = bulk_rename("Customer", rows=rows)
    # Native bulk_rename commits individual successes and catches row failures.
    remaining = sum(bool(frappe.db.exists("Customer", row[0])) for row in rows)
    if remaining or any(not frappe.db.exists("Customer", row[1]) for row in rows):
        frappe.throw(f"Batch incomplete: {remaining} sources remain. Verify before retrying.")
    return result


@frappe.whitelist()
def status():
    authorize()
    job = get_job(JOB_ID)
    state = job.get_status() if job else "none"
    return {"status": getattr(state, "value", state), "job_id": job.id if job else None}
