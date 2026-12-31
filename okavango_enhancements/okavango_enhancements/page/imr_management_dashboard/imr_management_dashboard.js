frappe.pages["imr-management-dashboard"].on_page_load = function(wrapper) {
    const page = frappe.ui.make_app_page({parent:wrapper,title:__("Internal Material Requests"),single_column:true});
    const main = $(page.body);
    const company = page.add_field({fieldname:"company",label:__("Company"),fieldtype:"Link",options:"Company"});
    const draw=()=>frappe.call({method:"okavango_enhancements.imr.dashboard.get_dashboard",args:{company:company.get_value() || null},callback:r=>{
        if (!r.message) return;
        const d=r.message; main.empty();
        const grid=$('<div class="row" style="row-gap:16px"></div>').appendTo(main);
        const card=(label,value)=>{
            const cell=$('<div class="col-md-3 col-sm-6"></div>').appendTo(grid);
            const box=$('<div class="frappe-card" style="padding:20px;min-height:110px;border:1px solid var(--border-color);border-radius:var(--border-radius-md)"></div>').appendTo(cell);
            $('<div class="text-muted"></div>').text(label).appendTo(box);
            $('<h2 class="mt-2"></h2>').text(value).appendTo(box);
        };
        card(__("Pending Approval"),d.pending);
        card(__("Approved This Month"),d.approved_month);
        card(__("Awaiting Physical Issue"),d.awaiting);
        if (d.cost === undefined) return;
        card(__("Consumption Cost This Month"),format_currency(d.cost,"ZMW"));
        const charts=$('<div class="row mt-4"></div>').appendTo(main);
        const purpose=$('<div class="col-md-6"></div>').appendTo(charts);
        const month=$('<div class="col-md-6"></div>').appendTo(charts);
        new frappe.Chart(purpose[0],{title:__("Consumption by Purpose (ZMW)"),data:{labels:d.purpose_labels,datasets:[{values:d.purpose_values}]},type:"bar",height:300,colors:["#28754b"]});
        new frappe.Chart(month[0],{title:__("Monthly Consumption (ZMW)"),data:{labels:d.month_labels,datasets:[{values:d.month_values}]},type:"line",height:300,colors:["#28754b"]});
    }});
    page.set_primary_action(__("Refresh"),draw,"refresh");
    draw();
};
