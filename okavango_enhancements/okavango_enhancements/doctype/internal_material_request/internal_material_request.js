const IMR_API = "okavango_enhancements.imr.api";
const IMR_APPROVED = "Approved – Stock Posted";
const esc = value => frappe.utils.escape_html(
    String(value == null ? "" : value)
);

frappe.ui.form.on("Internal Material Request", {

    setup(frm) {
        frm.set_query("employee", () => ({
            filters: {company: ["in", ["Okavango Foods Limited", "Okavango Catering Limited"]], status: "Active"}
        }));
        frm.set_query("request_purpose", () => ({
            query: IMR_API + ".get_available_request_purposes"
        }));
    },

    onload(frm) {
        frm.set_query("item_code", "items", () => ({
            filters: {
                disabled: 0,
                is_stock_item: 1
            }
        }));

        frm.set_query("uom", "items", (doc, cdt, cdn) => {
            const row = locals[cdt][cdn];

            return {
                filters: {
                    name: [
                        "in",
                        (frm.__imr_uoms || {})[row.item_code]
                        || [row.stock_uom || ""]
                    ]
                }
            };
        });

        if (frm.is_new()) {
            const selected = frm.doc.employee || null;
            frappe.call({
                method: IMR_API + ".get_request_context",
                args: {employee_name: selected},
                callback: r => {
                    if (r.message && frm.is_new() && (frm.doc.employee || null) === selected) {
                        frm.set_value(r.message);
                    }
                }
            });
        }

        if (
            frm.doc.docstatus === 0 &&
            frm.doc.workflow_state === "Draft" &&
            (frm.doc.requested_by === frappe.session.user ||
                (frappe.session.user === "Administrator" && frm.doc.created_by === "Administrator"))
        ) {
            (frm.doc.items || [])
                .filter(r => r.item_code)
                .forEach(row => load_imr_item(frm, row, false));
        }
    },

    employee(frm) {
        if (!frm.is_new() || frappe.session.user !== "Administrator") return;
        const selected = frm.doc.employee || null;
        frappe.call({
            method: IMR_API + ".get_request_context",
            args: {employee_name: selected},
            callback: r => {
                if (!r.message || !frm.is_new() || (frm.doc.employee || null) !== selected) return;
                const data = {...r.message};
                delete data.employee;
                frm.set_value(data);
                (frm.doc.items || []).filter(row => row.item_code)
                    .forEach(row => load_imr_item(frm, row, false));
            }
        });
    },

    refresh(frm) {
        const roles = frappe.user_roles;
        const user = frappe.session.user;

        frm.set_df_property("employee", "read_only",
            !(frm.is_new() && user === "Administrator"));

        const pending =
            frm.doc.workflow_state === "Pending Approval";

        const approved =
            frm.doc.docstatus === 1 &&
            frm.doc.workflow_state === IMR_APPROVED;

        const editable =
            frm.is_new() ||
            (
                frm.doc.docstatus === 0 &&
                frm.doc.workflow_state === "Draft" &&
                (frm.doc.requested_by === user ||
                    (user === "Administrator" && frm.doc.created_by === user))
            );

        [
            "required_date",
            "request_purpose",
            "beneficiary",
            "justification",
            "supporting_document",
            "items"
        ].forEach(field => {
            frm.set_df_property(
                field,
                "read_only",
                !editable
            );
        });

        frm.set_df_property(
            "rejection_reason",
            "read_only",
            !(
                pending &&
                roles.includes("IMR Approver") &&
                frm.doc.requested_by !== user && frm.doc.created_by !== user
            )
        );

        frm.set_df_property(
            "cancellation_reason",
            "read_only",
            !(
                approved &&
                roles.includes("IMR Canceller") &&
                frm.doc.fulfilment_status ===
                    "Awaiting Physical Issue"
            )
        );

        if (!approved) return;

        if (user !== "Administrator" && roles.includes("IMR Stores Officer")) {

            frm.add_custom_button(
                __("Picking List"),
                () => frappe.call({
                    method: IMR_API + ".get_picking_list",
                    args: {
                        name: frm.doc.name
                    },
                    callback: r => {
                        if (!r.message) return;

                        const rows = r.message.map(item => {

                            const batches = (item.batches || [])
                                .map(b => [
                                    esc(b.batch_no),
                                    esc(b.serial_no),
                                    esc(b.qty),
                                    esc(b.expiry_date)
                                ].filter(Boolean).join(" · "))
                                .join("<br>");

                            return '<tr><td>' +
                                esc(item.item_code) + ' — ' +
                                esc(item.item_name) +
                                '</td><td>' +
                                esc(item.qty) + ' ' +
                                esc(item.uom) +
                                '</td><td>' +
                                esc(item.stock_qty) + ' ' +
                                esc(item.stock_uom) +
                                '</td><td>' +
                                esc(item.warehouse) +
                                '</td><td>' +
                                batches +
                                '</td></tr>';

                        }).join("");

                        const dialog = new frappe.ui.Dialog({
                            title: __("Approved picking list"),
                            size: "extra-large",
                            fields: [
                                {
                                    fieldtype: "HTML",
                                    fieldname: "picking"
                                }
                            ]
                        });

                        dialog.fields_dict.picking.$wrapper.html(
                            '<table class="table table-bordered">' +
                            '<thead><tr>' +
                            '<th>Item</th>' +
                            '<th>Requested</th>' +
                            '<th>Stock Qty</th>' +
                            '<th>Warehouse</th>' +
                            '<th>Batch / Serial / Qty / Expiry</th>' +
                            '</tr></thead><tbody>' +
                            rows +
                            '</tbody></table>'
                        );

                        dialog.show();
                    }
                })
            );

            if (
                frm.doc.fulfilment_status ===
                "Awaiting Physical Issue"
            ) {
                frm.add_custom_button(
                    __("Confirm Items Issued"),
                    () => frappe.prompt([
                        {
                            label: __(
                                "All quantities and allocated batches have been physically released"
                            ),
                            fieldname: "confirmed",
                            fieldtype: "Check",
                            reqd: 1
                        },
                        {
                            label: __("Issue Confirmation"),
                            fieldname: "remarks",
                            fieldtype: "Small Text",
                            reqd: 1
                        }
                    ], v => {

                        if (!v.confirmed) {
                            return frappe.msgprint(
                                __("Confirm the full physical issue.")
                            );
                        }

                        frappe.call({
                            method: IMR_API + ".confirm_issue",
                            args: {
                                name: frm.doc.name,
                                remarks: v.remarks
                            },
                            freeze: true,
                            callback: r => {
                                if (!r.exc) frm.reload_doc();
                            }
                        });

                    }, __("Physical Issue"), __("Confirm"))
                );
            }
        }

        if (
            frm.doc.requested_by === user &&
            frm.doc.fulfilment_status === "Issued" &&
            roles.includes("IMR Requester")
        ) {
            frm.add_custom_button(
                __("Acknowledge Receipt"),
                () => frappe.confirm(
                    __("Have you received all requested items?"),
                    () => {
                        frappe.call({
                            method: IMR_API + ".acknowledge_receipt",
                            args: {
                                name: frm.doc.name
                            },
                            freeze: true,
                            callback: r => {
                                if (!r.exc) frm.reload_doc();
                            }
                        });
                    }
                )
            );
        }
    }
});


function load_imr_item(frm, row, reset) {
    const code = row.item_code;

    if (!code) return;

    frappe.call({
        method: IMR_API + ".get_item_defaults",
        args: {
            item_code: code, employee_name: frm.doc.employee || null
        },
        callback: r => {

            if (
                !r.message ||
                !locals[row.doctype] ||
                !locals[row.doctype][row.name] ||
                row.item_code !== code
            ) {
                return;
            }

            frm.__imr_uoms = frm.__imr_uoms || {};
            frm.__imr_uoms[code] = r.message.uoms;

            if (reset) {
                frappe.model.set_value(
                    row.doctype,
                    row.name,
                    "item_name",
                    r.message.item_name
                );

                frappe.model.set_value(
                    row.doctype,
                    row.name,
                    "stock_uom",
                    r.message.stock_uom
                );

                frappe.model.set_value(
                    row.doctype,
                    row.name,
                    "uom",
                    r.message.stock_uom
                );
            }
        }
    });
}


frappe.ui.form.on("Internal Material Request Item", {

    item_code(frm, cdt, cdn) {
        load_imr_item(
            frm,
            locals[cdt][cdn],
            true
        );
    }

});
