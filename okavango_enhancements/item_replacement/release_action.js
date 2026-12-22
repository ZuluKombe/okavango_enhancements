(() => {
    const API =
        "okavango_enhancements.item_replacement.dispatch_api.";

    const BUTTON = __("Release for Dispatch");

    function eligible(frm) {
        return (
            !frm.is_new() &&
            !frm.is_dirty() &&
            frm.doc.docstatus === 0 &&
            frm.doc.replacement_status === "Completed" &&
            frm.doc.fulfilment_status === "Not Released"
        );
    }

    frappe.ui.form.on("Okavango Item Replacement", {

        refresh(frm) {

            frm.remove_custom_button(BUTTON);

            if (!eligible(frm)) {
                return;
            }

            const name = frm.doc.name;
            const modified = frm.doc.modified;

            frappe.call({
                method: API + "can_release",
                type: "GET",
                args: {
                    request_name: name
                },
                callback(response) {

                    if (
                        !eligible(frm) ||
                        frm.doc.name !== name ||
                        frm.doc.modified !== modified ||
                        !response.message ||
                        !response.message.allowed
                    ) {
                        return;
                    }

                    frm.add_custom_button(BUTTON, () => {

                        if (
                            !eligible(frm) ||
                            frm.doc.name !== name ||
                            frm.doc.modified !== modified
                        ) {
                            return;
                        }

                        const dialog = new frappe.ui.Dialog({
                            title: __("Release for Dispatch"),

                            fields: [
                                {
                                    fieldname: "instructions",
                                    fieldtype: "HTML",
                                    options:
                                        "<p>Confirm that the correct replacement " +
                                        "items have been physically packed " +
                                        "and are ready for handover.</p>" +
                                        "<p>No additional stock posting " +
                                        "will be performed.</p>"
                                },
                                {
                                    fieldname: "release_evidence",
                                    label: __("Release Evidence"),
                                    fieldtype: "Small Text",
                                    reqd: 1
                                },
                                {
                                    fieldname: "confirmed",
                                    label: __(
                                        "I have verified the physical " +
                                        "replacement items"
                                    ),
                                    fieldtype: "Check",
                                    reqd: 1
                                }
                            ],

                            primary_action_label: __("Release"),

                            async primary_action(values) {

                                if (
                                    frm.__release_processing ||
                                    !eligible(frm) ||
                                    frm.doc.name !== name ||
                                    frm.doc.modified !== modified
                                ) {
                                    return;
                                }

                                if (!Number(values.confirmed)) {
                                    frappe.msgprint(
                                        __("Confirm physical verification.")
                                    );
                                    return;
                                }

                                const evidence = String(
                                    values.release_evidence || ""
                                ).trim();

                                if (
                                    evidence.length < 8 ||
                                    evidence.length > 1000
                                ) {
                                    frappe.msgprint(
                                        __("Provide a clear release reference.")
                                    );
                                    return;
                                }

                                frm.__release_processing = true;

                                dialog.get_primary_btn().prop(
                                    "disabled", true
                                );

                                try {

                                    const response = await frappe.call({
                                        method: API + "release_replacement",
                                        type: "POST",
                                        freeze: true,
                                        freeze_message: __(
                                            "Preparing fulfilment manifest..."
                                        ),
                                        args: {
                                            request_name: name,
                                            expected_modified: modified,
                                            release_evidence: evidence
                                        }
                                    });

                                    if (
                                        response.message &&
                                        response.message.fulfilment_status
                                            === "Ready for Dispatch"
                                    ) {

                                        dialog.hide();

                                        frappe.show_alert({
                                            message: __(
                                                "Replacement released for Dispatch."
                                            ),
                                            indicator: "green"
                                        }, 7);

                                        await frm.reload_doc();
                                    }

                                } finally {

                                    frm.__release_processing = false;

                                    dialog.get_primary_btn().prop(
                                        "disabled", false
                                    );
                                }
                            }
                        });

                        dialog.show();
                    });
                }
            });
        }
    });
})();
