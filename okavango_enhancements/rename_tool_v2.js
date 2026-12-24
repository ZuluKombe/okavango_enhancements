/*
 * OKAVANGO ENHANCEMENTS
 * Native Rename Tool V2.5.2
 *
 * Customer Duplicate Detection
 * Status Filtering
 * Customer Search
 * Conflict Filtering
 * Bulk Candidate Selection
 * Approved CSV Batch Generation
 *
 * Deployment Scope: Staging and explicitly enabled sites
 */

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
            !["Administrator", "zulukombe@gmail.com"].includes(frappe.session.user) ||
            frm.doc.select_doctype !== "Customer"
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

        const groups = data.groups || [];
        if (data.version !== "2.5.2") {
            frappe.msgprint(__("Backend version mismatch. Refresh after deployment."));
            return;
        }
        const similarity = data.similarity_summary || {};
        const review_similarity = data.review_similarity_summary || {};

        const candidate_groups = groups.filter(
            group => group.status === "Candidate"
        ).length;

        const conflict_reasons = [
            ...new Set(
                groups.flatMap(group => group.reasons || [])
            )
        ].sort();

        const reason_options = conflict_reasons.map(reason => `
            <option value="${escape(reason)}">
                ${escape(reason)}
            </option>
        `).join("");

        const dialog = new frappe.ui.Dialog({
            title: __("Customer Duplicate Scan V2.5.2"),
            size: "extra-large",
            fields: [
                {
                    fieldtype: "HTML",
                    fieldname: "results"
                }
            ]
        });

        const rows = groups.map((group, index) => {
            const candidate = group.status === "Candidate";

            const customers = group.customers.map(c => `
                <div style="margin-bottom:8px">
                    <strong>${escape(c.customer_name)}</strong>
                    <br>
                    <small>${escape(c.id)}</small>
                    <br>
                    <small>${escape(c.customer_type)}</small>

                    ${c.has_tax_id
                        ? " | Tax ID"
                        : ""}

                    ${c.disabled
                        ? " | Disabled"
                        : ""}

                    ${c.id === group.destination
                        ? ' | <span class="text-success">KEEP</span>'
                        : candidate
                            ? ' | <span class="text-danger">MERGE</span>'
                            : ' | <span class="text-warning">REVIEW</span>'}
                </div>
            `).join("");

            return `
                <tr class="duplicate-row"
                    data-index="${index}">

                    <td>
                        <input type="checkbox" class="review-select"
                            aria-label="Select for review" data-index="${index}">
                    </td>
                    <td>
                        <input type="checkbox"
                            aria-label="Select for merge"
                            class="duplicate-select"
                            data-index="${index}"
                            ${candidate ? "" : "disabled"}>
                    </td>

                    <td>${escape(group.phone)}</td>
                    <td>${escape(group.similarity_score)}%<br>${escape(group.similarity_level)}</td>
                    <td><button type="button" class="btn btn-default btn-xs inspect-group" data-index="${index}">View Details</button></td>

                    <td>${customers}</td>

                    <td>${escape(group.destination)}</td>

                    <td>${group.sources.length}</td>

                    <td>
                        <strong class="${
                            candidate
                                ? "text-success"
                                : "text-warning"
                        }">
                            ${escape(group.status)}
                        </strong>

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
                <div class="col-sm-3">
                    <h4>${escape(data.total_customers)}</h4>
                    Total Customers
                </div>

                <div class="col-sm-3">
                    <h4>${escape(data.duplicate_groups)}</h4>
                    Duplicate Groups
                </div>

                <div class="col-sm-3">
                    <h4>${escape(candidate_groups)}</h4>
                    Candidate Groups
                </div>

                <div class="col-sm-3">
                    <h4>${escape(data.eligible_operations)}</h4>
                    Candidate Merges
                </div>

                <div class="col-sm-3">
                    <h4>${escape(data.customers_involved)}</h4>
                    Customers Involved
                </div>

                <div class="col-sm-3">
                    <h4>${escape(data.review_groups)}</h4>
                    Review Required
                </div>

                <div class="col-sm-3">
                    <h4>
                        ${escape(data.customers_without_valid_phone)}
                    </h4>
                    Without Valid Mobile
                </div>

                <div class="col-sm-3">
                    <h4>
                        ${escape(data.customers_with_conflicting_phones)}
                    </h4>
                    Conflicting Phones
                </div>
            </div>

            <hr>

            <p class="text-muted">
                Review customer identities before selecting groups.
                Matching phone numbers and name similarity do not prove identity.
                No customers will be merged by this preview.
            </p>

            <div class="row" style="margin-bottom:15px">

                <div class="col-sm-3">
                    <label>Filter by Status</label>

                    <select class="form-control duplicate-status">

                        <option value="All">
                            All Groups (${groups.length})
                        </option>

                        <option value="Candidate" selected>
                            Candidate (${candidate_groups})
                        </option>

                        <option value="Review Required">
                            Review Required (${escape(data.review_groups)})
                        </option>

                    </select>
                </div>

                <div class="col-sm-5">
                    <label>Search Customer</label>

                    <input type="text"
                        class="form-control duplicate-search"
                        placeholder="Customer name, ID or phone"
                        autocomplete="off">
                </div>

                <div class="col-sm-4">
                    <label>Conflict Reason</label>

                    <select class="form-control duplicate-reason">
                        <option value="">
                            All Reasons
                        </option>

                        ${reason_options}
                    </select>
                </div>

            </div>

            <div class="row" style="margin-bottom:15px">
                <div class="col-sm-4">
                    <label>Name Similarity</label>
                    <select class="form-control duplicate-similarity">
                        <option value="">All Similarities</option>
                        <option value="High">High (85%+)</option>
                        <option value="Moderate">Moderate (60% to below 85%)</option>
                        <option value="Low">Low (below 60%)</option>
                    </select>
                </div>
                <div class="col-sm-8 text-muted">
                    All groups: High ${escape(similarity.High || 0)} | Moderate ${escape(similarity.Moderate || 0)} | Low ${escape(similarity.Low || 0)}<br>
                    Review required: High ${escape(review_similarity.High || 0)} | Moderate ${escape(review_similarity.Moderate || 0)} | Low ${escape(review_similarity.Low || 0)}
                </div>
            </div>
            <div style="margin-bottom:15px">

                <button type="button" class="btn btn-default btn-sm select-all-filtered">
                    Select All Filtered
                </button>
                <button type="button" class="btn btn-default btn-sm export-selected-review">
                    Export Selected for Review
                </button>
                <button type="button" class="btn btn-default btn-sm export-all-filtered">
                    Export All Filtered
                </button>
                <button type="button"
                    class="btn btn-primary btn-sm select-all-candidates">
                    Select All Candidates
                </button>

                <button type="button"
                    class="btn btn-default btn-sm clear-selection">
                    Clear Selection
                </button>

                <button type="button"
                    class="btn btn-default btn-sm reset-filters">
                    Reset Filters
                </button>

            </div>

            <div style="margin-bottom:12px">

                Showing:
                <strong class="visible-groups">0</strong>
                of ${groups.length} groups

                &nbsp; | &nbsp;

                Review Selected: <strong class="review-count">0</strong>
                &nbsp; | &nbsp;
                Merge Selected:
                <strong class="selected-groups">0</strong>

                &nbsp; | &nbsp;

                Merge Operations:
                <strong class="selected-operations">0</strong>

                &nbsp; | &nbsp;

                Estimated Batches:
                <strong class="selected-batches">0</strong>

            </div>

            <div class="review-notice text-warning"
                style="display:none;margin-bottom:10px">

                Review Required groups can be exported for review, but cannot be selected for merging.
                Resolve their conflicts before generating merge CSVs.

            </div>

            <div style="max-height:450px;overflow:auto;margin-top:10px">

                <table class="table table-bordered table-sm">

                    <thead>
                        <tr>
                            <th>Review</th><th>Merge</th>
                            <th>Phone</th><th>Similarity</th><th>Details</th>
                            <th>Customers</th>
                            <th>Keep Customer</th>
                            <th>Merges</th>
                            <th>Status / Reason</th>
                        </tr>
                    </thead>

                    <tbody>
                        ${rows}

                        <tr class="no-matching-groups"
                            style="display:none">

                            <td colspan="9"
                                class="text-center text-muted">

                                No duplicate groups match
                                the selected filters.

                            </td>
                        </tr>
                    </tbody>

                </table>
            </div>
        `);

        /*
         * Search normalization
         */

        function normalize_search_phone(value) {
            let digits = String(value || "")
                .replace(/\D/g, "");

            if (digits.startsWith("00260")) {
                digits = digits.slice(2);
            }

            if (
                digits.length === 10 &&
                digits.startsWith("0")
            ) {
                digits = "260" + digits.slice(1);
            } else if (digits.length === 9) {
                digits = "260" + digits;
            }

            return digits;
        }

        /*
         * Selection helpers
         */

        let visible_indexes = new Set();

        function get_selected() {
            return wrapper
                .find(".duplicate-select:checked:not(:disabled)")
                .toArray()
                .filter(element =>
                    visible_indexes.has(
                        Number(element.dataset.index)
                    )
                )
                .map(element =>
                    groups[Number(element.dataset.index)]
                )
                .filter(group =>
                    group && group.status === "Candidate"
                );
        }

        function get_review_selected() {
            return wrapper.find(".review-select:checked").toArray()
                .map(el => Number(el.dataset.index))
                .filter(index => visible_indexes.has(index))
                .map(index => groups[index]);
        }

        function update_counts() {
            const review = get_review_selected();
            wrapper.find(".review-count").text(review.length);
            wrapper.find(".export-selected-review").prop("disabled", !review.length);
            wrapper.find(".select-all-filtered, .export-all-filtered")
                .prop("disabled", !visible_indexes.size);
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

            dialog.get_primary_btn().prop(
                "disabled",
                selected.length === 0
            );
        }

        /*
         * Apply status, search and conflict filters
         */

        function apply_filters() {
            const status =
                wrapper.find(".duplicate-status").val();

            const search = String(
                wrapper.find(".duplicate-search").val() || ""
            ).trim().toLowerCase();

            const reason =
                wrapper.find(".duplicate-reason").val();

            const phone_search =
                /^[+0-9\s().-]+$/.test(search)
                    ? normalize_search_phone(search)
                    : "";

            visible_indexes = new Set();

            let eligible_visible = 0;

            wrapper.find(".duplicate-row").each(function () {
                const row = $(this);

                const index = Number(this.dataset.index);

                const group = groups[index];

                if (!group) return;

                const searchable = [
                    group.phone,
                    group.destination,
                    ...group.sources,
                    ...group.customers.flatMap(c => [
                        c.customer_name,
                        c.id,
                        c.customer_type
                    ])
                ].join(" ").toLowerCase();

                const group_phone =
                    normalize_search_phone(group.phone);

                const matches_search =
                    !search ||
                    searchable.includes(search) ||
                    (
                        phone_search &&
                        group_phone.includes(phone_search)
                    );

                const matches_status =
                    status === "All" ||
                    group.status === status;

                const matches_reason =
                    !reason ||
                    group.reasons.includes(reason);

                const level = wrapper.find(".duplicate-similarity").val();
                const matches =
                    (!level || group.similarity_level === level) &&
                    matches_status &&
                    matches_search &&
                    matches_reason;

                row.toggle(matches);

                if (matches) {
                    visible_indexes.add(index);

                    if (group.status === "Candidate") {
                        eligible_visible++;
                    }
                } else {
                    row.find(".duplicate-select, .review-select")
                        .prop("checked", false);
                }
            });

            wrapper.find(".visible-groups")
                .text(visible_indexes.size);

            wrapper.find(".no-matching-groups")
                .toggle(visible_indexes.size === 0);

            wrapper.find(".review-notice")
                .toggle(status === "Review Required");

            wrapper.find(".select-all-candidates")
                .prop("disabled", eligible_visible === 0);

            update_counts();
        }

        /*
         * Filter events
         */

        wrapper.on(
            "change",
            ".duplicate-status",
            () => {
                wrapper.find(".duplicate-reason").val("");

                apply_filters();
            }
        );

        wrapper.on(
            "change",
            ".duplicate-reason",
            () => {
                const reason =
                    wrapper.find(".duplicate-reason").val();

                if (reason) {
                    wrapper.find(".duplicate-status")
                        .val("Review Required");
                }

                apply_filters();
            }
        );

        wrapper.on(
            "input",
            ".duplicate-search",
            apply_filters
        );

        wrapper.on(
            "change",
            ".duplicate-select, .review-select",
            update_counts
        );

        wrapper.on("change", ".duplicate-similarity", apply_filters);
        wrapper.on("click", ".inspect-group", async function () {
            const group = groups[Number(this.dataset.index)];
            if (!group) return;
            const response = await frappe.call({
                method: "okavango_enhancements.customer_duplicate_scan.inspect_group",
                type: "POST", args: {phone: group.phone}, freeze: true,
                freeze_message: __("Inspecting customer transactions...")
            });
            const detail = response.message;
            if (!detail) return;
            const inspection = new frappe.ui.Dialog({
                title: __("Customer Transaction Inspection"), size: "extra-large",
                fields: [{fieldtype: "HTML", fieldname: "details"}]
            });
            const fields = [
                ["Customer ID", "id"], ["Customer Name", "customer_name"],
                ["Customer Type", "customer_type"], ["Customer Group", "customer_group"],
                ["Territory", "territory"], ["Created", "creation"], ["Modified", "modified"],
                ["Tax ID present", "has_tax_id"], ["Disabled", "disabled"],
                ["Sales Invoices", "sales_invoices"], ["Sales Orders", "sales_orders"],
                ["Payment Entries", "payment_entries"], ["Delivery Notes", "delivery_notes"],
                ["Suggested destination", "suggested_destination"]
            ];
            const rows = fields.map(([label, key]) => `<tr><th>${escape(label)}</th>${detail.customers.map(c => `<td>${escape(["has_tax_id", "disabled", "suggested_destination"].includes(key) ? (c[key] ? "Yes" : "No") : c[key])}</td>`).join("")}</tr>`).join("");
            inspection.fields_dict.details.$wrapper.html(`
                <p>${escape(detail.phone)} | ${escape(detail.status)} | ${escape(detail.similarity_score)}% (${escape(detail.similarity_level)})</p>
                <p>${escape(detail.reasons.join("; "))}</p>
                <p class="text-muted">Fresh read-only inspection. Counts are submitted documents across companies, not unique sales. Rescan before approval if records changed.</p>
                <div style="overflow:auto"><table class="table table-bordered">${rows}</table></div>`);
            inspection.show();
        });
        // Review exports are deliberately separate from merge selections.
        function review_csv_cell(value) {
            let text = String(value ?? "");
            // Prevent spreadsheet formula interpretation.
            if (/^[\s\u0000-\u001f\u007f\u200b-\u200f\ufeff]*[=+@-]/.test(text) || /^[\t\r\n]/.test(text)) {
                text = "'" + text;
            }
            return '"' + text.replace(/"/g, '""') + '"';
        }

        function export_review(selected) {
            if (!selected.length) return;
            const rows = [["Review only - not a merge file", "Group ID", "Phone",
                "Customer ID", "Customer Name", "Customer Type", "Tax ID Present",
                "Disabled", "Last Modified", "Suggested Role", "Suggested Destination",
                "Status", "Conflict Reasons", "Similarity Score", "Similarity Level"]];
            selected.forEach(group => {
                group.customers.forEach(c => rows.push([
                    "REVIEW ONLY", "GROUP-" + (groups.indexOf(group) + 1),
                    group.phone, c.id, c.customer_name, c.customer_type,
                    c.has_tax_id ? "Yes" : "No", c.disabled ? "Yes" : "No",
                    c.modified || "", group.status !== "Candidate" ? "Review" :
                        (c.id === group.destination ? "Suggested keep" : "Suggested source"),
                    group.destination, group.status, group.reasons.join("; "), group.similarity_score, group.similarity_level
                ]));
            });
            const csv = rows.map(row => row.map(review_csv_cell).join(",")).join("\r\n");
            const blob = new Blob(["\ufeff", csv], {type: "text/csv;charset=utf-8"});
            const url = URL.createObjectURL(blob);
            const link = document.createElement("a");
            link.href = url;
            link.download = "customer_duplicate_REVIEW_ONLY_" + new Date().toISOString().slice(0,10) + ".csv";
            document.body.appendChild(link);
            link.click();
            link.remove();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
        }

        wrapper.on("click", ".select-all-filtered", () => {
            wrapper.find(".review-select").each(function () {
                $(this).prop("checked", visible_indexes.has(Number(this.dataset.index)));
            });
            update_counts();
        });
        wrapper.on("click", ".export-selected-review", () => export_review(get_review_selected()));
        wrapper.on("click", ".export-all-filtered", () => export_review(
            Array.from(visible_indexes, index => groups[index])
        ));

        /*
         * Select all filtered candidates
         */

        wrapper.on(
            "click",
            ".select-all-candidates",
            () => {
                wrapper.find(".duplicate-select").each(function () {
                    const index = Number(this.dataset.index);

                    const group = groups[index];

                    const eligible =
                        visible_indexes.has(index) &&
                        group &&
                        group.status === "Candidate" &&
                        !this.disabled;

                    $(this).prop("checked", Boolean(eligible));
                });

                update_counts();
            }
        );

        /*
         * Clear all selections
         */

        wrapper.on(
            "click",
            ".clear-selection",
            () => {
                wrapper.find(".duplicate-select, .review-select")
                    .prop("checked", false);

                update_counts();
            }
        );

        /*
         * Reset filters
         */

        wrapper.on(
            "click",
            ".reset-filters",
            () => {
                wrapper.find(".duplicate-status")
                    .val("Candidate");

                wrapper.find(".duplicate-search")
                    .val("");
                wrapper.find(".duplicate-similarity").val("");

                wrapper.find(".duplicate-reason")
                    .val("");

                wrapper.find(".duplicate-select, .review-select")
                    .prop("checked", false);

                apply_filters();
            }
        );

        /*
         * Approval and CSV generation
         */

        dialog.set_primary_action(
            __("Approve and Generate CSV"),
            () => {
                const selected = get_selected();

                if (!selected.length) {
                    frappe.msgprint(
                        __("Select at least one eligible duplicate group.")
                    );
                    return;
                }

                const operations = selected.reduce(
                    (total, group) =>
                        total + group.sources.length,
                    0
                );

                const estimated_batches =
                    Math.ceil(operations / 500);

                frappe.confirm(
                    `
                    <p>
                        Confirm that you have reviewed all selected
                        customer identities.
                    </p>

                    <p>
                        <strong>Selected Groups:</strong>
                        ${selected.length}
                    </p>

                    <p>
                        <strong>Merge Operations:</strong>
                        ${operations}
                    </p>

                    <p>
                        <strong>Estimated CSV Batches:</strong>
                        ${estimated_batches}
                    </p>

                    <p>
                        Only CSV files will be generated.
                        No customer records will be merged at this stage.
                    </p>

                    <p>
                        Do you approve these selected groups?
                    </p>
                    `,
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
                            update_counts();
                        }
                    }
                );
            }
        );

        /*
         * Display generated CSV batches
         */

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

                    <td>
                        ${escape(batch.batch_number)}
                    </td>

                    <td>
                        ${escape(batch.filename)}
                    </td>

                    <td>
                        ${escape(batch.operations)}
                    </td>

                    <td>
                        <button type="button"
                            class="btn btn-primary btn-sm download-batch"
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
                    Each CSV contains a maximum of
                    500 customer merge operations.
                </p>

                <p class="text-muted">
                    Upload one batch at a time using the
                    native Rename Tool.

                    Verify completion before uploading
                    the next batch.

                    Regenerate the CSV if customer records
                    have changed since approval.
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

                    <tbody>
                        ${files}
                    </tbody>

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
                        {
                            type: "text/csv;charset=utf-8"
                        }
                    );

                    const url = URL.createObjectURL(blob);

                    const link =
                        document.createElement("a");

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

        /*
         * Initialize the dialog with Candidate filter
         */

        dialog.show();

        apply_filters();
    }
});


