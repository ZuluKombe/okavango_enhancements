frappe.query_reports["Internal Consumption by Department"] = {
    filters: [
        {
            fieldname: "from_date",
            label: __("From Date"),
            fieldtype: "Date"
        },
        {
            fieldname: "to_date",
            label: __("To Date"),
            fieldtype: "Date"
        },
        {
            fieldname: "department",
            label: __("Department"),
            fieldtype: "Link",
            options: "Department"
        },
        {
            fieldname: "request_purpose",
            label: __("Purpose"),
            fieldtype: "Link",
            options: "IMR Request Purpose"
        }
    ]
};
