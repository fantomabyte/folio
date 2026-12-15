# Folio v0.5.2: transaction enhancements

## Rules

- Optional amount is an absolute dollar amount in the UI and integer cents in the API. Blank matches any amount. Direction determines income or expense. Enabled amount-specific matches take precedence over broad merchant rules; ties retain creation order.
- Create Rule in the transaction editor prefills merchant, amount, direction, category, tags, exclusion and notes from the current fields. Opening a rule or split does not save pending changes to the parent transaction.
- Historical application is off by default. Checking it previews all matching visible transactions, including previously classified ones. Confirmation is required; the server rechecks the preview digest in the write transaction. Rules replace tags and exclusion, and replace category if specified. Nonblank rule notes replace matching notes after confirmation; blank notes preserve them. Existing splits, removed bank records and bank amounts are protected. Historical rule changes are individually audited. Disable or edit a rule to change future behavior; disabling does not reverse previous edits.
- New pristine bank/manual transactions receive the first enabled matching rule. Existing imported history is not automatically changed.

## Category splits

- Choose Split (or Edit split) from a transaction. Enter two to fifty positive allocations, with optional individual tags, exclusion and notes. The backend converts the direction to signed cents and rejects amounts that do not sum exactly to the bank charge. Remove split restores the parent classification.
- The register shows one row and the full original amount; overview, budgets and reports use the allocations, including allocation exclusions. Recurring detection continues to use actual bank records rather than multiple allocations. Search and category/exclusion filters can find allocation metadata. A transaction containing both transfer and non-transfer allocations remains visible when Transfers is unchecked.
- Splits never alter the bank amount, original notes, Amazon link or account. If a later bank update changes the amount, the previous split is retained and marked for review; reporting temporarily uses the original classification and updated bank amount. Repair or remove the stale split in the editor.
- CSV exports retain one row per bank record with `splits` (JSON, signed integer cents) and `split_bank_amount` (integer cents). Existing `amount` remains dollars. SQLite backups include the new allocations and rule fields. Split changes are individually audited and can be undone in recent edit history.

## Labels and logos

- Category and tag chips use the entire configured color with calculated black/white text contrast. Exclusions display Budget, Everything or Mixed for differently excluded allocations.
- The fixed public logo catalog now covers Atmos Energy, Shutterfly, Dutch Bros, USAA, Kohl's and Natural Grocers. The cache ranks raster icons by available pixel dimensions, requests a larger optional public favicon, and avoids replacing a higher-resolution cached image with a lower-resolution one. Merchant websites vary in availability; no external requests are made by the transaction register itself.
- After deploying, refresh the cache on the primary: `.venv/bin/python tools/cache_merchant_logos.py --refresh --favicon-fallback`. This contacts only the fixed public catalog domains and optional public favicon service. It does not read financial records. Existing cache files remain ignored by Git. Browser reload may be required.

## Upgrade

Use the existing backup-protected Pi release upgrade procedure from v0.5.1 to v0.5.2. Schema additions are idempotent. No dependencies, Plaid connections, ports or credentials are changed. Test with synthetic demo data before deploying.
