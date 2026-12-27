# Cross-company employee loan V1 — diagnostic gate

Status: branch implementation published; disabled by default and hard-locked to staging. Local unit tests passed; native Frappe integration, security and full app regression tests are outstanding. Do not merge or deploy to production.

## Read-only staging diagnostic

Run as Administrator on staging only in System Console, with **Commit UNCHECKED**.
This reports metadata and aggregate counts, not employee names or bank numbers. No records are inserted, updated, submitted, or cancelled.

```python
print("=== CROSS-COMPANY LOAN DIAGNOSTICS ===")
if frappe.session.user != "Administrator":
    frappe.throw("Administrator required")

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


## Implementation and rollout gate

The existing salary advance resolver requires an account mapping for the owning company. V1 does NOT change shared Mode of Payment records.
After branch deployment and migration on staging only:

1. Administrator opens Cross Company Loan Settings, keeps Enabled unchecked, and uses Prepare existing salary advance resolver. This wraps the existing script instead of replacing its standard behavior. Save a copy of that site-specific script before activation.
2. Finance confirms actual OCL due-to liability and OFL due-from asset **posting** ledgers. Use neither the inverse direction accounts nor the employee advances ledger as settlement account. New staging-only QA ledgers may be used for testing if approved. Configure and enable on staging.
3. Salary Advance Finance opens an approved OCL application for a newly created sanctioned zero-interest, unsecured term advance. Use Create > OFL-funded Loan Payment to prepare a draft JE, specifying the OFL payment mode and simulated payment reference/date. No actual banking transaction is initiated.
4. Verify JE draft has no GL. Use existing executive approval workflow. The approved OFL JE on_submit generates the native OCL Loan Disbursement in the same transaction, verifies actual GL on both vouchers, and then updates the application. Failure raises and rolls back; no explicit commits.
5. Verify Loan balance, status, native repayment schedule, application references and payroll deduction. Compare GL entries independently. Test cancellation through the approved JE route, including refusal after an existing repayment. Test wrong company, roles, mapping, amount, payment mode/reference, source spoofing, direct LD/JE submission, duplicate or concurrent funding, full rollback, disabled flag and no production endpoint.
6. Run all repository regression tests in the staging bench; record actual output and any fixes. No merge until this passes.

V1 deliberately refuses partial disbursements, secured or interest-bearing loans, and loans with existing disbursements or product charges. Cancellation of a funded loan with posted repayments requires a separately authorised reversal procedure. The local tests do not prove compatibility with the native Lending controller, finance approval hooks, permissions, or Frappe's transaction boundaries.

## Unit tests
`python -m unittest discover -s okavango_enhancements/cross_company_loan -p 'test_*.py' -v`: 26 tests passed locally. Staging integration not yet run.
