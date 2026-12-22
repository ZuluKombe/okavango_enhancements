(() => {
    const reverse = "Consume substitute and receive original";
    const field = "custom_repack_direction";
    frappe.ui.form.on("Stock Entry", {
        refresh(frm) {
            if (!frm.doc.custom_kitchen_replacement_request || frm.doc.docstatus) return;
            frm.set_df_property(field, "read_only", 1);
            frm.set_df_property(field, "description", __("Automatic for Kitchen replacements."));
            if (frm.doc[field] === reverse) {
                frm.set_intro(__("Kitchen Repack consumes substitutes and receives originals. Check both warehouses, quantities and values before posting."), "blue");
                return;
            }
            frm.set_intro(__("Older Kitchen draft. Correct the direction, save and check the recalculated values before posting."), "orange");
            frm.add_custom_button(__("Correct Kitchen Direction"), () => {
                if (frm.doc[field] === reverse) return;
                const rows = frm.doc.items || [];
                if (!rows.length || rows.length % 2 || rows.some((r,i) =>
                    r.serial_and_batch_bundle || r.serial_no || r.batch_no ||
                    Boolean(r.s_warehouse) !== (i%2 === 0) ||
                    Boolean(r.t_warehouse) !== (i%2 === 1))) {
                    frappe.throw(__("Review warehouse, row order and batch details with Stores before correcting this draft."));
                }
                for (const row of rows) {
                    [row.s_warehouse,row.t_warehouse] = [row.t_warehouse || null,row.s_warehouse || null];
                    row.is_finished_item = row.t_warehouse ? 1 : 0;
                    row.set_basic_rate_manually = 0;
                    row.basic_rate = row.valuation_rate = row.amount = row.basic_amount = 0;
                }
                frm.doc[field] = reverse;
                frm.dirty();
                frm.refresh_field(field);
                frm.refresh_field("items");
                frm.set_intro(__("Save, reload and verify the warehouses and recalculated values before submitting."), "orange");
            });
        }
    });
})();
