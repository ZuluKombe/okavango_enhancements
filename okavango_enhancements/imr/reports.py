"""Role-gated reports using current active Stock Ledger valuation."""
from collections import defaultdict
import frappe
from frappe.utils import flt, getdate, get_datetime, now_datetime, nowdate
from . import service as s
from .permissions import scope, report_company, roles_for_company

REPORTS = {
    "My Internal Material Requests": (s.REQUESTER,),
    "Pending Approval Register": (s.APPROVER,s.CANCELLER),
    "Stores Issue Register": (s.STORES,),
    "Internal Consumption Analysis": (s.FINANCE,s.CANCELLER),
    "Internal Consumption by Department": (s.FINANCE,s.CANCELLER),
    "Internal Consumption by Item": (s.FINANCE,s.CANCELLER),
    "Fulfilment Exception Report": (s.APPROVER,s.STORES,s.CANCELLER),
    "Cancelled Internal Requests": (s.FINANCE,s.CANCELLER),
    "IMR Reconciliation Report": (s.FINANCE,s.CANCELLER),
}
COST_REPORTS = {"Internal Consumption Analysis","Internal Consumption by Department",
                "Internal Consumption by Item","Cancelled Internal Requests","IMR Reconciliation Report"}


def col(key,label,typ="Data",width=130,options=None):
    return dict(fieldname=key,label=label,fieldtype=typ,width=width,**({"options":options} if options else {}))

BASE = [col("name","Request","Link",170,s.IMR),col("request_date","Request Date","Date"),
        col("employee_name","Requester"),col("department","Department","Link",170,"Department"),
        col("request_purpose","Purpose",width=180),col("beneficiary","Beneficiary / Event",width=200),
        col("required_date","Required Date","Date"),col("workflow_state","Approval Status",width=180),
        col("fulfilment_status","Fulfilment",width=180),col("approved_by","Approved By","Link",170,"User"),
        col("approved_on","Approval Time","Datetime",160),col("issued_by","Issued By","Link",170,"User"),
        col("issued_on","Issued On","Datetime",160),col("received_on","Receipt Date","Datetime",160)]
DETAILS = [col("stock_entry","Stock Entry","Link",190,"Stock Entry"),col("item_code","Item","Link",150,"Item"),
           col("item_name","Item Name",width=180),col("stock_qty","Stock Quantity","Float"),
           col("stock_uom","Stock UOM","Link",100,"UOM"),col("warehouse","Source Warehouse","Link",180,"Warehouse"),
           col("inventory_cost","Inventory Cost","Currency"),col("expense_account","Expense Account","Link",220,"Account"),
           col("cost_center","Cost Centre","Link",170,"Cost Center")]


def authorise(report):
    user = frappe.session.user
    if user != "Administrator" and (scope(user) == "none" or not set(REPORTS[report]) & set(frappe.get_roles(user))):
        s.deny("You are not authorised for this IMR report.")


def requests(report, filters):
    filters = frappe._dict(filters or {})
    company = report_company(frappe.session.user, filters.get("company"), own=report == "My Internal Material Requests")
    if frappe.session.user != "Administrator" and not set(REPORTS[report]) & roles_for_company(frappe.session.user, company):
        s.deny("You are not authorised for this IMR report in this company.")
    where = {"company": company}
    if report == "My Internal Material Requests":
        where["requested_by"] = frappe.session.user
    if report == "Pending Approval Register":
        where["workflow_state"] = s.PENDING
    if report in ("Stores Issue Register","Fulfilment Exception Report") or report.startswith("Internal Consumption"):
        where["workflow_state"] = s.APPROVED
        where["docstatus"] = 1
    if report == "Cancelled Internal Requests":
        where["docstatus"] = 2
    if filters.get("from_date") and filters.get("to_date"):
        if getdate(filters.from_date)>getdate(filters.to_date):
            frappe.throw("Invalid date range.")
        where["request_date"] = ["between",[filters.from_date,filters.to_date]]
    elif filters.get("from_date"):
        where["request_date"] = [">=",filters.from_date]
    elif filters.get("to_date"):
        where["request_date"] = ["<=",filters.to_date]
    if filters.get("department"):
        where["department"] = filters.department
    if filters.get("request_purpose"):
        where["request_purpose"] = filters.request_purpose
    fields = [c["fieldname"] for c in BASE] + ["company","docstatus","stock_posted_on","pending_on","requested_by"]
    if report in COST_REPORTS:
        fields += ["stock_entry","cancellation_reason","cancelled_by","cancelled_on"]
    else:
        # Internal time calculation uses stock_posted_on; it is not a displayed column.
        fields.remove("stock_posted_on")
    rows = frappe.get_list(s.IMR,filters=where,fields=fields,order_by="request_date desc, name desc",limit_page_length=0)
    return rows


