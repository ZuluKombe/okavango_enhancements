# Cross-company employee loan V1 — diagnostic gate

Status: implementation groundwork only. Nothing is registered in hooks or any posting endpoint.
Do not merge until the actual installed Lending and payroll controllers and the staging GL have been verified.

## Read-only staging diagnostic

Run as Administrator on staging only in System Console, with **Commit UNCHECKED**.
This reports metadata and aggregate counts, not employee names or bank numbers. No records are inserted, updated, submitted, or cancelled.

```python
print("=== CROSS-COMPANY LOAN DIAGNOSTICS ===")
if frappe.session.user != "Administrator":
    frappe.throw("Administrator required")
if frappe.local.site != "okavango-staging.fsn.frappe.cloud":
    frappe.throw("Staging only")
print("Installed apps:", frappe.get_installed_apps())
companies = ["Okavango Catering Limited", "Okavango Foods Limited"]
for company in companies:
    print("Company:", company)
    print("Exists:", bool(frappe.db.exists("Company", company)))
    print("Active employees:", frappe.db.count("Employee", {"company": company, "status": "Active"}))
for dt in ["Loan Application", "Loan", "Loan Product", "Loan Disbursement",
           "Loan Repayment", "Salary Slip", "Payroll Entry",
           "Operational Payment Request", "Mode of Payment", "Journal Entry"]:
    if not frappe.db.exists("DocType", dt):
        print("Missing:", dt)
        continue
    meta = frappe.get_meta(dt)
    print("DOCTYPE:", dt, "module:", meta.module)
    print("Fields:", [(f.fieldname, f.fieldtype, f.options) for f in meta.fields
                      if f.fieldtype not in ["Column Break", "Section Break", "Tab Break", "HTML"]])
    if meta.has_field("company"):
        for company in companies:
            print(company, "count:", frappe.db.count(dt, {"company": company}))
for company in companies:
    print("Company:", company)
    accounts = frappe.get_all("Account",
        filters={"company": company, "is_group": 0, "disabled": 0,
                 "root_type": ["in", ["Asset", "Liability"]]},
        fields=["name", "account_type", "root_type", "account_currency"])
    for account in accounts:
        name = account.name.lower()
        if account.account_type in ["Bank", "Cash"] or any(
            term in name for term in ["loan", "intercompany", "inter company", "due to",
                                      "due from", "clearing", "catering", "foods"]):
            print(account)
print("=== END: READ ONLY ===")
```

Review actual installed package versions and controller code separately using the
installed app's matching source before choosing a posting adapter.

## Required implementation

- Explicit settings managed by Administrator, disabled by default; authoritative company pair and ledger IDs.
- Keep Employee, Loan and native loan repayment in the owning company.
- Disbursement uses the funding company's bank, never a foreign account on an owning-company voucher.
- Prefer native Lending submission for the loan side (using an approved owning-company settlement ledger if required by native validation).
- Produce a linked, approved funding journal/payment in the funding company. If a settlement ledger is required, clear it to due-to within the owning company.
- Each company balances; do not debit the loan asset or credit the bank twice. Never insert raw GL Entries.
- Preserve executive approval. A real bank transfer is not initiated by test code.
- Verify posting and workflow confirmation before marking paid; use immutable references and idempotency with locking; cancellation uses native linked reversals and permission checks, including dependent repayments.
- Ordinary expense payments and same-company loans must remain unchanged.
- No production deployment; no merge before full regression, staging integration and security testing.

## Mandatory staging test categories

Normal and partial disbursement; wrong companies/accounts/currencies; disabled configuration; role/company denial; unauthorized direct API calls; unapproved loans; concurrent/replayed payment confirmation; invalid/duplicate references; forced GL failure and recovery; cancellation and reversals; repayment and payroll reconciliation; existing OFL loans and ordinary payments regression; audit trail. Check expected net movements per company independently against submitted vouchers and actual GL.
