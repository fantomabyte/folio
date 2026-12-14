# Migration Center (review only)

Use the local review server to inspect a private Rocket Money migration preview and record decisions. Stop the live Folio process first. The review server never opens the financial database or calls Plaid. No financial changes are performed.

```sh
python migration_center.py --mapping account-map-v5.json --report migration-preview-v5.json --review migration-review-v1.json --decisions migration-decisions-v1.json
```

Open the loopback URL shown in the terminal (default `http://127.0.0.1:8770/`). Sign in with username `review` and the temporary random password printed at startup. The server binds only to IPv4 loopback. Do not publish it, reverse proxy it, or expose it via a tunnel. No external assets are loaded. Stop it with Ctrl+C.

Filter the queue by group type and decision state. Click a group to inspect source records and candidate Folio records. Record a decision, defer, or clear a previous decision. Approval of consolidation is limited to isolated strong pair proposals; manual groups may be deferred or annotated with a recommendation to keep the source records separate. These recommendations cannot resolve competing bank matches or authorize insertion. Bulk approval of previously undecided strong pairs requires typing an explicit confirmation phrase; use it only if you accept every such proposal. Strong pair proposals are not proof of duplicates.

Decisions are saved atomically to the named private JSON file under `data/imports/`. The file can be reopened with the same command. The saved decisions are bound to the digests of the preview, review queue and mapping. The server rejects inconsistent input and mismatched decision files. Regenerating a preview requires a new decision file and renewed review; this tool does not check the current live database. Future execution must independently regenerate and validate the plan and decisions against the live database.

All review material is sensitive, including account masks, amounts and notes. Keep it outside Git and do not share the JSON files. A successful review is not authorization to migrate production. The staging command can consume saved decisions using the procedure below. Backfill queue resolution is not included in this increment.

## Stage saved decisions

Stop the Migration Center and live Folio before staging. Record at least one decision first to create the decision file. The staging command independently validates the original mapping, regenerated preview and review queue, then checks the saved decision document against their digests. Only explicitly approved strong pairs are consolidated. All other review groups, including keep-separate recommendations, remain deferred. A decision document is not a signed authorization; keep it private and do not edit it outside the review interface.

```sh
python migration_execution.py stage --mapping account-map-v5.json --report migration-preview-v5.json --review migration-review-v1.json --decisions migration-decisions-v1.json --output migration-stage-v2.sqlite3
python migration_execution.py rollback --stage migration-stage-v2.sqlite3
```

The command rehearses the selected pairs in memory, commits to a new credential-free staging file, and compares the results. It retains the decision document in the staging journal, including after rollback. The `conditional_pairs` count reflects selected approvals in this mode. The `--decisions` option is mutually exclusive with `--include-strong-pairs`. Do not replace the live database with a staging file. Production migration remains disabled.

### Explicit manual group decisions

For a manual review group, choose **Choose a disposition for each source row**.
Each row can be deferred, inserted as a distinct transaction, linked to an
unchanged active Plaid candidate (retaining Folio metadata), or marked as the
same transaction as another primary source row with matching account, signed
amount and posted/original date. A review note is required. Duplicate choices
must refer directly to a row selected for insertion or linking; a primary
existing candidate cannot be claimed twice. All source metadata is retained in
the ledger, including metadata that differs from the selected primary record.
Old `keep_separate` recommendations remain non-executable; explicitly choose
row dispositions instead. Existing decision documents remain compatible.
The normal `stage --decisions ...` command independently rehearses and commits
these decisions to credential-free staging only. Rollback retains the ledger
and decision document. No live database writes are enabled by this patch.
