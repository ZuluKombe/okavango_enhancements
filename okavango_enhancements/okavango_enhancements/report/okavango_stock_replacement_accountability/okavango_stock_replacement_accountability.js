frappe.query_reports[
    "Okavango Stock Replacement Accountability"
] = {
    filters: [
        {
            fieldname: "company",
            label: __("Company"),
            fieldtype: "Link",
            options: "Company",
            default: frappe.defaults.get_user_default(
                "Company"
            ),
            reqd: 1
        },
        {
            fieldname: "from_date",
            label: __("From Date"),
            fieldtype: "Date",
            default: frappe.datetime.add_days(
                frappe.datetime.get_today(), -30
            ),
            reqd: 1
        },
        {
            fieldname: "to_date",
            label: __("To Date"),
            fieldtype: "Date",
            default: frappe.datetime.get_today(),
            reqd: 1
        },
        {
            fieldname: "replacement_status",
            label: __("Status"),
            fieldtype: "Select",
            options: [
                "",
                "Pending Stores",
                "Pending Approval",
                "Returned for Correction",
                "Completed",
                "Rejected",
                "Cancelled"
            ].join("\n")
        },
        {
            fieldname: "sales_invoice",
            label: __("Original Invoice"),
            fieldtype: "Link",
            options: "Sales Invoice"
        },
        {
            fieldname: "completed_by",
            label: __("Stores Completed By"),
            fieldtype: "Link",
            options: "User"
        }
    ]
};
