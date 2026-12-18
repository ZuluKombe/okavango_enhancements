frappe.ui.form.on("Rename Tool", {
    refresh(frm) {
        frm.trigger("setup_customer_duplicate_scan");
    },

    select_doctype(frm) {
        frm.trigger("setup_customer_duplicate_scan");
    },

    setup_customer_duplicate_scan(frm) {
        frm.remove_custom_button(
            __("Scan Customer Duplicates")
        );

        if (
            frappe.session.user !== "Administrator" ||
            frm.doc.select_doctype !== "Customer" ||
            window.location.hostname !==
                "okavango-staging.fsn.frappe.cloud"
        ) {
            return;
        }

        frm.add_custom_button(
            __("Scan Customer Duplicates"),
            () => frm.trigger("scan_customer_duplicates")
        );
    },

    async scan_customer_duplicates(frm) {
        const response = await frappe.call({
            method:
                "okavango_enhancements.customer_duplicate_scan.scan",
            type: "POST",
            freeze: true,
            freeze_message: __("Scanning customer records...")
        });

        const data = response.message;

        if (!data) {
            return;
        }

        const escape = value =>
            frappe.utils.escape_html(String(value ?? ""));

        const dialog = new frappe.ui.Dialog({
            title: __("Customer Duplicate Scan"),
            size: "extra-large",
            fields: [
                {
                    fieldtype: "HTML",
                    fieldname: "results"
                }
            ]
        });

        const rows = data.groups.map(group => `
            <tr>
                <td>${escape(group.phone)}</td>
                <td>${escape(group.destination)}</td>
                <td>${group.sources.map(escape).join("<br>")}</td>
                <td>${escape(group.status)}</td>
                <td>${group.reasons.map(escape).join("<br>")}</td>
            </tr>
        `).join("");

        dialog.fields_dict.results.$wrapper.html(`
            <div class="row">
                <div class="col-sm-4">
                    <h4>${escape(data.total_customers)}</h4>
                    Total Customers
                </div>
                <div class="col-sm-4">
                    <h4>${escape(data.duplicate_groups)}</h4>
                    Duplicate Groups
                </div>
                <div class="col-sm-4">
                    <h4>${escape(data.customers_involved)}</h4>
                    Customers Involved
                </div>
                <div class="col-sm-4">
                    <h4>${escape(data.eligible_operations)}</h4>
                    Candidate Merges
                </div>
                <div class="col-sm-4">
                    <h4>${escape(data.review_groups)}</h4>
                    Groups Requiring Review
                </div>
                <div class="col-sm-4">
                    <h4>${escape(data.customers_without_valid_phone)}</h4>
                    Without Valid Mobile
                </div>
            </div>

            <hr>

            <p class="text-muted">
                Read-only preview. No customers have been merged.
            </p>

            <div style="max-height:450px;overflow:auto">
                <table class="table table-bordered table-sm">
                    <thead>
                        <tr>
                            <th>Phone</th>
                            <th>Destination ID</th>
                            <th>Source IDs</th>
                            <th>Status</th>
                            <th>Review Reasons</th>
                        </tr>
                    </thead>
                    <tbody>${rows}</tbody>
                </table>
            </div>
        `);

        dialog.show();
    }
});
frappe.ui.form.on("Rename Tool", {
    refresh(frm) {
        frm.trigger("setup_customer_duplicate_scan");
    },

    select_doctype(frm) {
        frm.trigger("setup_customer_duplicate_scan");
    },

    setup_customer_duplicate_scan(frm) {
        frm.remove_custom_button(
            __("Scan Customer Duplicates")
        );

        if (
            frappe.session.user !== "Administrator" ||
            frm.doc.select_doctype !== "Customer" ||
            window.location.hostname !==
                "okavango-staging.fsn.frappe.cloud"
        ) {
            return;
        }

        frm.add_custom_button(
            __("Scan Customer Duplicates"),
            () => frm.trigger("scan_customer_duplicates")
        );
    },

    async scan_customer_duplicates(frm) {
        const response = await frappe.call({
            method:
                "okavango_enhancements.customer_duplicate_scan.scan",
            type: "POST",
            freeze: true,
            freeze_message: __("Scanning customer records...")
        });

        const data = response.message;

        if (!data) return;

        const escape = value =>
            frappe.utils.escape_html(String(value ?? ""));

        const dialog = new frappe.ui.Dialog({
            title: __("Customer Duplicate Scan V2.1"),
            size: "extra-large",
            fields: [
                {
                    fieldtype: "HTML",
                    fieldname: "results"
                }
            ]
        });

        const rows = data.groups.map((group, index) => {
            const candidate = group.status === "Candidate";

            const customers = group.customers.map(c => `
                <div style="margin-bottom:6px">
                    <strong>${escape(c.customer_name)}</strong>
                    <br>
                    <small>${escape(c.id)}</small>
                    <br>
                    <small>${escape(c.customer_type)}</small>
                    ${c.has_tax_id ? " | Tax ID" : ""}
                    ${c.disabled ? " | Disabled" : ""}
                    ${c.id === group.destination
                        ? " | KEEP"
                        : " | MERGE"}
                </div>
            `).join("");

            return `
                <tr>
                    <td>
                        <input type="checkbox"
                            class="duplicate-select"
                            data-index="${index}"
                            ${candidate ? "" : "disabled"}>
                    </td>
                    <td>${escape(group.phone)}</td>
                    <td>${customers}</td>
                    <td>${escape(group.destination)}</td>
                    <td>${group.sources.length}</td>
                    <td>
                        ${escape(group.status)}
                        <br>
                        ${group.reasons.map(escape).join("<br>")}
                    </td>
                </tr>
            `;
        }).join("");

        const wrapper =
            dialog.fields_dict.results.$wrapper;

        wrapper.html(`
            <div class="row">
                <div class="col-sm-4">
                    <h4>${escape(data.total_customers)}</h4>
                    Total Customers
                </div>
                <div class="col-sm-4">
                    <h4>${escape(data.duplicate_groups)}</h4>
                    Duplicate Groups
                </div>
                <div class="col-sm-4">
                    <h4>${escape(data.eligible_operations)}</h4>
                    Candidate Merges
                </div>
                <div class="col-sm-4">
                    <h4>${escape(data.customers_involved)}</h4>
                    Customers Involved
                </div>
                <div class="col-sm-4">
                    <h4>${escape(data.review_groups)}</h4>
                    Review Required
                </div>
                <div class="col-sm-4">
                    <h4>${escape(data.customers_without_valid_phone)}</h4>
                    Without Valid Mobile
                </div>
            </div>

            <hr>

            <p class="text-muted">
                Review customer identities before selecting groups.
                Matching phone numbers alone do not prove identity.
                No customers will be merged by this preview.
            </p>

            <p>
                Selected Groups:
                <strong class="selected-groups">0</strong>
                &nbsp; | &nbsp;
                Merge Operations:
                <strong class="selected-operations">0</strong>
                &nbsp; | &nbsp;
                Estimated Batches:
                <strong class="selected-batches">0</strong>
            </p>

            <button class="btn btn-default btn-sm clear-selection">
                Clear Selection
            </button>

            <div style="max-height:450px;overflow:auto;margin-top:10px">
                <table class="table table-bordered table-sm">
                    <thead>
                        <tr>
                            <th>Select</th>
                            <th>Phone</th>
                            <th>Customers</th>
                            <th>Keep Customer</th>
                            <th>Merges</th>
                            <th>Status</th>
                        </tr>
                    </thead>
                    <tbody>${rows}</tbody>
                </table>
            </div>
        `);

        function get_selected() {
            return wrapper
                .find(".duplicate-select:checked")
                .toArray()
                .map(element =>
                    data.groups[Number(element.dataset.index)]
                )
                .filter(group =>
                    group && group.status === "Candidate"
                );
        }

        function update_counts() {
            const selected = get_selected();

            const operations = selected.reduce(
                (total, group) =>
                    total + group.sources.length,
                0
            );

            wrapper.find(".selected-groups")
                .text(selected.length);

            wrapper.find(".selected-operations")
                .text(operations);

            wrapper.find(".selected-batches")
                .text(Math.ceil(operations / 500));
        }

        wrapper.on(
            "change",
            ".duplicate-select",
            update_counts
        );

        wrapper.on("click", ".clear-selection", () => {
            wrapper.find(".duplicate-select")
                .prop("checked", false);

            update_counts();
        });

        dialog.set_primary_action(
            __("Approve and Generate CSV"),
            () => {
                const selected = get_selected();

                if (!selected.length) {
                    frappe.msgprint(
                        __("Select at least one duplicate group.")
                    );
                    return;
                }

                const operations = selected.reduce(
                    (total, group) =>
                        total + group.sources.length,
                    0
                );

                frappe.confirm(
                    `Confirm that you have reviewed
                    ${selected.length} duplicate groups
                    containing ${operations} proposed merges.
                    Generate CSV files only?`,
                    async () => {
                        dialog.get_primary_btn()
                            .prop("disabled", true);

                        try {
                            const approved = {};

                            selected.forEach(group => {
                                approved[group.phone] = {
                                    destination: group.destination,
                                    sources: group.sources,
                                    customers: group.customers
                                };
                            });

                            const result = await frappe.call({
                                method:
                                    "okavango_enhancements.customer_duplicate_scan.generate_batches",
                                type: "POST",
                                args: {
                                    selected_phones: JSON.stringify(
                                        selected.map(g => g.phone)
                                    ),
                                    approved_groups: JSON.stringify(
                                        approved
                                    )
                                },
                                freeze: true,
                                freeze_message:
                                    __("Validating approved groups...")
                            });

                            if (result.message) {
                                show_batches(result.message);
                            }
                        } finally {
                            dialog.get_primary_btn()
                                .prop("disabled", false);
                        }
                    }
                );
            }
        );

        function show_batches(result) {
            const batch_dialog = new frappe.ui.Dialog({
                title: __("Approved Customer Merge Batches"),
                size: "large",
                fields: [
                    {
                        fieldtype: "HTML",
                        fieldname: "files"
                    }
                ]
            });

            const files = result.batches.map((batch, index) => `
                <tr>
                    <td>${escape(batch.batch_number)}</td>
                    <td>${escape(batch.filename)}</td>
                    <td>${escape(batch.operations)}</td>
                    <td>
                        <button class="btn btn-primary btn-sm download-batch"
                            data-index="${index}">
                            Download CSV
                        </button>
                    </td>
                </tr>
            `).join("");

            const file_wrapper =
                batch_dialog.fields_dict.files.$wrapper;

            file_wrapper.html(`
                <h4>
                    ${escape(result.total_operations)} operations
                    in ${escape(result.total_batches)} batches
                </h4>

                <p>
                    Upload one batch at a time using the
                    native Rename Tool. Verify completion
                    before uploading the next batch.
                </p>

                <table class="table table-bordered">
                    <thead>
                        <tr>
                            <th>Batch</th>
                            <th>File</th>
                            <th>Operations</th>
                            <th>Action</th>
                        </tr>
                    </thead>
                    <tbody>${files}</tbody>
                </table>
            `);

            file_wrapper.on(
                "click",
                ".download-batch",
                function () {
                    const batch = result.batches[
                        Number(this.dataset.index)
                    ];

                    if (!batch) return;

                    const blob = new Blob(
                        [batch.csv_content],
                        {type: "text/csv;charset=utf-8"}
                    );

                    const url = URL.createObjectURL(blob);
                    const link = document.createElement("a");

                    link.href = url;
                    link.download = batch.filename;

                    document.body.appendChild(link);
                    link.click();
                    link.remove();

                    setTimeout(
                        () => URL.revokeObjectURL(url),
                        1000
                    );
                }
            );

            batch_dialog.show();
        }

        dialog.show();
    }
});