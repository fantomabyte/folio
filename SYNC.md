# Synchronization and monitoring

## Manual synchronization

Start Folio normally with `bash start-live.sh`. Check the Plaid dashboard and
confirm the free Trial plan when prompted. On Overview, use **Sync Accounts** for all linked institutions. In Accounts, use **Sync now** for
one institution or **Sync all institutions** for every existing connection.
Neither action creates a new Plaid Item. A failed institution does not prevent
other institutions from syncing. Last attempt, last successful sync and a
sanitized error code are displayed in UTC. Refresh after background updates.

The new `plaid_sync_status` table is created automatically on startup; existing
connection IDs, encrypted access tokens, cursors and user edits are unchanged.
The encrypted backup tool continues to snapshot the entire live database.

## Optional automatic synchronization

Disabled by default for standalone development. Production Pi installations use twelve-hour intervals. To opt in to twelve-hour intervals while Folio is running:

```bash
FOLIO_AUTO_SYNC_MINUTES=720 bash start-live.sh
```

Supported values: `0` (off) or `60` through `1440` (minutes). Invalid values
are rejected at startup. The first scheduled attempt occurs after the selected
interval; subsequent attempts occur after waiting the interval again. Recently
synced connections are skipped. Failed/interrupted connections are paused until
a successful manual sync; investigate the error before retrying. Do not relink
an existing connection to troubleshoot errors. Update/reconnect mode is pending.

Automatic synchronization only runs inside the normal `python app.py` process
with configured credentials and the required live-mode Trial confirmation. It
does not run while the server is stopped. No new financial
products or endpoints are enabled. The Trial plan and remaining eligibility
must still be verified by the operator. Folio cannot detect billing changes;
stop the application if the plan changes or charges appear. To disable the
scheduler, stop Folio and restart with `FOLIO_AUTO_SYNC_MINUTES=0 bash start-live.sh`.

Manual and scheduled sync are serialized within the server process. Run only
one Folio process per workspace. A forced shutdown during a sync may leave a
paused status; retry manually. The sync cursor and financial changes are
committed together. Unexpected scheduler-level failures stop the worker and
print a sanitized error to the terminal. The UI shows the configured interval,
not a live worker health check.

## Existing Raspberry Pi installations

The v0.5.4 installer sets the service interval to 720 minutes on new Pi deployments.
An existing service is not rewritten automatically by a code upgrade. To update it,
create a dedicated systemd drop-in after upgrading and restart the service:

```bash
sudo install -d -m 0755 /etc/systemd/system/folio.service.d
printf '[Service]\nEnvironment=FOLIO_AUTO_SYNC_MINUTES=720\n' | sudo tee /etc/systemd/system/folio.service.d/50-sync-interval.conf >/dev/null
sudo systemctl daemon-reload
sudo systemctl restart folio.service
systemctl is-active folio.service
```

Verify the configured 720-minute interval in Accounts. The installed service
setting takes precedence over an older value in the private environment file.
The first automatic attempt is twelve hours after startup. Use Sync Accounts
if immediate retrieval of Plaid's available data is desired. The paid
Transactions Refresh add-on is not used.
