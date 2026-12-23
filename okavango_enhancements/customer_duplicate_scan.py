
# OKAVANGO ENHANCEMENTS
# Native Rename Tool V2.5.1
# Customer Duplicate Detection and Inspection
# Deployment Scope: Staging and explicitly enabled sites

import csv
import io
import re
import unicodedata

from collections import defaultdict
from difflib import SequenceMatcher
from itertools import combinations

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
    return " ".join(
        str(value or "").split()
    ).casefold()


def similarity_name(value):
    """Normalize customer names for similarity analysis."""

    value = unicodedata.normalize(
        "NFKC",
        str(value or ""),
    ).casefold()

    value = re.sub(r"[\W_]+", " ", value)

    return " ".join(value.split())


def name_similarity(first, second):
    """Calculate symmetric name similarity from 0 to 100."""

    first = similarity_name(first)
    second = similarity_name(second)

    if not first or not second:
        return 0.0

    forward = SequenceMatcher(
        None,
        first,
        second,
        autojunk=False,
    ).ratio()

    reverse = SequenceMatcher(
        None,
        second,
        first,
        autojunk=False,
    ).ratio()

    return round(
        100 * (forward + reverse) / 2,
        2,
    )


def group_similarity(members):
    """Use the lowest pairwise score for conservative review."""

    scores = [
        name_similarity(
            first.customer_name,
            second.customer_name,
        )
        for first, second in combinations(members, 2)
    ]

    score = min(scores) if scores else 0.0

    if score >= 85:
        level = "High"

    elif score >= 60:
        level = "Moderate"

    else:
        level = "Low"

    return score, level


def customer_phones(customer):
    return {
        phone
        for field in PHONE_FIELDS
        if (phone := normalize_phone(customer.get(field)))
    }


def guard():
    """Restrict access to designated ERP administrators on staging or explicitly enabled sites."""

    if frappe.session.user not in ("Administrator", "zulukombe@gmail.com"):
        frappe.throw(
            "Designated ERP administrator access required.",
            frappe.PermissionError,
        )

    if (
        frappe.local.site != "okavango-staging.fsn.frappe.cloud"
        and frappe.conf.get("enable_customer_duplicate_scan") not in (1, "1", True)
    ):
        frappe.throw(
            "Duplicate scanning is not enabled on this site."
        )


@frappe.whitelist(methods=["POST"])
def scan():
    """Scan customer records without modifying the database."""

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

    similarity_summary = {
        "High": 0,
        "Moderate": 0,
        "Low": 0,
    }

    review_similarity_summary = {
        "High": 0,
        "Moderate": 0,
        "Low": 0,
    }

    for phone, members in sorted(groups.items()):

        if len(members) < 2:
            continue

        names = {
            normalize_name(c.customer_name)
            for c in members
        }

        if len(names) < 2:
            continue

        involved.update(
            c.name for c in members
        )

        reasons = []

        types = {
            c.customer_type
            for c in members
        }

        tax_ids = {
            str(c.tax_id).strip()
            for c in members
            if str(c.tax_id or "").strip()
        }

        if len(types) != 1:
            reasons.append(
                "Customer type conflict"
            )

        if len(tax_ids) > 1:
            reasons.append(
                "Tax ID conflict"
            )

        if any(
            c.name in conflicts
            for c in members
        ):
            reasons.append(
                "Conflicting phone fields"
            )

        if any(
            not c.customer_name
            for c in members
        ):
            reasons.append(
                "Missing customer name"
            )

        active = [
            c for c in members
            if not c.disabled
        ]

        if not active:
            reasons.append(
                "No active destination"
            )

        destination = sorted(
            active or members,
            key=lambda c: (
                not bool(
                    str(c.tax_id or "").strip()
                ),
                c.creation,
                c.name,
            ),
        )[0]

        if (
            tax_ids
            and not str(
                destination.tax_id or ""
            ).strip()
        ):
            reasons.append(
                "Destination missing source Tax ID"
            )

        sources = [
            c.name
            for c in members
            if c.name != destination.name
        ]

        similarity_score, similarity_level = (
            group_similarity(members)
        )

        similarity_summary[
            similarity_level
        ] += 1

        if reasons:
            review_similarity_summary[
                similarity_level
            ] += 1

        if not reasons:
            eligible_operations += len(sources)

        results.append({
            "phone": phone,

            "destination": destination.name,

            "sources": sources,

            "similarity_score": similarity_score,

            "similarity_level": similarity_level,

            "customers": [
                {
                    "id": c.name,

                    "customer_name":
                        c.customer_name,

                    "customer_type":
                        c.customer_type,

                    "has_tax_id": bool(
                        str(c.tax_id or "").strip()
                    ),

                    "disabled": c.disabled,

                    "modified": str(
                        c.get("modified") or ""
                    ),
                }
                for c in members
            ],

            "status": (
                "Review Required"
                if reasons
                else "Candidate"
            ),

            "reasons": reasons,
        })

    return {
        "version": "2.5.1",

        "total_customers": len(customers),

        "customers_without_valid_phone":
            missing_phone,

        "customers_with_conflicting_phones":
            len(conflicts),

        "duplicate_groups": len(results),

        "customers_involved": len(involved),

        "eligible_operations":
            eligible_operations,

        "review_groups": sum(
            bool(g["reasons"])
            for g in results
        ),

        "similarity_summary":
            similarity_summary,

        "review_similarity_summary":
            review_similarity_summary,

        "groups": results,
    }


