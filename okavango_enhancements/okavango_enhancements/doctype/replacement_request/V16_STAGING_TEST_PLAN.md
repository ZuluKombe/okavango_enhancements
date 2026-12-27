# V16 Product Bundle replacement — staging release gate

This change uses the original submitted Sales Invoice packed-item snapshot, not
the current Product Bundle definition. The selected component has its own row
identity; ledger evidence can use the original invoice row or packed-row ID.
Kitchen submits a request; Stores posts the linked Repack independently.
No production switch, permission escalation, or automatic stock posting is added.

## Local regression checks
From this directory run:
- `python check_kitchen.py` (88 standalone/mock tests)
- `node check_kitchen.cjs` (client regression assertions)
- `python -m py_compile replacement_request.py`

These checks do not establish real Frappe integration or database concurrency.

## Mandatory staging acceptance
Deploy only this feature branch on an isolated, backed-up staging site; migrate
the child DocType and build assets. Confirm the staging hostname before any
write. Use representative users with existing roles, not Administrator to
simulate restricted roles. Record evidence for each test.

1. Verify both child fields: bundle_parent_row and bundle_item. Check normal
   stock-item invoices and existing draft/submitted requests.
2. Select a stock-posted combo invoice; compare packed snapshot, component
   quantities, units, warehouses and active SLE to the source rows in the UI.
3. Select a partial component quantity; split it across substitutes and verify
   that each allocation preserves the exact component identity and quantity cap.
4. Submit a valid request as Kitchen; verify a single draft Repack, no stock
   posting yet. Submit that Repack as authorized Stores. Verify original stock
   restoration and substitute deduction, actual valuation and balanced GL;
   reconcile original invoice, payment and receivable against baseline.
5. Repeat with other active bundles, multiple quantities, repeated bundle/item
   lines, mixed direct and bundle rows, and a changed Product Bundle definition.
6. Verify insufficient stock, negative-stock restrictions, over-allocation,
   duplicates, prior replacement quantities, malformed/forged source identity,
   wrong warehouse, missing/excess/cancelled SLE, cancelled/returned invoice,
   and no-stock-posting/no-snapshot invoices all fail safely where applicable.
   Non-stock combo parents must never be restored as stock. Direct selected
   rows also require exact original stock-posting evidence, checked again at
   Stores submission; no-stock-posting or missing-ledger direct rows must fail.
7. Confirm unrelated roles cannot create/submit requests or post a linked Repack;
   verify permitted company scope and direct API rejection. Check split row
   tampering and Stock Entry changes cannot bypass saved request validation.
8. Test two concurrent requests against the same source and concurrent stock
   posting, including actual database locks and retry behavior. Check that only
   permitted quantities can be restored, no duplicate Repack is created and
   no unauthorized ledger entries survive a failed transaction.
9. Verify serialized/batched components or substitutes and unsupported packed
   quantity conversions fail closed; these cases are not automatic in V16.
   Historical combos without verifiable invoice stock movements (including
   delivery-note-only issues) require a separate reviewed workflow.
10. Confirm ordinary V15 replacements still work, including split allocations,
    Stores controls and existing settings. Verify no production site was changed.

Do not merge until staging functional, financial, regression, security and
concurrency evidence is reviewed. No production deployment is authorized.
