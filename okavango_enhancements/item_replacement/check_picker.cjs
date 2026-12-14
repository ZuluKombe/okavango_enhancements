const assert = require("node:assert/strict");
let ui, button, dialog, sent, warning;
global.__ = x => x;
global.frappe = {
    session: {user: "Administrator"},
    ui: {
        form: {on(t, opts) {ui = opts;}},
        Dialog: class {
            constructor(opts) {dialog = opts;}
            show() {}
            get_primary_btn() {return {prop() {}};}
        }
    },
    msgprint(text) {warning = text;},
    async call(opts) {
        if (opts.type === "GET") return {message: {allowed: true}};
        sent = JSON.parse(opts.args.items);
        return {};
    }
};
require("./sales_invoice.js");
const frm = {
    is_dirty: () => false, is_new: () => false,
    remove_custom_button() {}, add_custom_button(label, fn) {button = fn;},
    doc: {docstatus: 1, name: "TEST", company: "Okavango Foods Limited",
        items: [1, 2].map(idx => ({idx, name: "row-" + idx, qty: idx * 5,
            item_code: "Chicken", uom: "Each"}))}
};
(async () => {
    ui.refresh(frm);
    await button();
    const table = dialog.fields.find(f => f.fieldname === "items");
    assert.equal(table.data.length, 2);
    const labels = table.fields[0].options.split("\n");
    assert.equal(labels.length, 3);
    const row = {original_row: labels[2], replacement_item: "Beef",
        qty_to_replace: 11, replacement_qty: 3};
    const values = {customer_confirmed: 1, unchanged_bill: 1, items: [row]};
    await dialog.primary_action(values);
    assert.ok(warning);
    assert.equal(sent, undefined);
    row.qty_to_replace = 3;
    await dialog.primary_action(values);
    assert.deepEqual(sent, [{original_invoice_item: "row-2", qty_to_replace: 3,
        replacement_item: "Beef", replacement_qty: 3}]);
    sent = undefined;
    values.items = [table.data[0], row, {...row, qty_to_replace: 8}];
    await dialog.primary_action(values);
    assert.equal(sent, undefined);
    values.items[2].qty_to_replace = 7;
    values.items[2].replacement_item = "Lamb";
    values.items.push({...row, original_row: labels[1]});
    await dialog.primary_action(values);
    assert.deepEqual(sent.map(r => r.qty_to_replace), [3, 7, 3]);
    assert.deepEqual(sent.map(r => r.original_invoice_item), ["row-2", "row-2", "row-1"]);
    sent = undefined;
    values.unchanged_bill = 0;
    await dialog.primary_action(values);
    assert.equal(sent, undefined);
    console.log("Picker, split limits, multi-line payload and unchanged-bill check OK");
})().catch(e => {console.error(e); process.exitCode = 1;});
