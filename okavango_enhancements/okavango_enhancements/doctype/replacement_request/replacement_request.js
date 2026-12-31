(() => {
    const dt = "Replacement Request";
    const method = "okavango_enhancements.okavango_enhancements.doctype.replacement_request.replacement_request.invoice_lines";
    frappe.ui.form.on(dt, {
        setup(frm) {
            frm.set_query("sales_invoice", () => ({filters: {
                docstatus: 1, is_return: 0, company: "Okavango Foods Limited"
            }}));
            frm.set_query("replacement_item", "items", () => ({filters: {
                disabled: 0, is_stock_item: 1, has_variants: 0
            }}));
        },
        refresh(frm) {
            const grid = frm.fields_dict.items.grid;
            grid.cannot_add_rows = true;
            grid.cannot_delete_rows = true;
            if (frm.doc.docstatus === 0) {
                frm.add_custom_button(__("Split Replacement"), () => {
                    const rows = (frm.doc.items || []).filter(r => Number(r.replace_item));
                    if (!rows.length) return frappe.msgprint(__("Tick Replace on an invoice item first."));
                    const choices = rows.map(r => ({label: `${r.idx}: ${r.bundle_item ? r.bundle_item + " / " : ""}${r.item_code} (${r.replace_qty})`, value: r.name}));
                    frappe.prompt([
                        {fieldname: "row", fieldtype: "Select", label: __("Allocation"), options: choices,
                            default: choices.length === 1 ? choices[0].value : "", reqd: 1},
                        {fieldname: "qty", fieldtype: "Float", label: __("Original quantity to split off"), reqd: 1}
                    ], v => {
                        const r = frm.doc.items.find(x => x.name === v.row);
                        const qty = Number(v.qty);
                        if (!r || !Number(r.replace_item) || !Number.isFinite(qty) || qty <= 0 || qty >= Number(r.replace_qty)) {
                            return frappe.msgprint(__("Split quantity must be positive and smaller than the selected allocation."));
                        }
                        frm.add_child("items", {
                            invoice_row: r.invoice_row, item_code: r.item_code, item_name: r.item_name,
                            bundle_parent_row: r.bundle_parent_row, bundle_item: r.bundle_item,
                            qty: r.qty, uom: r.uom, warehouse: r.warehouse, original_stock_uom: r.original_stock_uom,
                            replace_item: 1, original_item: r.item_code, replace_qty: qty, replacement_qty: 0
                        });
                        r.replace_qty = Number(r.replace_qty) - qty;
                        r.replacement_qty = 0;
                        frm.dirty();
                        frm.refresh_field("items");
                        frappe.msgprint(__("Enter substitute quantities for both allocations before saving."));
                    }, __("Split Replacement"), __("Split"));
                });
                frm.add_custom_button(__("Remove Split"), () => {
                    const rows = frm.doc.items || [];
                    const extra = rows.filter((r, i) => rows.findIndex(x => x.invoice_row === r.invoice_row) !== i);
                    if (!extra.length) return frappe.msgprint(__("No additional allocations to remove."));
                    frappe.prompt([{fieldname: "row", fieldtype: "Select", label: __("Additional allocation"),
                        default: extra.length === 1 ? extra[0].name : "",
                        options: extra.map(r => ({label: `${r.idx}: ${r.item_code}`, value: r.name})), reqd: 1}], v => {
                        const r = frm.doc.items.find(x => x.name === v.row);
                        if (!r || frm.doc.items.find(x => x.invoice_row === r.invoice_row) === r) return;
                        frappe.model.clear_doc(r.doctype, r.name);
                        frm.doc.items.forEach((x, i) => { x.idx = i + 1; });
                        frm.dirty();
                        frm.refresh_field("items");
                    }, __("Remove Split"), __("Remove"));
                });
            }
            if (frm.doc.docstatus === 1 && frm.doc.repack_entry) {
                frm.set_intro(__("Repack created for Stores. Check its status before any further action."), "blue");
                if (frappe.model.can_read("Stock Entry")) {
                    frm.add_custom_button(__("Open Repack"), () =>
                        frappe.set_route("Form", "Stock Entry", frm.doc.repack_entry));
                }
            }
        },
        async sales_invoice(frm) {
            const sales_invoice = frm.doc.sales_invoice;
            frm.clear_table("items");
            frm.refresh_field("items");
            if (!sales_invoice) return;
            const result = await frappe.call({method, args:{sales_invoice}, freeze:true});
            if (frm.doc.sales_invoice !== sales_invoice) return;
            for (const row of result.message || []) frm.add_child("items", row);
            frm.refresh_field("items");
        }
    });
    frappe.ui.form.on("Replacement Request Line", {
        replacement_item(frm, cdt, cdn) {
            // The server resolves the canonical stock UOM on save; do not fetch
            // Item fields in the browser or require broader Item permissions.
            return frappe.model.set_value(cdt, cdn, "replacement_uom", "");
        },
        replace_item(frm, cdt, cdn) {
            const row = locals[cdt][cdn];
            const selected = Number(row.replace_item);
            row.original_item = selected ? row.item_code : "";
            const allocated = (frm.doc.items || []).filter(x => x !== row &&
                x.invoice_row === row.invoice_row && Number(x.replace_item))
                .reduce((total, x) => total + Number(x.replace_qty || 0), 0);
            row.replace_qty = selected ? Math.max(0, Number(row.qty) - allocated) : 0;
            if (!selected) {
                row.replacement_item = row.replacement_uom = "";
                row.replacement_qty = 0;
            }
            frm.refresh_field("items");
        }
    });
})();
