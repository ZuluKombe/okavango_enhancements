frappe.ui.form.on("Loan Application", {
    refresh(frm) {
        if (frm.doc.company !== "Okavango Catering Limited" || frm.doc.docstatus !== 1 ||
            frm.doc.workflow_state !== "Approved" || frm.doc.custom_payment_status !== "Ready for Payment" ||
            !frm.doc.custom_created_loan || !frappe.user_roles.includes("Salary Advance Finance")) return;
        frm.add_custom_button(__("OFL-funded Loan Payment"), () => {
            frappe.prompt([
                {fieldname:"mode_of_payment", label:__("OFL Payment Method"), fieldtype:"Link", options:"Mode of Payment", reqd:1},
                {fieldname:"payment_reference", label:__("Payment Reference"), fieldtype:"Data", reqd:1},
                {fieldname:"payment_date", label:__("Payment Date"), fieldtype:"Date", default:frappe.datetime.get_today(), reqd:1}
            ], values => frappe.call({
                method:"okavango_enhancements.cross_company_loan.controls.prepare_funding",
                args:{loan_name:frm.doc.custom_created_loan, ...values},
                freeze:true
            }).then(r => { if (r.message) frappe.set_route("Form", "Journal Entry", r.message); }),
            __("Prepare OFL Loan Funding"), __("Create Draft Journal"));
        }, __("Create"));
    }
});
