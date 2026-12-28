const assert = require("node:assert/strict");
const handlers = {};
global.__ = x => x;
global.frappe = {
    ui:{form:{on:(dt,h)=>handlers[dt]=h}},
    show_alert:()=>{}, throw:message=>{throw new Error(message)},
    call:async()=>({message:[{item_code:"A",qty:25},{item_code:"B",qty:30}]})
};
require("./replacement_request.js");
require("../../../public/js/kitchen_repack.js");
(async()=>{
    const frm = {
        doc:{sales_invoice:"SI",custom_kitchen_replacement_request:"RR"},
        refresh_field(){},clear_table(){this.doc.items=[]},add_child(k,v){this.doc[k].push(v)},
        dirty(){},set_intro(){}
    };
    await handlers["Replacement Request"].sales_invoice(frm);
    assert.equal(frm.doc.items.length,2);
    const first=frm.doc.items[0];
    global.locals={line:{first}};
    first.replace_item=1;
    handlers["Replacement Request Line"].replace_item(frm,"line","first");
    assert.equal(first.replace_qty,25);
    assert.equal(first.original_item,"A");
    first.replace_item=0;
    handlers["Replacement Request Line"].replace_item(frm,"line","first");
    assert.equal(first.replace_qty,0);
    // Restricted Kitchen users must not trigger Frappe's implicit Item fetch.
    const schema = require("../replacement_request_line/replacement_request_line.json");
    const uomField = schema.fields.find(f => f.fieldname === "replacement_uom");
    assert.equal(uomField.read_only, 1);
    assert.ok(!uomField.fetch_from);
    first.replacement_item = "SUBSTITUTE";
    first.replacement_uom = "Old UOM";
    let clientFetches = 0;
    const originalCall = frappe.call;
    frappe.call = () => { clientFetches++; throw Error("Unexpected client fetch"); };
    frappe.model = {set_value:(dt, name, field, value)=>{locals[dt][name][field]=value}};
    await handlers["Replacement Request Line"].replacement_item(frm,"line","first");
    assert.equal(first.replacement_uom, "");
    first.replacement_item = "";
    first.replacement_uom = "Stale";
    await handlers["Replacement Request Line"].replacement_item(frm,"line","first");
    assert.equal(first.replacement_uom, "");
    assert.equal(clientFetches, 0);
    frappe.call = originalCall;
    console.log("Restricted UOM: no implicit Item fetch; stale UOM cleared");
    // V15: exercise actual request button callbacks with a simulated Frappe form.
    const buttons = {};
    let allocation, callback, message, serial = 0;
    const split = {
        doc:{docstatus:0,items:[{name:"original",doctype:"Line",idx:1,invoice_row:"INV-1",item_code:"CUP",qty:50,replace_item:1,replace_qty:50,replacement_qty:50}]},
        fields_dict:{items:{grid:{}}},
        add_custom_button(label, fn){buttons[label]=fn},
        add_child(k,v){this.doc[k].push({...v,name:"split-"+(++serial),doctype:"Line",idx:this.doc[k].length+1})},
        dirty(){}, refresh_field(){}
    };
    frappe.prompt = (fields, fn)=>{allocation=fields[0];callback=fn};
    frappe.msgprint = text=>{message=text};
    frappe.model = {clear_doc:(dt,name)=>{split.doc.items=split.doc.items.filter(r=>r.name!==name)}};
    handlers["Replacement Request"].refresh(split);
    const allocate = (row,qty)=>{buttons["Split Replacement"]();callback({row,qty})};
    buttons["Split Replacement"]();
    assert.equal(allocation.default,"original");
    callback({row:allocation.default,qty:25});
    buttons["Remove Split"]();
    assert.equal(allocation.default,"split-1");
    buttons["Split Replacement"]();
    assert.equal(allocation.default,"");
    assert.deepEqual(split.doc.items.map(r=>r.replace_qty),[25,25]);
    assert.deepEqual(split.doc.items.map(r=>r.qty),[50,50]);
    assert.deepEqual(split.doc.items.map(r=>r.replacement_qty),[0,0]);
    assert.ok(split.doc.items.every(r=>r.invoice_row==="INV-1"));
    for(const qty of [0,-1,25,26,NaN,Infinity]) {
        allocate("original",qty);
        assert.equal(split.doc.items.length,2);
        assert.match(message,/positive and smaller/);
    }
    allocate("original",10);
    assert.deepEqual(split.doc.items.map(r=>r.replace_qty),[15,25,10]);
    const root=split.doc.items[0];
    global.locals={Line:{original:root}};
    root.replace_item=0;
    handlers["Replacement Request Line"].replace_item(split,"Line","original");
    root.replace_item=1;
    handlers["Replacement Request Line"].replace_item(split,"Line","original");
    assert.equal(root.replace_qty,15);
    buttons["Remove Split"]();
    assert.equal(allocation.default,"");
    callback({row:"original"});
    assert.equal(split.doc.items.length,3);
    buttons["Remove Split"](); callback({row:"split-2"});
    assert.deepEqual(split.doc.items.map(r=>r.replace_qty),[15,25]);
    assert.deepEqual(split.doc.items.map(r=>r.idx),[1,2]);
    buttons["Remove Split"](); callback({row:"split-1"});
    assert.equal(split.doc.items.length,1);
    buttons["Remove Split"]();
    assert.match(message,/No additional/);
    root.replace_item=0;
    buttons["Split Replacement"]();
    assert.match(message,/Tick Replace/);
    // V16: same bundle parent, different packed row identities must stay independent.
    split.doc.items = [
        {name:"packed-a",doctype:"Line",idx:1,invoice_row:"PACK-A",bundle_parent_row:"SI-LINE",
         bundle_item:"Combo (line 1)",item_code:"A",qty:10,replace_item:1,replace_qty:10},
        {name:"packed-b",doctype:"Line",idx:2,invoice_row:"PACK-B",bundle_parent_row:"SI-LINE",
         bundle_item:"Combo (line 1)",item_code:"B",qty:5,replace_item:1,replace_qty:5}
    ];
    allocate("packed-a",4);
    const allocatedRow=split.doc.items[2];
    assert.equal(allocatedRow.invoice_row,"PACK-A");
    assert.equal(allocatedRow.bundle_parent_row,"SI-LINE");
    assert.equal(allocatedRow.bundle_item,"Combo (line 1)");
    assert.equal(split.doc.items[1].replace_qty,5);
    global.locals={Line:{"packed-a":split.doc.items[0]}};
    split.doc.items[0].replace_item=0;
    handlers["Replacement Request Line"].replace_item(split,"Line","packed-a");
    split.doc.items[0].replace_item=1;
    handlers["Replacement Request Line"].replace_item(split,"Line","packed-a");
    assert.equal(split.doc.items[0].replace_qty,6);
    console.log("V16 packed identity, bundle context and independent component allocation passed");
    const submittedButtons=[];
    handlers["Replacement Request"].refresh({doc:{docstatus:1},fields_dict:{items:{grid:{}}},add_custom_button:n=>submittedButtons.push(n)});
    assert.equal(submittedButtons.length,0);
    console.log("V15 split, repeated split, invalid quantities, removal, retoggle and submitted form checks passed");
    frm.doc.items=[{s_warehouse:"W"},{t_warehouse:"W"}];
    const se=handlers["Stock Entry"];
    let correct;
    frm.add_custom_button = (_,fn)=>{correct=fn};
    frm.set_df_property = ()=>{};
    se.refresh(frm);
    frm.doc.items[0].batch_no="batch";
    assert.throws(correct,/batch/);
    delete frm.doc.items[0].batch_no;
    correct();
    correct();
    assert.equal(frm.doc.custom_repack_direction,"Consume substitute and receive original");
    assert.equal(frm.doc.items[0].t_warehouse,"W");
    assert.equal(frm.doc.items[1].s_warehouse,"W");
    assert.equal(frm.doc.items[0].is_finished_item,1);
    correct=null;
    se.refresh(frm);
    assert.equal(correct,null);
    se.refresh({doc:{docstatus:0}});
    se.refresh({doc:{docstatus:1,custom_kitchen_replacement_request:"RR"}});
    console.log("Selection, fixed direction, older draft correction and ordinary Repack checks passed");
})().catch(e=>{console.error(e);process.exitCode=1});
