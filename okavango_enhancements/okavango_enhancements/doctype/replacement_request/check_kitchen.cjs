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
    frm.doc.items=[{s_warehouse:"W"},{t_warehouse:"W"}];
    const se=handlers["Stock Entry"];
    se.refresh(frm);
    frm.doc.custom_repack_direction="Consume substitute and receive original";
    se.custom_repack_direction(frm);
    assert.equal(frm.doc.items[0].t_warehouse,"W");
    assert.equal(frm.doc.items[1].s_warehouse,"W");
    frm.doc.custom_repack_direction="Consume original and receive substitute";
    se.custom_repack_direction(frm);
    assert.equal(frm.doc.items[0].s_warehouse,"W");
    assert.equal(frm.doc.items[1].t_warehouse,"W");
    frm.doc.items[0].batch_no="batch";
    frm.doc.custom_repack_direction="Consume substitute and receive original";
    assert.throws(()=>se.custom_repack_direction(frm), /Clear batch/);
    console.log("Invoice load, selection, reversal, reset and batch checks passed");
})().catch(e=>{console.error(e);process.exitCode=1});
