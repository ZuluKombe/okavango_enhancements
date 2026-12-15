frappe.ui.form.on("Okavango Customer Batch", {
    refresh(frm) {
        clearTimeout(frm.batch_timer);
        const doc = frm.doc;
        const panel = frm.fields_dict.preview.$wrapper.empty();
        frm.toggle_enable(["operation", "csv_data"], frm.is_new());
        if (frm.is_new()) {
            frm.enable_save();
            frm.add_custom_button(__("Load CSV"), () => {
                const input = document.createElement("input");
                input.type = "file";
                input.accept = ".csv";
                input.onchange = async () => {
                    const file = input.files[0];
                    if (!file || file.size > 2400000) return frappe.msgprint(__("Select a smaller CSV."));
                    const data = new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer());
                    await frm.set_value("csv_data", data);
                };
                input.click();
            });
            return;
        }
        frm.disable_save();
        if (!doc.payload) return;
        const {rows, customers} = JSON.parse(doc.payload);
        const failures = rows.filter(row => row.result === "Failed");
        const percent = Math.floor(100 * doc.processed / doc.total);
        frm.set_intro(doc.state + " · " + doc.processed + "/" + doc.total +
            " (" + percent + "%) · " + failures.length + " failed", failures.length ? "orange" : "blue");
        const table = $('<table class="table table-bordered">').appendTo(panel);
        const header = $("<tr>").appendTo(table);
        for (const title of ["Source", "Source name", "Destination", "Destination name", "Result", "Details"]) {
            $("<th>").text(__(title)).appendTo(header);
        }
        for (const row of rows) {
            const tr = $("<tr>").appendTo(table);
            for (const value of [row.old, customers[row.old][2], row.new,
                customers[row.new]?.[2] || "", row.result, row.error || row.at || ""]) {
                $("<td>").text(value).appendTo(tr);
            }
        }
        if (failures.length) {
            frm.add_custom_button(__("Download exceptions"), () => {
                const link = document.createElement("a");
                link.href = URL.createObjectURL(new Blob([JSON.stringify(failures, null, 2)],
                    {type: "application/json"}));
                link.download = doc.name + "-exceptions.json";
                link.click();
                setTimeout(() => URL.revokeObjectURL(link.href), 1000);
            });
        }
        if (doc.state === "Running") {
            frm.batch_timer = setTimeout(() => {
                if (cur_frm === frm && frm.doc.name === doc.name && frappe.get_route()[2] === doc.name) {
                    frm.reload_doc();
                }
            }, 10000);
        }
        if (!["Preview", "Running"].includes(doc.state) || frappe.session.user !== "Administrator") return;
        const label = doc.state === "Preview" ? "Approve " + doc.operation : "Resume pending rows";
        frm.add_custom_button(__(label), () => {
            const warning = doc.operation === "Merge"
                ? "Each source will be removed and linked transactions moved to the destination. Verify each pair belongs to the same customer."
                : "Check each new customer ID. Customer Name may also change with the site's naming settings.";
            frappe.prompt({
                fieldtype: "Data", fieldname: "confirmation", reqd: 1,
                label: "Type " + doc.operation + " " + doc.name,
                description: warning
            }, async values => {
                await frappe.call({
                    method: "okavango_enhancements.okavango_enhancements.doctype.okavango_customer_batch.okavango_customer_batch.start",
                    args: {batch: doc.name, confirmation: values.confirmation},
                    freeze: true
                });
                await frm.reload_doc();
            }, __(label), __("Queue batch"));
        });
    }
});
