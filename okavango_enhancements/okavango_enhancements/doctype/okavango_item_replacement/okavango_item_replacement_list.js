

// OKAVANGO_REPLACEMENT_STATUS_INDICATOR_V1

(() => {
    const doctype = "Okavango Item Replacement";

    const settings =
        frappe.listview_settings[doctype] || {};

    const colors = {

        "Pending Stores": "orange",
        "Pending Approval": "orange",
        "Returned for Correction": "orange",
        "Completed": "green",
        "Rejected": "red",
        "Cancelled": "gray"

    };

    frappe.listview_settings[doctype] = {
        ...settings,

        add_fields: [
            ...new Set([
                ...(settings.add_fields || []),
                "replacement_status"
            ])
        ],

        has_indicator_for_draft: true,

        get_indicator(doc) {
            const status = doc.replacement_status;

            if (status && colors[status]) {
                return [
                    __(status),
                    colors[status],
                    "replacement_status,=," + status
                ];
            }

            return [
                __("Unknown Status"),
                "gray"
            ];
        }
    };
})();
