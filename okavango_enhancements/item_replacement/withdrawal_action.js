frappe.ui.form.on("Okavango Item Replacement", {
    refresh(frm) {
        const label = __("Withdraw Replacement");

        frm.remove_custom_button(label);

        if (
            frm.doc.replacement_status === "Cancelled" &&
            frm.doc.withdrawn_by
        ) {
            frm.set_intro(
                __("This replacement was withdrawn before stock posting. The original invoice hold has been released."),
                "orange"
            );
            return;
        }

        if (
            frm.is_new() ||
            frm.is_dirty() ||
            frm.doc.docstatus !== 0 ||
            frm.doc.replacement_status !== "Pending Stores"
        ) {
            return;
        }

        const name = frm.doc.name;
        const modified = frm.doc.modified;

        frappe.call({
            method: "okavango_enhancements.item_replacement.withdrawal.can_withdraw",
            type: "GET",
            args: {
                request_name: name
            },
            callback(response) {
                if (
                    frm.doc.name !== name ||
                    frm.doc.modified !== modified ||
                    frm.is_dirty() ||
                    frm.doc.replacement_status !== "Pending Stores" ||
                    !response.message ||
                    !response.message.allowed
                ) {
                    return;
                }

                frm.add_custom_button(label, () => {
                    open_withdrawal_dialog(frm);
                });
            }
        });
    }
});

function open_withdrawal_dialog(frm) {
    const name = frm.doc.name;
    const modified = frm.doc.modified;

    let busy = false;

    const dialog = new frappe.ui.Dialog({
        title: __("Withdraw Replacement"),
        fields: [
            {
                fieldname: "notice",
                fieldtype: "HTML",
                options: `
                    <div class="alert alert-warning">
                        This action withdraws the pending
                        replacement and releases the original
                        invoice hold. No stock will be posted.
                        Any linked unsubmitted Stock Entry
                        will be retained as a locked draft.
                    </div>
                `
            },
            {
                fieldname: "reason",
                label: __("Withdrawal Reason"),
                fieldtype: "Small Text",
                reqd: 1
            },
            {
                fieldname: "no_physical_handover",
                label: __("I confirm that no replacement stock has been physically handed over."),
                fieldtype: "Check",
                default: 0,
                reqd: 1
            }
        ],
        primary_action_label: __("Confirm Withdrawal"),

        async primary_action(values) {
            if (busy) {
                return;
            }

            if (
                frm.doc.name !== name ||
                frm.doc.modified !== modified ||
                frm.is_dirty()
            ) {
                frappe.msgprint(
                    __("The replacement has changed. Reload the form.")
                );
                return;
            }

            const reason = String(
                values.reason || ""
            ).trim();

            if (
                reason.length < 8 ||
                reason.length > 1000
            ) {
                frappe.msgprint(
                    __("Provide a reason of 8 to 1000 characters.")
                );
                return;
            }

            if (!values.no_physical_handover) {
                frappe.msgprint(
                    __("Confirm that no physical handover occurred.")
                );
                return;
            }

            busy = true;

            dialog.get_primary_btn().prop(
                "disabled", true
            );

            try {
                const response = await frappe.call({
                    method: "okavango_enhancements.item_replacement.withdrawal.withdraw_replacement",
                    type: "POST",
                    args: {
                        request_name: name,
                        expected_modified: modified,
                        reason: reason,
                        no_physical_handover: 1
                    },
                    freeze: true,
                    freeze_message: __("Withdrawing replacement...")
                });

                const result = response.message;

                if (
                    result &&
                    result.replacement_status === "Cancelled" &&
                    result.fulfilment_hold_released
                ) {
                    dialog.hide();

                    frappe.show_alert({
                        message: __("Replacement withdrawn successfully."),
                        indicator: "green"
                    });

                    await frm.reload_doc();
                }
            } catch (error) {
                console.error(
                    "Replacement withdrawal failed.",
                    error
                );
            } finally {
                busy = false;

                dialog.get_primary_btn().prop(
                    "disabled", false
                );
            }
        }
    });

    dialog.show();
}
