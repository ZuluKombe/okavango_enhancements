

// OKAVANGO_REPLACEMENT_STATUS_INDICATOR_V1

frappe.ui.form.on("Okavango Item Replacement", {
    refresh(frm) {
        if (frm.is_new() || frm.is_dirty()) {
            return;
        }

        const status = frm.doc.replacement_status;

        const colors = {

        "Pending Stores": "orange",
        "Pending Approval": "orange",
        "Returned for Correction": "orange",
        "Completed": "green",
        "Rejected": "red",
        "Cancelled": "gray"

        };

        if (status && colors[status]) {
            frm.page.set_indicator(
                __(status),
                colors[status]
            );
        }
    }
});
