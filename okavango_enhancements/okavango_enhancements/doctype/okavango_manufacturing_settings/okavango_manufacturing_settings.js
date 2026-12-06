frappe.ui.form.on("Okavango Manufacturing Settings", {
    refresh(frm) {
        if (frappe.session.user !== "Administrator" && !frappe.user_roles.includes("System Manager")) {
            return;
        }

        frm.set_df_property("enable_job_cards", "read_only", 1);
        const enabled = Number(frm.doc.enable_job_cards) === 1;
        const action = enabled ? __("Suspend Job Cards") : __("Resume Job Cards");
        frm.add_custom_button(action, async () => {
            await frm.set_value("enable_job_cards", enabled ? 0 : 1);
            try {
                await frm.save();
            } catch (error) {
                await frm.reload_doc();
                throw error;
            }
        });
    }
});