def detail_rows(rows, cancelled=False):
    out = []
    for row in rows:
        if not row.stock_entry:
            continue
        entry = frappe.get_doc("Stock Entry",row.stock_entry)
        if entry.get(s.REFERENCE)!=row.name or entry.company!=row.company or entry.docstatus != (2 if cancelled else 1):
            continue
        costs = s.posted_item_costs(entry) if not cancelled else {}
        for detail in entry.items:
            out.append(dict(row,stock_entry=entry.name,item_code=detail.item_code,item_name=detail.item_name,
                stock_qty=detail.transfer_qty,stock_uom=detail.stock_uom,warehouse=detail.s_warehouse,
                inventory_cost=costs[detail.name] if not cancelled else None,expense_account=detail.expense_account,cost_center=detail.cost_center))
    return out


def overdue(r):
    if r.fulfilment_status != "Awaiting Physical Issue" or not r.approved_on:
        return False
    return (now_datetime()-get_datetime(r.approved_on)).total_seconds()>=7200


def reconcile(rows, filters):
    exceptions = []
    prohibited = s.prohibited_accounts()
    active = {r.name:r for r in rows}
    def add(name,entry,problem):
        exceptions.append(dict(name=name,stock_entry=entry,exception=problem))
    for r in rows:
        entries=frappe.get_all("Stock Entry",filters={s.REFERENCE:r.name},
                 fields=["name","docstatus","company","purpose","stock_entry_type"],limit_page_length=0)
        if r.docstatus in (1,2) and len(entries)!=1:
            add(r.name,r.stock_entry,"Expected exactly one generated Stock Entry.")
        if not r.docstatus and entries:
            add(r.name,entries[0].name,"Unsubmitted request has a generated Stock Entry.")
        for e in entries:
            if e.name!=r.stock_entry or e.docstatus!=r.docstatus or e.company!=r.company:
                add(r.name,e.name,"Stock Entry link, company or document status mismatch.")
                if e.company != r.company:
                    continue
            if e.purpose!="Material Issue" or e.stock_entry_type!=s.STOCK_ENTRY_TYPE:
                add(r.name,e.name,"Unexpected Stock Entry purpose/type.")
            entry=frappe.get_doc("Stock Entry",e.name)
            requested=frappe.get_all("Internal Material Request Item",filters={"parent":r.name,"parenttype":s.IMR},
                fields=["item_code","stock_qty"],limit_page_length=0)
            req,actual,expected_sle,ledger_qty=defaultdict(float),defaultdict(float),defaultdict(float),defaultdict(float)
            for d in requested: req[d.item_code]+=flt(d.stock_qty)
            for d in entry.items:
                actual[d.item_code]+=flt(d.transfer_qty)
                expected_sle[(d.item_code,d.s_warehouse)]-=flt(d.transfer_qty)
                if d.t_warehouse or not d.s_warehouse: add(r.name,e.name,"Unexpected target or missing source warehouse.")
                if d.expense_account in prohibited or any(x in (d.expense_account or "").lower() for x in ("suspense","stock adjustment","reconciliation")):
                    add(r.name,e.name,"Prohibited expense account.")
                if not d.expense_account or not d.cost_center: add(r.name,e.name,"Missing accounting allocation.")
            if set(req)!=set(actual) or any(abs(req[k]-actual[k])>s.TOLERANCE for k in req):
                add(r.name,e.name,"Approved item quantities do not match Stock Entry.")
            sle=frappe.get_all("Stock Ledger Entry",filters={"voucher_type":"Stock Entry","voucher_no":e.name,"is_cancelled":0},
                fields=["item_code","warehouse","actual_qty","stock_value_difference"],limit_page_length=0)
            for d in sle: ledger_qty[(d.item_code,d.warehouse)]+=flt(d.actual_qty)
            if e.docstatus==1:
                try:
                    s.posted_item_costs(entry)
                except frappe.ValidationError as exc:
                    add(r.name,e.name,str(exc))
                if set(expected_sle)!=set(ledger_qty) or any(abs(expected_sle[k]-ledger_qty[k])>s.TOLERANCE for k in expected_sle):
                    add(r.name,e.name,"Stock Ledger quantity mismatch.")
                if frappe.db.get_value("Company",r.company,"enable_perpetual_inventory"):
                    gl=frappe.get_all("GL Entry",filters={"voucher_type":"Stock Entry","voucher_no":e.name,"is_cancelled":0},
                        fields=["account","debit","credit"],limit_page_length=0)
                    costs={d.expense_account for d in entry.items}
                    expense=sum(flt(d.debit)-flt(d.credit) for d in gl if d.account in costs)
                    valuation=-sum(flt(d.stock_value_difference) for d in sle)
                    if not gl or abs(flt(expense-valuation, 2))>0 or abs(flt(sum(flt(d.debit)-flt(d.credit) for d in gl), 2))>0:
                        add(r.name,e.name,"General Ledger expense or balance differs from current stock valuation.")
            elif e.docstatus==2:
                if sle and any(abs(x)>s.TOLERANCE for x in ledger_qty.values()):
                    add(r.name,e.name,"Cancelled Stock Entry still has active net stock movement.")
                # A balanced GL can still contain an unreversed expense. Check net
                # movement per account and cost centre, not merely total debit/credit.
                gl=frappe.get_all("GL Entry",filters={"voucher_type":"Stock Entry","voucher_no":e.name,"is_cancelled":0},
                    fields=["account","cost_center","debit","credit"],limit_page_length=0)
                net=defaultdict(float)
                for d in gl:
                    net[(d.account,d.cost_center)]+=flt(d.debit)-flt(d.credit)
                if any(abs(value)>0.02 for value in net.values()):
                    add(r.name,e.name,"Cancelled Stock Entry still has active net accounting movement.")
        if overdue(r):
            add(r.name,r.stock_entry,"Approved request awaiting physical issue over two hours.")
    # Include orphan references regardless of the date filter: a control exception
    # must not vanish just because its parent is absent.
    linked=frappe.get_all("Stock Entry",filters={"company":report_company(frappe.session.user, (filters or {}).get("company")),s.REFERENCE:["is","set"]},
        fields=["name",s.REFERENCE],limit_page_length=0)
    for entry in linked:
        reference=entry.get(s.REFERENCE)
        if reference and not frappe.db.exists(s.IMR,reference):
            add(reference,entry.name,"Generated Stock Entry has no valid IMR.")
    return [col("name","Request","Data",180),col("stock_entry","Stock Entry","Link",190,"Stock Entry"),
            col("exception","Exception",width=500)],exceptions


