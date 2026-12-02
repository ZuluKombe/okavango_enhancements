// A Journal Entry account change can reapply the company default cost center.
async function sync_opr_debit_cost_center(frm) {
    const doc = frm.doc;
    const source = doc.custom_operational_payment_request;
    if (!source || doc.docstatus !== 0) return;

    if (frm.opr_cost_center_source !== source) {
        frm.opr_cost_center_source = source;
        frm.opr_cost_center_request = frappe.db.get_value(
            'Operational Payment Request', source, 'cost_center'
        ).catch(error => {
            if (frm.opr_cost_center_source === source) frm.opr_cost_center_source = null;
            throw error;
        });
    }
    const response = await frm.opr_cost_center_request;
    const center = response.message && response.message.cost_center;
    if (frm.doc !== doc || doc.custom_operational_payment_request !== source || !center) return;
    const debit = (doc.accounts || [])[0];
    if (debit && debit.debit_in_account_currency > 0 && debit.cost_center !== center) {
        await frappe.model.set_value(debit.doctype, debit.name, 'cost_center', center);
    }
}

frappe.ui.form.on('Journal Entry', {
    onload_post_render: sync_opr_debit_cost_center,
    validate: sync_opr_debit_cost_center
});
frappe.ui.form.on('Journal Entry Account', {
    account: sync_opr_debit_cost_center,
    cost_center: sync_opr_debit_cost_center
});
