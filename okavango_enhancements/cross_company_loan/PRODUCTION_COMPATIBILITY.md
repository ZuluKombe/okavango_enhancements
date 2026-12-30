# Cross-company loan V1.1.0 — release candidate, not release approval

## Site authorization and migration

- Keep PR #48 draft. Main integration baseline: 96ab9e80e61acd8388565ca1026244cf687724da.
- On the original staging site, a previously enabled V1 setting with no site binding remains valid (migration compatibility). A newly saved enabled configuration must explicitly contain the exact server-side site identity.
- Outside that staging hostname, the existing central executive GL policy must already be enabled and authorized for the actual server-side site. No new site_config flags or edits to GL policy, role assignments, workflows or account mappings are made by this feature.
- Copied staging settings (blank binding or staging hostname) cannot activate another site. The Administrator must explicitly set the actual site name in Cross Company Loan Settings before enabling. A public URL is not a guarantee of the actual Frappe site identity.
- New settings default disabled. Migration only synchronizes schema and creates missing custom fields; it does not bind a site, enable the feature, wrap a resolver, or post anything.
- Administrator must review and back up the site-specific existing salary advance resolver before preparing it; ordinary mapping remains the legacy path. A disabled resolver, incorrect event or missing managed wrapper makes funding unavailable.
- Finance must approve the two ledgers and payment-account mappings independently. Never copy the QA mapping into production.
- Pausing stops new managed preparation and submission. Existing managed documents remain immutable, and coordinated cancellation remains governed by the central GL policy, not the funding switch. A native OCL salary advance cannot bypass an active managed funding journal; this check uses the loan lock and a current read. Existing native OFL and unmanaged OCL routes are not redirected while disabled. Coordinate a pause with Finance; transactions already in progress are not automatically reversed.

## Staging-only release validation

Deploy the candidate to staging, migrate, and confirm exact deployed SHA before testing. Do not merge or deploy live. Use read-only System Console checks with Commit unchecked for identity, metadata, configuration and protected database baselines. For actual test postings use approved segregated test data and reconcile or reverse through the existing workflow. Confirm the original staged resolver is compatible with the exact wrapper/event check.

Retest enabled/disabled, copied database and wrong site configuration (isolated tests, not live); unauthorized settings changes; pending managed journal while paused; cancellation while paused; rollback, concurrency, duplicate reference, wrong mapping, repayment, payroll schedule/deduction; unchanged OFL loans, native unmanaged OCL flow, customer receipts, expense/OPR workflows and IMR. Confirm actual production runtime site and existing GL policy with read-only readiness before release. Production activation must be separately approved and done via Desk; if the central policy is not already active and authorized, stop and resolve separately.

Local standalone results: 76 cross-company loan tests, 23 GL Desk policy tests, 120 IMR tests passed. Python compilation of retrieved modules and settings JavaScript syntax passed. Full Frappe-dependent suite (including customer duplicate scan) requires the staging bench; Frappe is not installed in the standalone runner. No native posting or production activation has been tested by this candidate yet.
