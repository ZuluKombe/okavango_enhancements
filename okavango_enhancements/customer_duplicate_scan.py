import re
from collections import defaultdict

import frappe


PHONE_FIELDS = (
    "custom_phone_e164",
    "custom_phone_local",
    "phone_no",
    "mobile_no",
)


def normalize_phone(value):
    """Normalize a Zambian mobile number."""

    value = str(value or "").strip()

    if not value:
        return None

    if not re.fullmatch(r"[+0-9\s().-]+", value):
        return None

    digits = re.sub(r"\D", "", value)

    if digits.startswith("00260"):
        digits = digits[2:]

    if len(digits) == 10 and digits.startswith("0"):
        digits = "260" + digits[1:]

    elif len(digits) == 9:
        digits = "260" + digits

    if not re.fullmatch(r"260[79]\d{8}", digits):
        return None

    return "+" + digits


def normalize_name(value):
    return " ".join(str(value or "").split()).casefold()


def customer_phones(customer):
    return {
        phone
        for field in PHONE_FIELDS
        if (phone := normalize_phone(customer.get(field)))
    }


def guard():
    if frappe.session.user != "Administrator":
        frappe.throw(
            "Administrator access required.",
            frappe.PermissionError,
        )

    if frappe.local.site != "okavango-staging.fsn.frappe.cloud":
        frappe.throw("Duplicate scanning is restricted to staging.")


@frappe.whitelist(methods=["POST"])
def scan():
    guard()

    customers = frappe.get_all(
        "Customer",
        fields=[
            "name",
            "customer_name",
            "customer_type",
            "tax_id",
            "disabled",
            "creation",
            "modified",
            *PHONE_FIELDS,
        ],
        order_by="creation asc, name asc",
    )

    groups = defaultdict(list)
    conflicts = set()
    missing_phone = 0

    for customer in customers:
        phones = customer_phones(customer)

        if not phones:
            missing_phone += 1
            continue

        if len(phones) > 1:
            conflicts.add(customer.name)

        for phone in sorted(phones):
            groups[phone].append(customer)

    results = []
    involved = set()
    eligible_operations = 0

    for phone, members in sorted(groups.items()):

        if len(members) < 2:
            continue

        names = {
            normalize_name(c.customer_name)
            for c in members
        }

        if len(names) < 2:
            continue

        involved.update(c.name for c in members)

        reasons = []

        types = {
            c.customer_type for c in members
        }

        tax_ids = {
            str(c.tax_id).strip()
            for c in members
            if str(c.tax_id or "").strip()
        }

        if len(types) != 1:
            reasons.append("Customer type conflict")

        if len(tax_ids) > 1:
            reasons.append("Tax ID conflict")

        if any(c.name in conflicts for c in members):
            reasons.append("Conflicting phone fields")

        if any(not c.customer_name for c in members):
            reasons.append("Missing customer name")

        active = [
            c for c in members if not c.disabled
        ]

        if not active:
            reasons.append("No active destination")

        destination = sorted(
            active or members,
            key=lambda c: (
                not bool(str(c.tax_id or "").strip()),
                c.creation,
                c.name,
            ),
        )[0]

        if tax_ids and not str(destination.tax_id or "").strip():
            reasons.append("Destination missing source Tax ID")

        sources = [
            c.name
            for c in members
            if c.name != destination.name
        ]

        if not reasons:
            eligible_operations += len(sources)

        results.append({
            "phone": phone,
            "destination": destination.name,
            "sources": sources,
            "customers": [
                {
                    "id": c.name,
                    "customer_name": c.customer_name,
                    "customer_type": c.customer_type,
                    "has_tax_id": bool(
                        str(c.tax_id or "").strip()
                    ),
                    "disabled": c.disabled,
                    "modified": str(c.get("modified") or ""),
                }
                for c in members
            ],
            "status": (
                "Review Required"
                if reasons else "Candidate"
            ),
            "reasons": reasons,
        })

    return {
        "total_customers": len(customers),
        "customers_without_valid_phone": missing_phone,
        "customers_with_conflicting_phones": len(conflicts),
        "duplicate_groups": len(results),
        "customers_involved": len(involved),
        "eligible_operations": eligible_operations,
        "review_groups": sum(
            bool(g["reasons"]) for g in results
        ),
        "groups": results,
    }
@frappe.whitelist(methods=["POST"])
def generate_batches(selected_phones, approved_groups):
    import csv
    import io

    guard()

    if isinstance(selected_phones, str):
        selected_phones = frappe.parse_json(selected_phones)

    if not isinstance(selected_phones, list):
        frappe.throw("Invalid duplicate group selection.")

    if not selected_phones:
        frappe.throw("Select at least one duplicate group.")

    if any(not isinstance(p, str) for p in selected_phones):
        frappe.throw("Invalid phone selection.")

    if len(selected_phones) != len(set(selected_phones)):
        frappe.throw("Duplicate group selection detected.")

    # Re-scan current database records.
    result = scan()

    groups = {
        group["phone"]: group
        for group in result["groups"]
    }

    if isinstance(approved_groups, str):
        approved_groups = frappe.parse_json(approved_groups)

    if not isinstance(approved_groups, dict):
        frappe.throw("Invalid approved group details.")

    if set(approved_groups) != set(selected_phones):
        frappe.throw("Approved groups do not match selection.")

    for phone in selected_phones:
        current = groups.get(phone)
        approved = approved_groups.get(phone)
        if not current or not isinstance(approved, dict):
            frappe.throw("Duplicate group changed. Rescan.")
        if any(approved.get(key) != current[key] for key in ("destination", "sources", "customers")):
            frappe.throw("Customer group changed: " + phone + ". Rescan and approve again.")

    operations = []
    source_ids = set()
    destination_ids = set()

    for phone in selected_phones:

        group = groups.get(phone)

        if not group:
            frappe.throw(
                f"Duplicate group changed: {phone}. Rescan."
            )

        if group["status"] != "Candidate":
            frappe.throw(
                f"Group requires manual review: {phone}"
            )

        destination = group["destination"]
        destination_ids.add(destination)

        for source in group["sources"]:

            if source == destination:
                frappe.throw("Source and destination are identical.")

            if source in source_ids:
                frappe.throw(
                    f"Repeated source customer: {source}"
                )

            for customer_id in (source, destination):

                if not customer_id or (
                    customer_id != customer_id.strip()
                ):
                    frappe.throw("Invalid customer ID.")

                if any(
                    ord(ch) < 32 or ord(ch) == 127
                    for ch in customer_id
                ):
                    frappe.throw("Invalid characters in customer ID.")

                if not frappe.db.exists(
                    "Customer", customer_id
                ):
                    frappe.throw(
                        f"Customer no longer exists: {customer_id}"
                    )

            source_ids.add(source)

            operations.append(
                [source, destination, 1]
            )

    if source_ids.intersection(destination_ids):
        frappe.throw(
            "A customer cannot be both a source and destination."
        )

    batches = []

    for offset in range(0, len(operations), 500):

        rows = operations[offset:offset + 500]

        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerows(rows)

        number = len(batches) + 1

        batches.append({
            "batch_number": number,
            "filename": (
                f"customer_merge_batch_{number:03d}.csv"
            ),
            "operations": len(rows),
            "csv_content": output.getvalue(),
        })

    return {
        "total_operations": len(operations),
        "total_batches": len(batches),
        "batches": batches,
    }