def execute(report, filters=None):
    authorise(report)
    rows=requests(report,filters)
    if report=="IMR Reconciliation Report":
        return reconcile(rows,filters)
    if report=="Fulfilment Exception Report":
        rows=[r for r in rows if overdue(r) or (r.fulfilment_status=="Issued" and r.issued_on and
            (now_datetime()-get_datetime(r.issued_on)).total_seconds()>=14400)]
    if report=="Stores Issue Register":
        rows=[r for r in rows if r.fulfilment_status=="Awaiting Physical Issue"]
    if report=="Cancelled Internal Requests":
        return BASE+[col("stock_entry","Stock Entry","Link",190,"Stock Entry"),
            col("cancellation_reason","Cancellation Reason",width=260),col("cancelled_by","Cancelled By","Link",170,"User"),
            col("cancelled_on","Cancelled On","Datetime",170)],rows
    if report in COST_REPORTS:
        details=detail_rows(rows)
        if report=="Internal Consumption Analysis":
            return BASE+DETAILS,details
        key="department" if report.endswith("Department") else "item_code"
        totals=defaultdict(lambda:dict(inventory_cost=0.0,request_count=set(),stock_qty=0.0))
        for d in details:
            group=totals[d[key]]
            group["inventory_cost"]+=d["inventory_cost"];group["request_count"].add(d["name"]);group["stock_qty"]+=flt(d["stock_qty"])
        columns=[col(key,"Department" if key=="department" else "Item","Link",220,"Department" if key=="department" else "Item"),
                 col("request_count","Requests","Int"),col("inventory_cost","Inventory Cost","Currency")]
        if key=="item_code": columns.append(col("stock_qty","Stock Quantity","Float"))
        return columns,[{key:k,**v,"request_count":len(v["request_count"])} for k,v in sorted(totals.items())]
    return BASE,rows
