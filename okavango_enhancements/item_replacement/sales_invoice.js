(() => {
    const API =
        "okavango_enhancements.item_replacement.api.";

    const BUTTON = __("Request Item Replacement");

    const ROLES = [
        "Customer Care Agent",
        "Customer Care Shift Supervisor"
    ];

    const COMPANIES = [
        "Okavango Foods Limited",
        "Okavango Catering Limited"
    ];

    // OKAVANGO_CLIENT_SECURITY_V1

    function has_replacement_authority() {

        const user = frappe.session && frappe.session.user;

        if (user === "Administrator") {
            return true;
        }

        if (!user || user === "Guest") {
            return false;
        }

        const roles = frappe.user_roles || [];

        return (
            ROLES.some(role => roles.includes(role)) &&
            roles.includes(
                "Okavango Replacement Customer Care"
            )
        );
    }

    function eligible(frm) {

        return (
            has_replacement_authority() &&
            COMPANIES.includes(frm.doc.company) &&
            !frm.is_new() &&
            !frm.is_dirty() &&
            Number(frm.doc.docstatus) === 1 &&
            !Number(frm.doc.is_return) &&
            (frm.doc.items || []).length > 0
        );
    }

    function open_replacement_dialog(frm, remaining) {
        if (!eligible(frm)) {
            frappe.msgprint(
                __("Save the eligible invoice first.")
            );
            return;
        }

        const invoice_name = frm.doc.name;
        const originals = Object.create(null);

        (frm.doc.items || []).forEach(source => {
            if (remaining && !remaining[source.name]) return;
            const row = {...source, qty: remaining ? remaining[source.name] : source.qty};
            const label =
                `${row.idx}: ${row.item_code} ` +
                `(${row.qty} ${row.uom || ""})`;

            originals[label] = row;
        });

        const dialog = new frappe.ui.Dialog({
            title: __("Request Item Replacement"),
            size: "extra-large",

            fields: [
                {
                    fieldname: "sales_invoice",
                    label: __("Sales Invoice"),
                    fieldtype: "Data",
                    default: invoice_name,
                    read_only: 1
                },
                {
                    fieldname: "items",
                    label: __("Items to replace"),
                    description: __("Fill only the lines you want to replace. Add a row to split an original across substitutes. For 50 original units use shares of 20, 15 and 15. Enter substitute quantities separately in stock units."),
                    fieldtype: "Table",
                    reqd: 1,
                    in_place_edit: true,
                    cannot_add_rows: false,
                    cannot_delete_rows: false,
                    data: Object.keys(originals).map(original_row => ({original_row})),

                    fields: [
                        {
                            fieldname: "original_row",
                            label: __("Original Item (line and quantity)"),
                            fieldtype: "Select",
                            options: ["", ...Object.keys(
                                originals
                            )].join("\n"),
                            reqd: 1,
                            in_list_view: 1
                        },
                        {
                            fieldname: "qty_to_replace",
                            label: __("Replace Qty"),
                            fieldtype: "Float",
                            reqd: 0,
                            in_list_view: 1
                        },
                        {
                            fieldname: "replacement_item",
                            label: __("Replacement Item"),
                            fieldtype: "Link",
                            options: "Item",
                            reqd: 0,
                            in_list_view: 1,

                            get_query: () => ({
                                filters: {
                                    disabled: 0,
                                    is_stock_item: 1,
                                    is_sales_item: 1, has_batch_no: 0, has_serial_no: 0
                                }
                            })
                        },
                        {
                            fieldname: "replacement_qty",
                            label: __("Replacement Qty"),
                            fieldtype: "Float",
                            description: __(
                                "Enter quantity in Stock UOM."
                            ),
                            reqd: 0,
                            in_list_view: 1
                        }
                    ]
                },
                {
                    fieldname: "reason",
                    label: __("Replacement Reason"),
                    fieldtype: "Small Text",
                    reqd: 1
                },
                {
                    fieldname: "confirmation_reference",
                    label: __("Customer Confirmation Evidence"),
                    fieldtype: "Small Text",
                    reqd: 1,
                    description: __(
                        "Record how the customer accepted " +
                        "the replacement."
                    )
                },
                {
                    fieldname: "unchanged_bill",
                    fieldtype: "Check",
                    label: __("Customer accepts the same invoice total. No refund or additional charge is due.")
                },
                {
                    fieldname: "customer_confirmed",
                    label: __(
                        "Customer has accepted the replacement"
                    ),
                    fieldtype: "Check",
                    default: 0
                }
            ],

            primary_action_label: __(
                "Confirm and Send to Stores"
            ),

            async primary_action(values) {
                if (
                    frm.doc.name !== invoice_name ||
                    !eligible(frm)
                ) {
                    frappe.msgprint(
                        __("Invoice has changed. Reopen the request.")
                    );
                    return;
                }

                if (!Number(values.customer_confirmed)) {
                    frappe.msgprint(
                        __("Confirm customer acceptance first.")
                    );
                    return;
                }

                if (Number(values.unchanged_bill) !== 1) {
                    frappe.msgprint(__("Confirm the unchanged bill or refer the price difference to Finance."));
                    return;
                }
                const items = [];
                const used = new Map();
                for (const row of values.items || []) {
                    if (!row.replacement_item && !Number(row.qty_to_replace) && !Number(row.replacement_qty)) continue;
                    const original = originals[
                        row.original_row
                    ];

                    const qty = Number(row.qty_to_replace);
                    const replacement_qty = Number(
                        row.replacement_qty
                    );

                    if (
                        !original ||
                        !Number.isFinite(qty) ||
                        qty <= 0 ||
                        qty > Number(original.qty) ||
                        !Number.isFinite(replacement_qty) ||
                        replacement_qty <= 0 ||
                        !row.replacement_item
                    ) {
                        frappe.msgprint(
                            __("Check replacement items and quantities.")
                        );
                        return;
                    }

                    const sum = (used.get(original.name) || 0) + qty;
                    if (sum > Number(original.qty) + 1e-9) {
                        frappe.msgprint(__("Combined Replace Qty exceeds original quantity on line {0}.", [original.idx]));
                        return;
                    }
                    used.set(original.name, sum);

                    if (
                        original.item_code ===
                        row.replacement_item
                    ) {
                        frappe.msgprint(
                            __("Select a different replacement item.")
                        );
                        return;
                    }


                    items.push({
                        original_invoice_item: original.name,
                        qty_to_replace: qty,
                        replacement_item: row.replacement_item,
                        replacement_qty: replacement_qty
                    });
                }

                if (!items.length) {
                    frappe.msgprint(__("Enter at least one replacement."));
                    return;
                }
                dialog.get_primary_btn().prop(
                    "disabled", true
                );

                try {
                    const response = await frappe.call({
                        method: API + "create_draft",
                        type: "POST",
                        freeze: true,
                        freeze_message: __(
                            "Creating replacement draft..."
                        ),
                        args: {
                            sales_invoice: invoice_name,
                            items: JSON.stringify(items),
                            reason: values.reason,
                            customer_confirmed: 1, unchanged_bill: 1,
                            confirmation_reference:
                                values.confirmation_reference
                        }
                    });

                    if (
                        response.message &&
                        response.message.name
                    ) {
                        dialog.hide();
                        if (response.message.draft_note === "Awaiting stock allocation by Stores.") {
                            frappe.msgprint(__("Request saved. Stores must allocate available stock before completion."));
                        }

                        frappe.show_alert({
                            message: __(
                                "Replacement draft created: {0}",
                                [response.message.name]
                            ),
                            indicator: "green"
                        }, 7);
                    }
                } finally {
                    dialog.get_primary_btn().prop(
                        "disabled", false
                    );
                }
            }
        });

        dialog.show();
    }


    // Button visibility is independent of user roles.
    // Transaction authorization remains server-side.

    function button_visible(frm) {
        return (
            !frm.is_new() &&
            Number(frm.doc.docstatus) === 1
        );
    }

    async function request_replacement(frm) {

        const invoice_name = frm.doc.name;

        if (!button_visible(frm)) {
            frappe.msgprint(
                __("Only submitted invoices are supported.")
            );
            return;
        }

        if (!has_replacement_authority()) {
            frappe.msgprint({
                title: __("Replacement Permission"),
                message: __(
                    "Only authorized replacement users may " +
                    "initiate an item replacement. " +
                    "Please contact Customer Care."
                ),
                indicator: "orange"
            });
            return;
        }

        if (!eligible(frm)) {
            frappe.msgprint(
                __("This invoice is not currently eligible. " +
                   "Save any changes before continuing.")
            );
            return;
        }

        if (frm.__replacement_eligibility_pending) {
            return;
        }

        frm.__replacement_eligibility_pending = true;

        try {

            const response = await frappe.call({
                method: API + "can_request_replacement",
                type: "GET",
                args: {
                    sales_invoice: invoice_name
                }
            });

            if (
                frm.doc.name !== invoice_name ||
                !eligible(frm)
            ) {
                return;
            }

            if (
                response.message &&
                response.message.allowed
            ) {
                open_replacement_dialog(frm, response.message.remaining);
            } else {
                frappe.msgprint({
                    title: __("Replacement Not Available"),
                    message: response.message && response.message.reason
                        ? frappe.utils.escape_html(response.message.reason)
                        : __(
                        "A replacement cannot be initiated for " +
                        "this invoice. An existing request, " +
                        "company configuration, user permission " +
                        "or invoice eligibility restriction may apply."
                    ),
                    indicator: "orange"
                });
            }

        } finally {

            frm.__replacement_eligibility_pending = false;

        }
    }

    frappe.ui.form.on("Sales Invoice", {

        refresh(frm) {

            frm.remove_custom_button(BUTTON);

            if (button_visible(frm)) {

                frm.add_custom_button(
                    BUTTON,
                    () => request_replacement(frm)
                );

            }

        }

    });

})();
