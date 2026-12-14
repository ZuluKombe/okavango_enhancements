(() => {
    const managed = frm => !frm.is_new() && frm.doc.docstatus === 0 &&
        frm.doc.custom_okavango_replacement_request &&
        frm.doc.stock_entry_type === "Replacements" && frm.doc.purpose === "Material Issue";
    frappe.ui.form.on("Stock Entry", {
        refresh(frm) {
            if (!managed(frm)) return;
            frm.set_intro(__("Stores must confirm the Source Warehouse on the item row using Save Source Warehouse. Other edits will be discarded. Complete verification on the replacement request."), "orange");
            if (!frappe.user.has_role("Okavango Replacement Stores") &&
                    frappe.session.user !== "Administrator") return;
            frm.add_custom_button(__("Save Source Warehouse"), () => {
                if (!managed(frm) || !frm.doc.items.length || frm.doc.items.some(r => !r.s_warehouse)) {
                    frappe.throw(__("Select a source warehouse on every replacement row."));
                }
                const args = {entry_name: frm.doc.name, expected_modified: frm.doc.modified,
                    sources: JSON.stringify(frm.doc.items.map(r => r.s_warehouse))};
                frappe.confirm(__("Save the source warehouses in row order ({0})? This discards other unsaved edits and resets any partial Stores verification.",
                    [frappe.utils.escape_html(frm.doc.items.map(r => r.item_code + " → " + r.s_warehouse).join(", "))]), async () => {
                    const result = await frappe.call({
                        method: "okavango_enhancements.item_replacement.warehouse_choice.save_source",
                        args, freeze: true
                    });
                    if (result.message && frm.doc.name === args.entry_name) {
                        await frm.reload_doc();
                        frappe.msgprint(__("Source saved. Reload replacement {0} to verify stock. No stock has been posted.",
                            [frappe.utils.escape_html(result.message)]));
                    }
                });
            });
        }
    });
})();
