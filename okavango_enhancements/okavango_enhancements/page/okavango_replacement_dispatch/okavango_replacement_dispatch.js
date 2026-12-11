frappe.pages["okavango-replacement-dispatch"].on_page_load =
    function(wrapper) {

    const API =
        "okavango_enhancements.item_replacement.dispatch_api.";

    const page = frappe.ui.make_app_page({
        parent: wrapper,
        title: __("Okavango Replacement Dispatch Queue"),
        single_column: true
    });

    const container = $("<div>")
        .addClass("p-3")
        .appendTo(page.main);

    $("<p>")
        .addClass("text-muted")
        .text(__(
            "Confirm physical replacement handover only. " +
            "Stores has already posted the stock transactions."
        ))
        .appendTo(container);

    const status = $("<div>")
        .addClass("mb-3")
        .appendTo(container);

    const queue = $("<div>")
        .appendTo(container);

    const navigation = $("<div>")
        .addClass("d-flex justify-content-between mt-3")
        .appendTo(container);

    let offset = 0;
    let nextOffset = null;
    let sequence = 0;
    let busy = false;

    function showStatus(message) {
        status.empty().text(message);
    }

    function appendCell(row, value) {

        return $("<td>")
            .text(value == null ? "" : String(value))
            .appendTo(row);
    }

    function renderQueue(records) {

        queue.empty();
        navigation.empty();

        if (!records.length) {

            showStatus(__(
                "No replacement requests are currently ready for Dispatch."
            ));

        } else {

            showStatus(
                __("Ready for Dispatch") + ": " + records.length
            );

            const responsive = $("<div>")
                .addClass("table-responsive")
                .appendTo(queue);

            const table = $("<table>")
                .addClass("table table-bordered")
                .appendTo(responsive);

            const heading = $("<tr>")
                .appendTo($("<thead>").appendTo(table));

            [
                "Replacement Request",
                "Original Invoice",
                "Company",
                "Released On",
                "Action"
            ].forEach(label => {

                $("<th>")
                    .text(__(label))
                    .appendTo(heading);
            });

            const body = $("<tbody>").appendTo(table);

            records.forEach(record => {

                const row = $("<tr>").appendTo(body);

                appendCell(row, record.request);
                appendCell(row, record.sales_invoice);
                appendCell(row, record.company);
                appendCell(row, record.released_on);

                const cell = appendCell(row, "");

                $("<button>")
                    .attr("type", "button")
                    .addClass("btn btn-sm btn-primary")
                    .text(__("View Manifest"))
                    .on("click", () => openManifest(record))
                    .appendTo(cell);
            });
        }

        $("<button>")
            .attr("type", "button")
            .addClass("btn btn-default")
            .text(__("Previous"))
            .prop("disabled", offset === 0)
            .on("click", () => {
                loadQueue(Math.max(0, offset - 100));
            })
            .appendTo(navigation);

        $("<button>")
            .attr("type", "button")
            .addClass("btn btn-default")
            .text(__("Next"))
            .prop("disabled", nextOffset === null)
            .on("click", () => {

                if (nextOffset !== null) {
                    loadQueue(nextOffset);
                }
            })
            .appendTo(navigation);
    }

    async function loadQueue(newOffset = 0) {

        const current = ++sequence;

        queue.empty();
        navigation.empty();

        showStatus(__("Loading replacement requests..."));

        try {

            const response = await frappe.call({
                method: API + "dispatch_queue",
                type: "GET",
                args: {
                    offset: newOffset
                }
            });

            if (current !== sequence) {
                return;
            }

            const data = response.message;

            if (!data || !Array.isArray(data.records)) {
                throw new Error("Invalid queue response");
            }

            offset = newOffset;
            nextOffset = data.next_offset;

            renderQueue(data.records);

        } catch (error) {

            if (current === sequence) {

                queue.empty();
                navigation.empty();

                showStatus(__(
                    "Dispatch Queue is disabled, unavailable " +
                    "or you are not authorised."
                ));
            }
        }
    }

    async function openManifest(record) {

        if (busy) {
            return;
        }

        busy = true;

        const current = sequence;

        try {

            const response = await frappe.call({
                method: API + "get_manifest",
                type: "GET",
                freeze: true,
                args: {
                    request_name: record.request
                }
            });

            if (
                current !== sequence ||
                frappe.get_route()[0] !==
                    "okavango-replacement-dispatch"
            ) {
                return;
            }

            const data = response.message;

            if (
                !data ||
                !data.manifest ||
                data.request !== record.request ||
                data.fulfilment_status !== "Ready for Dispatch"
            ) {
                return;
            }

            showManifest(data);

        } finally {

            busy = false;
        }
    }

    function showManifest(data) {

        const manifest = data.manifest;

        let submitting = false;

        const dialog = new frappe.ui.Dialog({

            title: __("Replacement Handover"),

            fields: [
                {
                    fieldname: "manifest",
                    fieldtype: "HTML"
                },
                {
                    fieldname: "mode",
                    label: __("Handover Method"),
                    fieldtype: "Select",
                    options: "\nDispatched\nPicked Up",
                    reqd: 1
                },
                {
                    fieldname: "handover_reference",
                    label: __("Handover Reference"),
                    fieldtype: "Small Text",
                    reqd: 1
                },
                {
                    fieldname: "confirmed",
                    label: __(
                        "I confirm that the listed replacement " +
                        "items have physically been handed over"
                    ),
                    fieldtype: "Check",
                    reqd: 1
                }
            ],

            primary_action_label: __("Confirm Handover"),

            async primary_action(values) {

                if (
                    submitting ||
                    !["Dispatched", "Picked Up"].includes(values.mode)
                ) {
                    return;
                }

                if (!Number(values.confirmed)) {

                    frappe.msgprint(
                        __("Confirm the physical handover.")
                    );

                    return;
                }

                const reference = String(
                    values.handover_reference || ""
                ).trim();

                if (
                    reference.length < 8 ||
                    reference.length > 1000
                ) {

                    frappe.msgprint(
                        __("Provide a clear handover reference.")
                    );

                    return;
                }

                submitting = true;

                dialog.get_primary_btn().prop(
                    "disabled", true
                );

                try {

                    const response = await frappe.call({
                        method: API + "confirm_dispatch",
                        type: "POST",
                        freeze: true,
                        freeze_message: __(
                            "Recording physical handover..."
                        ),
                        args: {
                            request_name: data.request,
                            expected_modified: data.modified,
                            mode: values.mode,
                            handover_reference: reference
                        }
                    });

                    if (
                        response.message &&
                        response.message.fulfilment_status
                            === values.mode
                    ) {

                        dialog.hide();

                        frappe.show_alert({
                            message: __(
                                "Replacement handover recorded."
                            ),
                            indicator: "green"
                        }, 7);

                        await loadQueue(0);
                    }

                } finally {

                    submitting = false;

                    dialog.get_primary_btn().prop(
                        "disabled", false
                    );
                }
            }
        });

        const content = dialog.fields_dict.manifest.$wrapper;

        content.empty();

        [
            ["Replacement Request", manifest.replacement_request],
            ["Original Invoice", manifest.sales_invoice],
            ["Company", manifest.company],
            ["Customer", manifest.customer],
            ["Stock Entry", manifest.stock_entry],
            ["Released On", manifest.released_on]
        ].forEach(([label, value]) => {

            const line = $("<p>").appendTo(content);

            $("<strong>")
                .text(__(label) + ": ")
                .appendTo(line);

            $("<span>")
                .text(String(value || ""))
                .appendTo(line);
        });

        $("<h5>")
            .text(__("Actual Replacement Items"))
            .appendTo(content);

        const table = $("<table>")
            .addClass("table table-bordered")
            .appendTo(content);

        const header = $("<tr>")
            .appendTo($("<thead>").appendTo(table));

        ["Item", "Quantity", "UOM", "Warehouse"]
            .forEach(label => {

                $("<th>")
                    .text(__(label))
                    .appendTo(header);
            });

        const body = $("<tbody>").appendTo(table);

        manifest.items.forEach(item => {

            const row = $("<tr>").appendTo(body);

            appendCell(row, item.item_code);
            appendCell(row, item.qty);
            appendCell(row, item.uom);
            appendCell(row, item.warehouse);
        });

        $("<div>")
            .addClass("alert alert-info")
            .text(__(
                "Stock already posted by Stores. " +
                "Do not create another Stock Entry or Delivery Note."
            ))
            .appendTo(content);

        dialog.show();
    }

    page.set_primary_action(
        __("Refresh Queue"),
        () => loadQueue(0)
    );

    wrapper.okavango_refresh_dispatch_queue = () => {
        loadQueue(0);
    };
};

frappe.pages["okavango-replacement-dispatch"].on_page_show =
    function(wrapper) {

    if (wrapper.okavango_refresh_dispatch_queue) {
        wrapper.okavango_refresh_dispatch_queue();
    }
};