@frappe.whitelist(methods=["POST"])
def inspect_group(phone):
    """Inspect a duplicate group and submitted transactions."""

    guard()

    if not isinstance(phone, str):
        frappe.throw("Invalid phone selection.")

    phone = normalize_phone(phone)

    if not phone:
        frappe.throw("Invalid phone number.")

    result = scan()

    group = next(
        (
            g for g in result["groups"]
            if g["phone"] == phone
        ),
        None,
    )

    if not group:
        frappe.throw(
            "Duplicate group no longer exists. Rescan."
        )

    details = []

    for customer in group["customers"]:

        customer_id = customer["id"]

        record = frappe.db.get_value(
            "Customer",
            customer_id,
            [
                "creation",
                "modified",
                "customer_group",
                "territory",
            ],
            as_dict=True,
        )

        if not record:
            frappe.throw(
                "Customer record changed. Rescan."
            )

        if str(record.modified) != customer["modified"]:
            frappe.throw(
                "Customer record changed. Rescan."
            )

        sales_invoices = frappe.db.count(
            "Sales Invoice",
            {
                "customer": customer_id,
                "docstatus": 1,
            },
        )

        sales_orders = frappe.db.count(
            "Sales Order",
            {
                "customer": customer_id,
                "docstatus": 1,
            },
        )

        payment_entries = frappe.db.count(
            "Payment Entry",
            {
                "party_type": "Customer",
                "party": customer_id,
                "docstatus": 1,
            },
        )

        delivery_notes = frappe.db.count(
            "Delivery Note",
            {
                "customer": customer_id,
                "docstatus": 1,
            },
        )

        details.append({
            **customer,

            "creation": str(record.creation),

            "modified": str(record.modified),

            "customer_group":
                record.customer_group,

            "territory":
                record.territory,

            "sales_invoices":
                sales_invoices,

            "sales_orders":
                sales_orders,

            "payment_entries":
                payment_entries,

            "delivery_notes":
                delivery_notes,

            "total_transactions": (
                sales_invoices
                + sales_orders
                + payment_entries
                + delivery_notes
            ),

            "suggested_destination": (
                customer_id == group["destination"]
            ),
        })

    return {
        "version": "2.5.1",

        "phone": phone,

        "status": group["status"],

        "reasons": group["reasons"],

        "similarity_score":
            group["similarity_score"],

        "similarity_level":
            group["similarity_level"],

        "suggested_destination":
            group["destination"],

        "customers": details,
    }


@frappe.whitelist(methods=["POST"])
def generate_batches(
    selected_phones,
    approved_groups,
):
    """Generate validated native Rename Tool merge CSVs."""

    guard()

    if isinstance(selected_phones, str):
        selected_phones = frappe.parse_json(
            selected_phones
        )

    if not isinstance(selected_phones, list):
        frappe.throw(
            "Invalid duplicate group selection."
        )

    if not selected_phones:
        frappe.throw(
            "Select at least one duplicate group."
        )

    if any(
        not isinstance(p, str)
        for p in selected_phones
    ):
        frappe.throw(
            "Invalid phone selection."
        )

    if len(selected_phones) != len(
        set(selected_phones)
    ):
        frappe.throw(
            "Duplicate group selection detected."
        )

    # Re-scan current database records.

    result = scan()

    groups = {
        group["phone"]: group
        for group in result["groups"]
    }

    if isinstance(approved_groups, str):
        approved_groups = frappe.parse_json(
            approved_groups
        )

    if not isinstance(approved_groups, dict):
        frappe.throw(
            "Invalid approved group details."
        )

    if set(approved_groups) != set(
        selected_phones
    ):
        frappe.throw(
            "Approved groups do not match selection."
        )

    for phone in selected_phones:

        current = groups.get(phone)

        approved = approved_groups.get(phone)

        if (
            not current
            or not isinstance(approved, dict)
        ):
            frappe.throw(
                "Duplicate group changed. Rescan."
            )

        if any(
            approved.get(key) != current[key]
            for key in (
                "destination",
                "sources",
                "customers",
            )
        ):
            frappe.throw(
                "Customer group changed: "
                + phone
                + ". Rescan and approve again."
            )

    operations = []

    source_ids = set()

    destination_ids = set()

    for phone in selected_phones:

        group = groups.get(phone)

        if not group:
            frappe.throw(
                f"Duplicate group changed: {phone}. Rescan."
            )

        # Similarity never overrides merge restrictions.

        if group["status"] != "Candidate":
            frappe.throw(
                f"Group requires manual review: {phone}"
            )

        destination = group["destination"]

        destination_ids.add(destination)

        for source in group["sources"]:

            if source == destination:
                frappe.throw(
                    "Source and destination are identical."
                )

            if source in source_ids:
                frappe.throw(
                    f"Repeated source customer: {source}"
                )

            for customer_id in (
                source,
                destination,
            ):

                if not customer_id or (
                    customer_id != customer_id.strip()
                ):
                    frappe.throw(
                        "Invalid customer ID."
                    )

                if any(
                    ord(ch) < 32
                    or ord(ch) == 127
                    for ch in customer_id
                ):
                    frappe.throw(
                        "Invalid characters in customer ID."
                    )

                if not frappe.db.exists(
                    "Customer",
                    customer_id,
                ):
                    frappe.throw(
                        f"Customer no longer exists: {customer_id}"
                    )

            source_ids.add(source)

            operations.append([
                source,
                destination,
                1,
            ])

    if source_ids.intersection(
        destination_ids
    ):
        frappe.throw(
            "A customer cannot be both a source and destination."
        )

    batches = []

    for offset in range(
        0,
        len(operations),
        500,
    ):

        rows = operations[
            offset:offset + 500
        ]

        output = io.StringIO(
            newline=""
        )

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
        "total_operations":
            len(operations),

        "total_batches":
            len(batches),

        "batches":
            batches,
    }
