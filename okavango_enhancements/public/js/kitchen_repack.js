(() => {
    const forward = "Consume original and receive substitute";
    const reverse = "Consume substitute and receive original";
    const linked = frm => frm.doc.custom_kitchen_replacement_request && !frm.doc.docstatus;
    frappe.ui.form.on("Stock Entry", {
        refresh(frm) {
            if (!linked(frm)) return;
            frm.kitchen_direction = frm.doc.custom_repack_direction || forward;
            frm.set_intro(__("Kitchen Repack. Choose a direction before posting. Blank means provisional rows only. Review warehouses, quantities and rates after saving. Multiple outputs require manual rate review."), "orange");
        },
        custom_repack_direction(frm) {
            if (!linked(frm)) return;
            const target = frm.doc.custom_repack_direction;
            if (!target && frm.kitchen_direction === reverse) {
                frm.doc.custom_repack_direction = reverse;
                frm.refresh_field("custom_repack_direction");
                return;
            }
            if (![forward, reverse].includes(target) || target === (frm.kitchen_direction || forward)) return;
            const rows = frm.doc.items || [];
            if (rows.some(r => r.serial_and_batch_bundle || r.serial_no || r.batch_no ||
                Boolean(r.s_warehouse) === Boolean(r.t_warehouse))) {
                frm.doc.custom_repack_direction = frm.kitchen_direction || "";
                frm.refresh_field("custom_repack_direction");
                frappe.throw(__("Clear batch details and give each line one warehouse before changing direction."));
            }
            for (const row of rows) {
                [row.s_warehouse, row.t_warehouse] = [row.t_warehouse || null, row.s_warehouse || null];
                row.is_finished_item = row.t_warehouse ? 1 : 0;
                row.set_basic_rate_manually = 0;
                row.basic_rate = row.valuation_rate = row.amount = row.basic_amount = 0;
            }
            frm.kitchen_direction = target;
            frm.dirty();
            frm.refresh_field("items");
            frappe.show_alert(__("Direction changed. Save and review the recalculated rates before submitting."));
        }
    });
})();
