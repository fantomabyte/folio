# Protected production import

This is a one-time importer for the live Folio workspace. Stop the main app and the Migration Center before planning or applying. Do not run sync or change the mapping, review or decisions between plan and apply. The database must already have the backfill tables; starting and stopping the updated app with automatic sync disabled initializes them.

Run a read-only plan:

```sh
python migration_production.py plan --mapping account-map-v5.json --report migration-preview-v5.json --review migration-review-v1.json --decisions migration-decisions-v1.json
```

The plan re-parses the CSV, checks that the preview and review are still current, validates decisions and rehearses all approved changes. The confirmation digest binds those inputs and the financial snapshot. No bank requests or production database writes are made.

The apply implementation is deliberately separate. It acquires a SQLite reserved write lock, revalidates the plan and creates a private stage. It makes an encrypted recovery bundle outside the repository, independently decrypts and verifies the bundle, then transfers only the journaled changes and source ledger in one transaction. It verifies account balances, bank credentials and cursors, existing unrelated tables, transaction identity, counts, amounts and SQLite integrity before committing. Failure before commit rolls back all SQL changes. The original encrypted backup remains available. A second production migration is refused.

A partially resolved plan may be applied after validating the follow-up resolution functionality described below. Deferred rows are preserved in the database ledger, and the original preview remains the basis for incremental decisions. A committed production migration cannot currently be undone with the staging rollback command. Recovery is through the verified encrypted backup, which can be restored to a separate directory using `backup.py restore`. Never replace a running workspace or staging file with a recovery bundle.

The backfill guard now uses the latest posted or original date of mapped source rows, including deferred ones, plus the existing three-day buffer. This is intentionally conservative and can hold genuinely new bank records for review. No bank records are automatically deleted or merged.

Keep the import files private and Git-ignored. The confirmation digest is not a password, but the detailed inputs and output ledger contain financial records.

## Follow-up deferred resolution

After initial production import, retain the original mapping, preview, review and decision files. They are required to continue the review. The Migration Center still writes decisions only, and its candidate details describe the original snapshot. You may make further decisions for deferred rows (including explicit keep-separate row dispositions for strong pairs), but do not clear or change already applied row dispositions or approvals. A `keep_separate` recommendation alone is not executable; use row dispositions. For partially applied manual groups keep previously applied choices unchanged and replace only `defer` choices.

Stop both services, save the decisions, then run:

```sh
python migration_deferred.py plan --mapping account-map-v5.json --report migration-preview-v5.json --review migration-review-v1.json --decisions migration-decisions-v1.json
```

The plan works on a memory copy, validates the original source ledger and the most recent applied decision document, checks current transaction identities, and simulates only previously deferred rows. If actionable rows remain, repeat with `apply` instead of `plan` and `--confirm` followed by the fresh confirmation digest. The command requires a confirmed backup passphrase and the typed phrase `RESOLVE LIVE`. Each batch creates and independently verifies an encrypted recovery bundle, writes an append-only decision/change journal, and commits atomically. Repeating an applied decision cannot create another transaction. Existing account balances, bank credentials, cursors, and user metadata on existing transactions are preserved. No bank requests are made.

New or changed active Plaid candidates within three days of a source date cause the affected plan to be refused, rather than treating a stale review as approval. Leave such rows deferred until a refreshed candidate review is available. The Migration Center does not yet show which individual decisions are already applied, and it cannot refresh the original candidate list. Do not edit previously applied decisions. A committed batch is recoverable through its pre-resolution backup, not staging rollback. Retain the original import files separately in secure storage; the standard encrypted recovery bundle includes the live database and its source ledger but not these files.
