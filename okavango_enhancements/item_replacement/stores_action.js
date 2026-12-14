(() => {
    const API =
        "okavango_enhancements.item_replacement.stores_action.";

    const BUTTON = __("Complete Stock Replacement");

    function eligible(frm) {
        return (
            !frm.is_new() &&
            !frm.is_dirty() &&
            frm.doc.docstatus === 0 &&
            frm.doc.replacement_status === "Pending Stores" &&
            Number(frm.doc.physical_verification_complete) === 1
        );
    }

    frappe.ui.form.on("Okavango Item Replacement", {
        refresh(frm) {

            frm.remove_custom_button(BUTTON);
            if (frm.doc.replacement_status === "Pending Stores") {
                const grid = frm.fields_dict.items.grid;
                grid.cannot_add_rows = true;
                grid.cannot_delete_rows = true;
                grid.update_docfield_property("replacement_warehouse", "read_only", frm.doc.stock_entry ? 1 : 0);
                frm.set_intro(frm.doc.stock_entry
                    ? __("Confirm source warehouses on the linked Stock Entry first. Verify each row here.")
                    : __("Select the warehouse and verify each row here. Restoration uses each original warehouse. If stock is unavailable, leave pending or withdraw before posting."), "blue");
            }

            if (!eligible(frm)) {
                return;
            }

            const name = frm.doc.name;
            const modified = frm.doc.modified;

            frappe.call({
                method: API + "can_complete",
                type: "GET",
                args: {
                    request_name: name
                },
                callback(response) {

                    if (
                        frm.doc.name !== name ||
                        frm.doc.modified !== modified ||
                        !eligible(frm) ||
                        !response.message ||
                        !response.message.allowed
                    ) {
                        return;
                    }

                    frm.add_custom_button(BUTTON, () => {

                        if (!eligible(frm)) {
                            return;
                        }

                        frappe.confirm(
                            __(
                                "Confirm that the physical stock and " +
                                "replacement quantities have been verified. " +
                                "The system will post the required stock " +
                                "transactions without changing the original bill. " +
                                "If original goods still need issuing, review and submit " +
                                "the remaining Delivery Note separately before dispatch."
                            ),
                            async () => {

                                if (
                                    frm.__stock_processing ||
                                    !eligible(frm) ||
                                    frm.doc.name !== name ||
                                    frm.doc.modified !== modified
                                ) {
                                    return;
                                }

                                frm.__stock_processing = true;

                                try {

                                    const result = await frappe.call({
                                        method:
                                            API + "complete_stock_replacement",
                                        type: "POST",
                                        freeze: true,
                                        freeze_message: __(
                                            "Processing stock replacement..."
                                        ),
                                        args: {
                                            request_name: name,
                                            expected_modified: modified
                                        }
                                    });

                                    if (
                                        result.message &&
                                        result.message.replacement_status
                                            === "Completed"
                                    ) {

                                        frappe.show_alert({
                                            message: __(
                                                "Stock replacement completed."
                                            ),
                                            indicator: "green"
                                        }, 7);

                                        await frm.reload_doc();
                                        if (result.message.remaining_delivery_note) {
                                            frappe.msgprint(__("Review and submit Delivery Note {0} for the remaining original goods before dispatch.", [
                                                frappe.utils.escape_html(result.message.remaining_delivery_note)
                                            ]));
                                        }
                                    }

                                } finally {

                                    frm.__stock_processing = false;
                                }
                            }
                        );
                    });
                }
            });
        }
    });
})();
