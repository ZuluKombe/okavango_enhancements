frappe.ui.form.on("Cross Company Loan Settings", {
    setup(frm) {
        frm.set_query("due_to_account", () => ({filters: {company: "Okavango Catering Limited", root_type: "Liability", is_group: 0, disabled: 0}}));
        frm.set_query("due_from_account", () => ({filters: {company: "Okavango Foods Limited", root_type: "Asset", is_group: 0, disabled: 0}}));
    },
    refresh(frm) {
        if (frappe.session.user !== "Administrator") frm.disable_save();
    },
    prepare_resolver(frm) {
        frappe.confirm(__("Update only the salary advance payment resolver to recognise managed funding? Ordinary payment mapping remains unchanged."), () => {
            frappe.call("okavango_enhancements.cross_company_loan.install.prepare_resolver").then(r => frappe.msgprint(r.message));
        });
    }
});
