frappe.ui.form.on("Okavango GL Approval Settings", {
    refresh(frm) {
        if (frappe.session.user !== "Administrator") frm.disable_save();
        if (!frm.is_dirty() && frm.doc.enabled) frm.set_df_property("enabled", "read_only", 1);
    }
});
