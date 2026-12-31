frappe.ui.form.on("Internal Material Request Account Mapping", {
    setup(frm) {
        frm.set_query("department", () => ({filters: {company: frm.doc.company}}));
        frm.set_query("expense_account", () => ({filters: {company: frm.doc.company, root_type: "Expense", is_group: 0}}));
        frm.set_query("cost_center", () => ({filters: {company: frm.doc.company, is_group: 0}}));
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
