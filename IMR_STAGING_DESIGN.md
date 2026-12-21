# Okavango Foods Limited — Internal Material Request (IMR)
Staging feature branch. Scope: OFL only. No production deployment or business transaction testing.

## Installation and configuration
Deploy this feature branch to the OFL staging bench, not a production bench. Take a staging backup first. Migration seeds six roles, adds the two Stock Entry traceability fields, and installs the native workflow alongside standard DocTypes, reports and Workspace. Existing MR, replacement, OPR and finance workflows remain registered. IMR posting and optional custom email reminders are disabled by default; no employee roles are assigned automatically.

Before acceptance testing:
1. Confirm actual installed ERPNext/Frappe versions and app revision; this design targets ERPNext 15.129.3 / Frappe 15.131.1 observed on staging.
2. Verify the existing Gifts and Donations Stock Entry Type has purpose Material Issue. Do not create a duplicate.
3. Assign approved staff the six IMR roles as appropriate; review all cumulative permissions and User Permission records. Finance Reviewer/Canceller receive permlevel 1 visibility; no extra Stock Entry access granted. Requester has Select access to Item and UOM, not additional stock rights.
4. Finance populates prohibited accounts and deterministic company/purpose/department expense and cost-centre mappings. No guessed accounts or mappings.
5. Confirm valid Item defaults, actual quantity and UOM precision, site negative-stock policy, native outward batch setting, expiry-based picking where appropriate. Do not alter global settings automatically.
6. Set Operations and COO escalation users, confirm notification recipients and templates before enabling reminders. Native workflow email alerts enabled; custom emails use transactional Email Queue and a per-event unique log.
7. Enable IMR posting specifically for acceptance tests only after configuration checks. Complete the guide's acceptance suite (including race, rollback, API bypass, item permissions, SLE/GL, batch and cancellation checks) and retain evidence before production rollout.

## Operational behavior
Draft → Pending Approval → Approved – Stock Posted / Rejected. Only a saved pending request can be approved by another active OFL employee with IMR Approver. The controller posts and submits one native Material Issue with company-specific warehouse and Finance-controlled account mapping inside the approval transaction. No target warehouse, manual ledger writes, global commits, or second Store issue. Future-date approval is blocked. Stores receives a valuation-free picking list and confirms all items; requester acknowledges receipt. Authorized cancellation before physical issue reverses the original Stock Entry; after physical issue, use a separately controlled return/correction.

## Staging gates
Do not remove or disable existing native Stock Entry workflows or hooks. Verify cumulative standard Stock Entry/GL/report permissions; report access outside IMR is governed by the user's existing roles. Validate Link permissions, field visibility, document cancellation and native bundle conventions against installed data. The dashboard links from the Workspace; financial cost charts are visible only to Finance/Canceller. Reconcile actual ledger values after inventory revaluation. Notification scheduler requires an enabled scheduler and email queue.

## Rollback
Disable IMR posting in Settings, temporarily deactivate the workflow if management authorizes, reconcile all generated Stock Entries, and reverse eligible transactions only via controlled cancellation. Preserve historical records and never delete ledgers or restore an old production backup indiscriminately.

## Acceptance checklist (not executed during the design phase)
- Request form: own draft, active Employee identity, valid UOM and whole-number quantities, alternate UOMs, disabled/non-stock item, absent warehouse, no impersonation.
- Workflow/API: pending without stock movement, reject with saved reason, requester cannot approve, self-approval prohibited, approver cannot alter items, future required date blocked, direct submit rejected, role and company scope, field masking, direct API, list, report, export and share security.
- Posting: one submitted Gifts and Donations Material Issue; multi-warehouse rows, duplicate items, insufficient stock, invalid mapping, prohibited account, actual SLE/GL and current valuation; race between two approvers and concurrent stock issue; no manual ledger writes.
- Rollback: forced Stock Entry failure and forced parent submission failure leave no orphan entry/bundle; retry cannot duplicate. Direct edit/cancel/delete of generated SE blocked.
- Batch: native outward bundle, correct item/warehouse/quantity, expired/disabled/insufficient batch blocked, exact stored batch physical picking, serial handling.
- Fulfilment: only authorized Stores, no second entry, all quantities released, only requester acknowledges, repeat actions blocked.
- Cancellation: save reason, reverse before issue, deny after issue/receipt, failure rolls back both documents, preserve audit trail.
- Notifications: pending, approved, rejected, issued, cancelled, reminder/escalation and no duplicate emails; no successful-post email on rollback.
- Workspace/reports: role-based cost visibility, nine reports, current valuation after repost, zero unexplained reconciliation findings. Retain screenshots, request/SE IDs, SLE/GL evidence, failure and cancellation evidence.

The code has not been executed against the staging database in this design phase. Do not enable or release to production until tests pass and approved mappings, role assignments, stock settings and tax treatment are confirmed.
