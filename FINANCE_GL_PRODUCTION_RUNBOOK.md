# Okavango Finance GL Approval - Production Release Runbook

## Release status
PREPARATION ONLY - NOT AUTHORISED FOR PRODUCTION.

Source baseline:
- okavango_enhancements: b706e40
- expense_request: 4c14374

Neither revision is confirmed deployed to live.
The Expense Request revision also requires an authorised Git remote.

## Required functional behaviour
- Finance prepares outgoing payments and journal entries.
- Only a named, independently acting CEO or COO gives final approval.
- A preparer cannot approve their own transaction.
- Approved Expense Entries create controlled Journal Entries.
- Existing customer receipts remain functional.
- No duplicate automatic Expense Journal Entries.
- Existing OPR and supplier-payment behaviour is preserved.
- Historical submitted Rejected Expense Entries remain unchanged.

## Known live baseline
- Payment Entry executive workflow: exists, inactive.
- Journal Entry executive workflow: exists, inactive.
- Expense Approval workflow: exists, active.
- Finance preparer has overlapping elevated accounting/admin roles.
- Dedicated customer receipt poster role: missing on live.
- Expense Entry executive approval audit fields: absent from
  the supplied live Customize Form export; recheck before migration.
- Live application Git revisions and Finance GL feature flag:
  not yet independently verified.

## Production prerequisites
[ ] Verify live deployed Git revisions for both applications.
[ ] Verify registered event hooks and runtime site guard.
[ ] Verify CEO/COO exact named-user allowlist without exposing secrets.
[ ] Obtain approved role and permission matrix.
[ ] Obtain named, authorised receipt-poster user mapping.
[ ] Resolve the Finance preparer's elevated-access risks.
[ ] Obtain complete database and file backups.
[ ] Export original Workflow, Custom Field, Role and
    Custom DocPerm configurations for restoration.
[ ] Confirm live historical Rejected Expense Entry count.
[ ] Validate a writable staging copy of the current live baseline.
[ ] Complete and review the guarded migration executor.
[ ] Obtain explicit production change authorisation.

## Migration principles
1. Do not execute clone-only installers against live.
2. Do not recreate the existing three workflows.
3. Do not enable executive workflows automatically.
4. Add only missing, validated Expense Entry audit fields.
5. Preserve existing Sales User receipt workflow routing.
6. Grant the dedicated receipt-poster role only to approved users.
7. Update Expense Approval only after a strict baseline comparison.
8. Preserve historical Rejected records and approval evidence.
9. Do not modify other accounting roles or DocPerms automatically.
10. Fail closed if the live baseline differs from the approved plan.

## Writable staging acceptance tests
[ ] Finance preparer cannot approve own Expense Entry.
[ ] Finance preparer cannot bypass JE/PE executive approval.
[ ] CEO or COO can approve independently.
[ ] Unauthorised user and Administrator bypass attempts fail.
[ ] Approved Expense Entry creates exactly one valid JE.
[ ] Repeated hooks do not create duplicate JEs.
[ ] Customer receipts work for approved dual-role users.
[ ] Unauthorised or malformed receipts are rejected.
[ ] Supplier payments and internal transfers remain controlled.
[ ] Returned Expense Entry can be corrected and resubmitted.
[ ] Historical submitted Rejected records are unchanged.
[ ] Existing OPR-linked journals remain valid.
[ ] Cancellation paths and GL balances remain correct.
[ ] Migration dry-run, repeat execution and rollback pass.

## Controlled activation
After successful staging tests and approval, the live
administrator must install the exact authorised revisions,
check schema and hooks, perform the approved migration, verify
permissions and only then activate the intended workflows and
feature flag in the agreed maintenance window.

Production actions require separate explicit authorisation.

## Rollback
- Record the deployment revisions and every configuration change.
- Retain database/file backups and original workflow exports.
- Test restoration on writable staging before live activation.
- Stop new affected transactions before attempting rollback.
- Do not erase ledger entries to simulate rollback.
- Reconcile submitted vouchers, linked JEs and GL balances.
- Restore configuration and applications only through an
  administrator-reviewed, transaction-aware rollback procedure.
- Preserve audit fields and historical approval evidence.
- Verify customer receipts and legacy expense posting after
  any feature-flag change.

## Not included in this checkpoint
- An authorised production migration executor.
- Verified live application revisions.
- Actual production role assignments or permission changes.
- Writable staging migration and rollback results.
- Production deployment approval.
