frappe.ui.form.on("Stock Entry", {
    refresh(frm) {
        if (
            frm.is_new() ||
            frm.doc.docstatus !== 0 ||
            !frm.doc.custom_okavango_replacement_request ||
            frm.doc.sales_invoice_no
        ) {
            return;
        }

        frm.set_intro(
            __("Inactive or retired replacement draft. This Stock Entry must not be submitted or reused. Refer to the linked Item Replacement request for its audit history."),
            "orange"
        );

        frm.disable_save();
    }
});
