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
        replace_item(frm, cdt, cdn) {
            const row = locals[cdt][cdn];
            const selected = Number(row.replace_item);
            row.original_item = selected ? row.item_code : "";
            row.replace_qty = selected ? row.qty : 0;
            if (!selected) {
                row.replacement_item = row.replacement_uom = "";
                row.replacement_qty = 0;
            }
            frm.refresh_field("items");
        }
    });
})();
