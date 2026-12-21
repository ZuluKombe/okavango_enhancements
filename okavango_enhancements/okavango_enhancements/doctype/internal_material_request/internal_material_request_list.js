frappe.listview_settings["Internal Material Request"] = {
    add_fields: ["workflow_state","fulfilment_status"],
    get_indicator(doc) {
        const colors = {"Draft":"gray","Pending Approval":"orange","Rejected":"red","Approved – Stock Posted":"green","Cancelled":"gray"};
        const label = doc.workflow_state || "Draft";
        return [__(label),colors[label] || "gray","workflow_state,=,"+label];
    }
};