// Customer-only compatibility backport. Other DocTypes retain native behavior.
frappe.ui.form.on("Rename Tool", {
    refresh(frm) {
        frm.trigger("okavango_background_setup");
    },
    select_doctype(frm) {
        if (frm.doc.select_doctype === "Customer") {
            frm.trigger("okavango_background_setup");
        } else if (frm.__okavango_customer_mode) {
            frm.reload_doc();
        }
    },
    okavango_background_setup(frm) {
        if (frm.doc.select_doctype !== "Customer" ||
            !["Administrator", "zulukombe@gmail.com"].includes(frappe.session.user)) return;
        frm.__okavango_customer_mode = true;
        const wrapper = frm.get_field("rename_log").$wrapper;
        const refresh = async () => {
            if (cur_frm !== frm || frm.doc.select_doctype !== "Customer") return;
            try {
                const r = await frappe.call({
                    method: "okavango_enhancements.rename_background.status"
                });
                const status = r.message.status;
                const active = ["queued", "started", "deferred", "scheduled"].includes(status);
                wrapper.empty().append($("<p>").append($("<strong>").text(__("Bulk Rename Jobs"))));
                for (const state of ["queued", "started", "finished", "failed"]) {
                    wrapper.append($("<p>").text(__(state.charAt(0).toUpperCase() + state.slice(1)) + ": " + Number(status === state)));
                }
                wrapper.append($("<p>").text(__("Latest customer batch status: ") + status));
                wrapper.append($("<a>").attr("href", "/app/rq-job?queue=long").text(__("View background jobs")));
                frm.page.btn_primary.prop("disabled", active || frm.__okavango_scheduling);
            } catch (e) {
                wrapper.text(__("Unable to verify job status. Do not retry until verified."));
                frm.page.btn_primary.prop("disabled", true);
            }
        };
        frm.page.set_primary_action(__("Rename"), () => {
            if (frm.__okavango_scheduling || !frm.doc.file_to_rename) {
                frappe.msgprint(__("Attach a CSV file first."));
                return;
            }
            frappe.confirm(__("Schedule this customer merge batch? Verify completion before another upload."), async () => {
                frm.__okavango_scheduling = true;
                frm.page.btn_primary.prop("disabled", true);
                try {
                    const r = await frappe.call({
                        method: "okavango_enhancements.rename_background.schedule",
                        type: "POST",
                        args: {file_to_rename: frm.doc.file_to_rename},
                        freeze: true,
                        freeze_message: __("Scheduling background merge...")
                    });
                    frappe.msgprint(__("Scheduled {0} rows. This is not confirmation of completion.", [r.message.rows]));
                } finally {
                    frm.__okavango_scheduling = false;
                    await refresh();
                }
            });
        });
        clearInterval(frm.__okavango_rename_timer);
        frm.__okavango_rename_timer = setInterval(() => {
            if (cur_frm !== frm || frm.doc.select_doctype !== "Customer") {
                clearInterval(frm.__okavango_rename_timer);
                return;
            }
            refresh();
        }, 5000);
        refresh();
    }
});
