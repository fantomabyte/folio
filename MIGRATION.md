# Rocket Money migration: read-only preview

This first v0.3.3 increment never writes financial data, calls Plaid, or creates accounts. Stop Folio while previewing. The local backup timer can remain enabled. Keep the existing encrypted backup and Rocket Money account until migration is validated.

1. Place the complete Rocket Money CSV at `data/imports/rocketmoney.csv`. Use a private directory (`chmod 700 data/imports`) and file (`chmod 600 data/imports/rocketmoney.csv`). Verify `git check-ignore data/imports/rocketmoney.csv` returns the path.
2. Run `python migration.py map`. Open `data/imports/account-map.json` locally in a text editor. For each source, compare its institution, name, mask and type to the `targets` list, and set `target_id` to the numeric ID of the correct Folio account. Suggested IDs require exact normalized institution and matching trailing mask, and are not automatically selected. Leave `null` for any unconnected or uncertain account. For multiple source groups referring to the same underlying account, keep exactly one primary source and explicitly set `alias_approved: true` on each secondary source. Alias sources must share normalized institution, account name and account type and the target institution must match. Never approve an alias based on name alone.
3. Run `python migration.py preview`. The terminal prints counts only. Inspect `data/imports/migration-preview.json` privately; it includes original Rocket Money dates, names, descriptions, categories, notes, tags, exclusions and tax flags plus candidate Folio records. Amounts use Folio's signed integer cents (expenses negative).
4. For another preview, choose a new filename: `python migration.py preview --report migration-preview-2.json`. Existing maps and reports are never overwritten.

## Preview statuses

- `exact_match`: one active Plaid transaction with matching account, signed amount, date (posted or original), and normalized merchant; no other amount/date candidates within three days and no competing CSV row. This is a proposal, not proof of identity.
- `metadata_conflict_review`: otherwise exact match but a non-default existing metadata field disagrees. Preserve existing Folio edits until explicitly resolved.
- `ambiguous_review`: amount/date candidates exist but are not a unique exact merchant/date Plaid match.
- `collision_review`: several export rows could refer to one existing transaction.
- `duplicate_source_review`: repeated source date/amount/merchant signature; may be legitimate repeated purchases.
- `alias_duplicate_review`: another source group mapped to the same target has the same amount within three days of a posted or original date. Candidate CSV line numbers and signature matches are recorded, but no row is removed.
- `alias_overlap_review`: a row falls within another alias source's date range, without a nearby same-amount candidate. Retained for review because descriptions, amounts or dates may differ across exports. Both alias statuses retain `pre_alias_status` and existing Plaid candidates.
- `historical_candidate`: no nearby match and the CSV dates precede the oldest currently stored active Plaid transaction for the account by more than three days. This is NOT proof that Plaid will never backfill the transaction.
- `unmatched_review`: mapped account, no qualifying match and insufficient evidence for an older historical transaction.
- `unmapped`: no target account approved.

The next increment must implement confirmed metadata updates, durable import identities, a transaction audit and rollback, and safe historical additions (including reconciliation if Plaid later backfills). No write path exists in this preview. Account aliases, missing masks, merchant normalization, split transactions, differing posting dates and currency differences may require manual review. Rocket Money CSV amounts are interpreted as USD as in Folio's existing CSV importer; verify the source is USD. This tool does not infer starting balances or change current account balances.

All CSV, map, and preview files are sensitive. Keep them in the ignored `data/imports/` folder. Share only the aggregate counts if asking for help. The planner does not add any dependencies or transmit records.

## In-memory rehearsal (no production import)

With Folio stopped, after completing preview and triage, run:

```bash
python migration_rehearsal.py --mapping account-map-v5.json \
  --report migration-preview-v5.json --review migration-review-v1.json
```

Use the filenames from your own mapping and review. The command opens the live database read-only and copies its consistent SQLite snapshot into RAM. It regenerates the preview from that snapshot and the original CSV and mapping, and refuses a stale or altered preview/review. It rehearses ungrouped historical insertions and exact metadata updates first, then separately simulates including one record per strong alias pair, preserving both original source records. Neither scenario approves the pairs or commits anything to production. Manual groups remain deferred in both scenarios. All changes are rolled back in memory and no database copy is written to disk. Counts, signed totals, account balances, foreign keys, and rollback are checked. Original dates, custom names, descriptions and tax flags are preserved in a temporary source-record table for this rehearsal, not yet exposed by the application. Only aggregate results are printed. A future production importer still requires persistent source identities, audited rollback, explicit review decisions, and Plaid backfill reconciliation.

## Persistent staging and rollback (no live writes)

After the in-memory rehearsal passes, keep Folio stopped and run:

```bash
python migration_execution.py stage --mapping account-map-v5.json \
  --report migration-preview-v5.json --review migration-review-v1.json \
  --output migration-stage-v1.sqlite3
python migration_execution.py rollback --stage migration-stage-v1.sqlite3
```

The stage command takes a consistent read-only snapshot of the live database into RAM, revalidates the original CSV, mapping, preview and review queue, and commits the conservative proposal to a new private SQLite file. It copies only accounts, transactions, connected account IDs and removed transaction IDs. It does not copy Plaid access tokens, cursors, configuration, bills, application audit records or credentials. It is not a deployable or restorable Folio database. Never replace the live database with it or run the application against it.

The stage contains a batch ledger, a source ledger retaining every parsed CSV record (including deferred rows), and a before/after change journal. The transaction counts, signed sums, unchanged account balances, foreign keys, source coverage and agreement with the memory rehearsal are validated. Existing metadata is not overwritten if non-default and conflicting. `--include-strong-pairs` can simulate the conditional scenario in a different new staging file, but is not production approval. No existing file is overwritten. Rollback reopens the persistent staging file, refuses changed financial data and restores the original financial snapshot atomically while retaining the source and change ledgers for review. The command rejects ordinary live databases.

All staging files remain sensitive unencrypted local data even though they contain no credentials. Keep them in the ignored private `data/imports/` directory and remove them when no longer needed. Do not share them. Production execution is intentionally not enabled: the future Plaid sync path still needs historical backfill collision handling, production audit/rollback integration and final backup verification. Only aggregate counts are printed.
