
import math
import frappe

from . import submission

require = submission.require


def number(value):

    result = float(value or 0)

    require(
        math.isfinite(result),
        "Non-finite stock or accounting value."
    )

    return result


def verify_signed(
    entry, qty, debit_account, credit_account,
    evidence, ledger
):

    qty = number(qty)

    require(qty != 0, "Stock quantity cannot be zero.")

    direction = 1 if qty > 0 else -1

    sle = ledger(
        "Stock Ledger Entry",
        "Stock Entry",
        entry.name
    )

    require(bool(sle), "Stock Ledger evidence missing.")

    require(
        all(
            not row.is_cancelled
            and number(row.actual_qty) * direction > 0
            and number(row.stock_value_difference)
                * direction >= 0
            for row in sle
        ),
        "Invalid signed Stock Ledger movement."
    )

    signed = sum(
        number(row.stock_value_difference)
        for row in sle
    )

    require(
        signed * direction > 0,
        "Stock valuation direction is incorrect."
    )

    require(
        abs(
            abs(signed) - number(evidence["value"])
        ) < 0.005,
        "Stock valuation evidence does not agree."
    )

    gl = ledger("GL Entry", "Stock Entry", entry.name)

    require(
        bool(gl) and debit_account != credit_account,
        "Invalid General Ledger evidence."
    )

    debit = 0
    credit = 0

    for row in gl:

        dr = number(row.debit)
        cr = number(row.credit)

        require(
            not row.is_cancelled
            and row.company == entry.company
            and dr >= 0
            and cr >= 0,
            "Invalid General Ledger amount."
        )

        if row.account == debit_account:

            require(
                cr == 0,
                "Unexpected credit in replacement debit account."
            )

            debit += dr

        elif row.account == credit_account:

            require(
                dr == 0,
                "Unexpected debit in replacement credit account."
            )

            credit += cr

        else:

            require(
                False,
                "Unexpected replacement ledger account."
            )

    require(
        abs(debit - abs(signed)) < 0.005
        and abs(credit - abs(signed)) < 0.005,
        "Signed stock value and GL amounts disagree."
    )


def bin_position(item, warehouse):

    fields = [
        "actual_qty",
        "valuation_rate",
        "stock_value",
        "reserved_qty"
    ]

    for field in [
        "reserved_qty_for_production",
        "reserved_qty_for_sub_contract",
        "reserved_qty_for_production_plan",
        "reserved_stock"
    ]:

        if frappe.get_meta("Bin").has_field(field):
            fields.append(field)

    columns = ", ".join(
        "`" + field + "`" for field in fields
    )

    rows = frappe.db.sql(
        f"""
        SELECT {columns}
        FROM `tabBin`
        WHERE item_code = %s
          AND warehouse = %s
        FOR UPDATE
        """,
        (item, warehouse),
        as_dict=True
    )

    require(
        len(rows) == 1,
        "Stock balance missing or ambiguous."
    )

    return {
        field: number(rows[0].get(field))
        for field in fields
    }


def capture_bins(request, route):

    row = request.items[0]

    replacement = (
        row.replacement_item,
        row.replacement_warehouse
    )

    keys = {replacement}

    if request.stock_entry:

        frappe.get_doc(
            "Stock Entry",
            request.stock_entry,
            for_update=True
        )

    if route == "RESTORE_ORIGINAL_AND_ISSUE_REPLACEMENT":

        keys.add((
            row.original_item,
            row.original_warehouse
        ))

    positions = {
        key: bin_position(*key)
        for key in sorted(keys)
    }

    for position in positions.values():

        require(
            position["actual_qty"] >= 0
            and position["valuation_rate"] >= 0
            and position["stock_value"] >= 0,
            "Negative stock valuation requires review."
        )

    require(
        positions[replacement]["valuation_rate"] > 0
        and positions[replacement]["stock_value"] > 0,
        "Replacement stock requires positive valuation."
    )

    return positions


def verify_bins(before, request, route):

    row = request.items[0]

    expected = {
        (
            row.replacement_item,
            row.replacement_warehouse
        ): (
            -number(row.verified_qty),
            -number(request.replacement_stock_issued_value)
        )
    }

    if route == "RESTORE_ORIGINAL_AND_ISSUE_REPLACEMENT":

        expected[(
            row.original_item,
            row.original_warehouse
        )] = (
            number(request.original_stock_restored_qty),
            number(request.original_stock_restored_value)
        )

    require(
        set(before) == set(expected),
        "Unexpected stock balance scope."
    )

    for key in sorted(expected):

        previous = before[key]
        current = bin_position(*key)

        qty, value = expected[key]

        require(
            qty * value > 0,
            "Stock movement and valuation direction disagree."
        )

        require(
            abs(
                current["actual_qty"]
                - previous["actual_qty"]
                - qty
            ) < 0.000001,
            "Unexpected replacement stock quantity movement."
        )

        require(
            abs(
                current["stock_value"]
                - previous["stock_value"]
                - value
            ) < 0.01,
            "Stock balance value does not agree with ledger."
        )

        require(
            current["actual_qty"] >= 0
            and current["stock_value"] >= 0
            and current["valuation_rate"] >= 0,
            "Invalid resulting stock balance."
        )

        for field in previous:

            if field.startswith("reserved"):

                require(
                    abs(
                        previous[field] - current[field]
                    ) < 0.000001,
                    "Unexpected stock reservation movement."
                )
