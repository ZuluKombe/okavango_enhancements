import csv
import io
import json
import unicodedata

import frappe
from frappe.model.document import Document
from frappe.model.rename_doc import rename_doc

DOCTYPE = "Okavango Customer Batch"
STAGING = "okavango-staging.fsn.frappe.cloud"


def guard():
    if frappe.local.site != STAGING or frappe.session.user != "Administrator":
        frappe.throw("Restricted to the staging Administrator.", frappe.PermissionError)


def key(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold())
                   if not unicodedata.combining(c))


def parse_rows(data, action):
    if action not in ("Rename", "Merge") or not data or len(data.encode("utf-8")) > 6000000:
        raise ValueError("Choose a mode and provide a CSV up to 6 MB.")
    rows = []
    sources = set()
    targets = set()
    for number, cells in enumerate(csv.reader(io.StringIO(data.lstrip("\ufeff")), strict=True), 1):
        if not cells:
            continue
        if len(cells) < 2 or cells[2:] != (["1"] if action == "Merge" else []):
            raise ValueError(f"Row {number}: use two columns for Rename or a third column of 1 for Merge.")
        old, new = cells[:2]
        for value in cells:
            if not value or value.strip() != value or len(value) > 140 or not value.isprintable():
                raise ValueError(f"Row {number}: invalid ID or surrounding whitespace.")
        if key(old) in sources or (action == "Rename" and key(new) in targets):
            raise ValueError(f"Row {number}: repeated source or rename destination.")
        sources.add(key(old))
        targets.add(key(new))
        rows.append(dict(old=old, new=new, result="Pending"))
    if not 1 <= len(rows) <= 5000 or sources & targets:
        raise ValueError("Use 1–5,000 rows. Source and destination IDs must be disjoint.")
    return rows


def snapshot(names, lock=False):
    fields = ["name", "creation", "modified", "customer_name", "customer_type",
              "mobile_no", "tax_id", "disabled"]
    customers = frappe.db.get_values("Customer", {"name": ["in", sorted(names)]},
                                    fields, as_dict=True, for_update=lock, order_by="name")
    return {c.name: [str(c.get(f) or "") for f in fields[1:]] for c in customers}


class OkavangoCustomerBatch(Document):
    def validate(self):
        guard()
        frappe.has_permission("Customer", "write", throw=True)
        if not self.is_new():
            frappe.throw("Saved previews are immutable. Create a new batch to change the CSV.")
        try:
            rows = parse_rows(self.csv_data, self.operation)
        except (ValueError, csv.Error) as exc:
            frappe.throw(str(exc))
        names = sorted({row[k] for row in rows for k in ("old", "new")})
        customers = {}
        for offset in range(0, len(names), 500):
            customers.update(snapshot(names[offset:offset + 500]))
        for index, row in enumerate(rows, 1):
            source = customers.get(row["old"])
            target = customers.get(row["new"])
            if not source or bool(target) != (self.operation == "Merge"):
                frappe.throw(f"Row {index}: check exact source and destination IDs for this mode.")
            if target and (source[3] != target[3] or
                           (source[5] and target[5] and source[5] != target[5])):
                frappe.throw(f"Row {index}: customer types or tax IDs conflict.")
        self.owner = frappe.session.user
        self.state = "Preview"
        self.total = len(rows)
        self.processed = 0
        self.payload = json.dumps(dict(rows=rows, customers=customers))
        self.approved_at = None


def locked_batch(batch):
    return frappe.db.get_value(DOCTYPE, batch, ["state", "operation", "payload"],
                               as_dict=True, for_update=True)


def enqueue_chunk(batch):
    frappe.enqueue(process_chunk, batch=batch, queue="long", timeout=3600, enqueue_after_commit=True)


@frappe.whitelist(methods=["POST"])
def start(batch: str, confirmation: str):
    guard()
    doc = locked_batch(batch)
    if not doc or doc.state not in ("Preview", "Running") or confirmation != doc.operation + " " + batch:
        frappe.throw("Check the batch and confirmation.")
    if doc.state == "Preview":
        frappe.db.set_value(DOCTYPE, batch, {"state": "Running", "approved_at": frappe.utils.now()})
    enqueue_chunk(batch)


def apply_row(row, customers, merge):
    old, new = row["old"], row["new"]
    current = snapshot({old, new}, lock=True)
    if current.get(old) != customers[old] or current.get(new) != customers.get(new):
        raise ValueError("Customer changed since preview")
    if rename_doc("Customer", old, new, merge=merge, show_alert=False, rebuild_search=False) != new:
        raise ValueError("Unexpected rename result")
    updated = snapshot({old, new}, lock=True)
    if old in updated or new not in updated:
        raise ValueError("Unexpected customer IDs after operation")
    return updated[new]


def process_chunk(batch):
    guard()
    for _ in range(10):
        doc = locked_batch(batch)
        if not doc or doc.state != "Running":
            return
        payload = json.loads(doc.payload)
        rows = payload["rows"]
        customers = payload["customers"]
        row = next(item for item in rows if item["result"] == "Pending")
        try:
            updated = apply_row(row, customers, doc.operation == "Merge")
        except Exception as exc:
            frappe.db.rollback()
            # A concurrent resume may have advanced this batch during rollback.
            fresh = locked_batch(batch)
            if fresh.state != "Running" or fresh.payload != doc.payload:
                return
            row["result"] = "Failed"
            row["error"] = type(exc).__name__ + " - " + str(exc)[:250]
        else:
            customers[row["new"]] = updated
            row["result"] = "Done"
        row["at"] = frappe.utils.now()
        count = sum(item["result"] != "Pending" for item in rows)
        state = "Running"
        if count == len(rows):
            state = "Exceptions" if any(item["result"] == "Failed" for item in rows) else "Completed"
            frappe.enqueue("frappe.utils.global_search.rebuild_for_doctype",
                           doctype="Customer", enqueue_after_commit=True)
        frappe.db.set_value(DOCTYPE, batch, dict(state=state, processed=count, payload=json.dumps(payload)))
        # The customer change and its checkpoint must commit together.
        frappe.db.commit()
        if state != "Running":
            return
    enqueue_chunk(batch)


@frappe.whitelist(methods=["POST"])
def standard_upload(select_doctype=None, file_to_rename=None, **kwargs):
    """Require a reviewed batch for Customer uploads on staging."""
    from erpnext.utilities.doctype.rename_tool.rename_tool import upload

    target = select_doctype or frappe.form_dict.get("select_doctype")
    if frappe.local.site == STAGING and str(target).strip().casefold() == "customer":
        frappe.throw("Use Preview Customer Batch in Rename Tool before approval.")
    if file_to_rename is None:
        return upload(select_doctype=target)
    return upload(select_doctype=target, file_to_rename=file_to_rename)
