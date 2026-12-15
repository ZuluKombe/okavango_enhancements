// Keep the standard handlers for every other document type.
if (frappe.boot.sitename === "okavango-staging.fsn.frappe.cloud" ||
    location.hostname === "okavango-staging.fsn.frappe.cloud") {
    frappe.ui.form.on("Rename Tool", {
        select_doctype(frm) {
            // Re-run ERPNext's refresh first to restore its action when leaving Customer.
            return frm.trigger("refresh");
        },
        refresh(frm) {
            const customer = frm.doc.select_doctype === "Customer";
            const fileField = frm.get_field("file_to_rename");
            frm.toggle_display("file_to_rename", !customer);
            frm.toggle_display("rename_log", !customer);
            if (frm.customerPanel) frm.customerPanel.remove();
            if (!customer) return;

            const panel = $("<div class='form-group'>").insertAfter(fileField.$wrapper);
            frm.customerPanel = panel;
            frm.page.clear_primary_action();
            if (frappe.session.user !== "Administrator") {
                panel.text(__("Customer batches on staging require Administrator access."));
                return;
            }
            const batchType = "Okavango Customer Batch";
            const mode = $("<select class='form-control' aria-label='Operation'>")
                .append("<option>Rename</option><option>Merge</option>");
            $("<label class='control-label'>").text(__("Operation")).appendTo(panel);
            mode.appendTo(panel);
            const help = $("<p class='text-muted mt-2'>").appendTo(panel);
            const input = $("<input type='file' accept='.csv' aria-label='Customer CSV'>").appendTo(panel);
            const history = $("<div class='mt-3'>").appendTo(panel);
            $("<a href='/app/okavango-customer-batch'>").text(__("Customer batch history")).appendTo(history);
            mode.on("change", () => {
                input.val("");
                help.text(mode.val() === "Merge"
                    ? __("No header. Source ID, existing destination ID, 1. Approval removes the source and moves its links.")
                    : __("No header. Current ID, new unused ID. Approval may also change the customer display name."));
            }).trigger("change");
            frm.page.set_primary_action(__("Preview Customer Batch"), async () => {
                const file = input[0].files[0];
                if (!file || !file.name.toLowerCase().endsWith(".csv") || file.size > 6000000) {
                    return frappe.msgprint(__("Select a UTF-8 CSV up to 6 MB with 1 to 5,000 rows."));
                }
                if (frm.previewPending) return;
                frm.previewPending = true;
                const operation = mode.val();
                try {
                    let data;
                    try {
                        data = new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer());
                    } catch {
                        return frappe.msgprint(__("Save the file as UTF-8 CSV and select it again."));
                    }
                    if (frm.customerPanel !== panel || input[0].files[0] !== file || mode.val() !== operation) return;
                    const result = await frappe.call({
                        method: "frappe.client.insert",
                        args: {doc: {doctype: batchType, operation: operation, csv_data: data}},
                        freeze: true,
                        freeze_message: __("Validating customer IDs...")
                    });
                    input.val("");
                    frappe.set_route("Form", batchType, result.message.name);
                } finally {
                    frm.previewPending = false;
                }
            });
        }
    });
}
