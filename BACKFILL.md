# Historical Plaid backfill review

This change is a prerequisite for production Rocket Money migration. It does not enable that migration or resolve any held bank records.

## Policy

- On each sync, determine the latest posted date of transactions whose external key begins `rm:` for each local account. These are the persistent historical import keys produced by the staging engine.
- Hold previously unseen posted USD Plaid transaction IDs for that account at or before that date plus three calendar days, including older records and those with different amounts or descriptions. Accounts without such history use normal sync behavior.
- Existing Plaid IDs continue to update normally, preserving transaction metadata. A previously held ID stays held even if its date changes. Removed or currently unavailable held records are retained with their status and excluded from the active hold count.
- The queue and Plaid cursor commit in the same SQLite transaction. Replayed IDs update one queue record. An unsuccessful database write does not advance the cursor.
- The queue stores the provider key, item and local account IDs, posted date, merchant, signed cents, status and last update time. It does not store access tokens. The encrypted database backup includes the queue.
- The Accounts panel and single-institution sync notice display the count of active held records. Held records are not in the transaction register, export or spending totals. Bank balance snapshots still update normally.

## Limitations

This is a conservative hold policy, not automated deduplication. It can defer legitimate transactions, and does not prove that all duplicate candidates are caught (for example, dates shifted beyond the buffer, existing provider IDs modified into overlap, different local accounts, or source records not yet imported). A review and resolution interface is still required before production import. No holds are automatically released or deleted. Do not downgrade the sync code after importing historical data; older versions lack this safeguard.

## Validation

Run the full offline unit test suite. No live Plaid calls are needed. The tests exercise held/replayed/modified/removed IDs, account isolation, cutoff boundary, known ID updates, and transactional rollback. With no imported `rm:` transactions, ordinary live synchronization continues unchanged.

## Resolving held records

In Accounts, select **Review held transactions** when the pending count is nonzero. Review one held bank record at a time. Import it separately only if it is a distinct transaction. Link only to a verified exact historical match (same account, posted date, signed amount and case-insensitive merchant). If uncertain, cancel. Linking retains the local transaction ID and metadata, changes its external key to the bank identifier and makes later bank updates/removals authoritative. The original historical cutoff is retained. The private resolution journal stores before/after records and the held record. This operation is atomic and rejects stale records or candidates. It does not contact Plaid. There is no standalone undo for this resolution yet; retain verified encrypted backups. Rocket Money migration remains staging-only.
