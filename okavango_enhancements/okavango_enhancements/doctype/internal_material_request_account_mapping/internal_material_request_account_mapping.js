frappe.ui.form.on("Internal Material Request Account Mapping", {
    setup(frm) {
        frm.set_query("request_purpose", () => ({
            filters: {
                enabled: 1
            }
        }));
    },

    refresh(frm) {
        const existing = !frm.is_new();

        [
            "company",
            "request_purpose",
            "department"
        ].forEach(fieldname => {
            frm.set_df_property(
                fieldname,
                "read_only",
                existing ? 1 : 0
            );
        });
    }
});
