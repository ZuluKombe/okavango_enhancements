frappe.query_reports["My Internal Material Requests"] = {filters: [
{fieldname:"from_date",label:__("From Date"),fieldtype:"Date"},
{fieldname:"to_date",label:__("To Date"),fieldtype:"Date"},
{fieldname:"department",label:__("Department"),fieldtype:"Link",options:"Department"},
{fieldname:"request_purpose",label:__("Purpose"),fieldtype:"Select",options:["","Visitors & Meetings","Staff Meetings","Gifts","Donations","Product Sampling","Staff Welfare","Other Internal Consumption"]}
]};
