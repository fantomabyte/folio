# Amazon email enrichment (v0.5.6)

Optional Gmail read-only integration for a self-hosted Folio live workspace. No new Python packages are required. The Gmail API requests only `Folio-Amazon` labeled messages; the OAuth scope itself is mailbox-wide read access. No email is sent, deleted, marked read, relabeled, or forwarded by Folio. No Amazon login, tracking pixels, remote product links, or attachments are fetched. Google remains the email provider; parsing and matching happen on the primary. Only message-ID hashes and extracted order facts are persisted, not raw messages. All displayed extracted text is escaped.

## Authorization and deployment

Use a Desktop OAuth client in a Google project with Gmail API enabled. Use an existing Personal mode project if available. Never upload credentials to chat or commit them. On the development workstation after applying the patch:

```
.venv/bin/python tools/gmail_authorize.py /path/to/downloaded-client.json
```

The loopback authorization uses a random state, PKCE, TLS for Google requests, and read-only access. The script checks that the account has the intended label and stores a private refresh credential at `~/.config/folio/gmail-oauth.json`. A Personal mode or correctly published personal-use OAuth project avoids weekly Testing-mode expiry. If authorization is denied, confirm your project configuration rather than broadening the permission. Authorization has a five-minute limit.

Publish and upgrade Folio using `deploy/pi-upgrade-release.sh` first. Then send the credential through SSH (not into the repository):

```
ssh pi-node1 'umask 077; mkdir -p ~/.config/folio; set -C; cat > ~/.config/folio/gmail-oauth.pending' < ~/.config/folio/gmail-oauth.json
ssh -t pi-node1 'cd ~/Projects/folio && bash deploy/pi-gmail-credential.sh'
```

The installer uses systemd encrypted credentials, restarts only Folio, and removes the pending file after verifying the service is active. After verification, delete the temporary workstation refresh credential if it is no longer needed. Keep the Desktop client download privately or revoke it if no longer in use. Do not share authentication URLs, tokens, OAuth files, order contents, or server credentials. Do not use `cat` to display a credential. The host-bound encrypted Gmail credential is deliberately not part of Folio's replicated backup; a disaster recovery host must be authorized separately. The extracted events are in the encrypted SQLite backup.

## Start safely

Open Data & settings > Automatic Amazon email enrichment. Choose **Preview recent emails** (up to 20 messages from the last 30 days). Preview counts only; it does not import messages or modify financial data. If the recognition rate is unexpectedly low, leave ingestion paused and inspect the parser using redacted examples of the email layout. Enable automatic sync only after the preview, then use **Sync Amazon Orders** to start immediately. A background worker runs every 30 minutes while the production process is running. Pause disables future processing; it does not delete imported data or unlink orders. A new preview is required to resume. Existing Plaid sync remains independent.

The initial historical search starts 30 days before the earliest local bank record (or one year ago if empty). Each cycle scans at most one 20-message recent page plus one 20-message historical page. Progress is checkpointed and message hashes deduplicate overlapping pages. Large histories take many cycles; recent messages are scanned in rolling 30-day windows and may be delayed during a large recent scan. If disconnected for more than 30 days after the historical pass, some late-arriving or old relabeled messages may require a separate recovery scan. Expired page tokens are reset; no Gmail state is modified. API errors are reported without raw response bodies or credentials. If authorization is revoked or Google rotates the refresh credential, reconnect manually.

## Conservative matching

Synthetic fixtures cover explicit labeled order IDs, item descriptions, US-dollar totals, payment suffixes, authenticated senders, and shipment notices. Actual Amazon templates vary and must be validated using the live preview. Only direct messages from amazon.com with a Google DMARC pass are accepted. HTML item links are parsed locally, never opened by the ingestion process. A strong automatic candidate needs a single order ID, explicit full shipment, explicit amount charged (not merely order total), item descriptions, and one explicit payment card suffix, with no evidence of mixed payment, partial shipment, or conflicting totals. The bank-side match requires that same suffix, exact amount, an appropriate posting date and unique candidates. The shipment receipt date is a conservative matching anchor when the original order date is unknown. Existing export or verified invoice records and their links are never overwritten by email ingestion. Later contradictory emails can disable further automatic linking, but cannot silently remove an existing link. Review-only messages, refunds, cancellations, partial shipments and ambiguous matches require manual verification. Use the existing Link order control from Transactions after verifying the actual charge in Amazon. This release does not automatically reconcile refunds or multiple shipments, nor does it guarantee recognition of every Amazon template. The review panel shows the latest 50 unmatched or refund/cancellation events, not a complete paginated work queue.

## Disconnect/recovery

Pause in Settings, then revoke access from Google account security if desired. To reconnect, stop Folio, remove the old `60-gmail.conf` drop-in and old encrypted Gmail credential only, reload systemd, restart Folio, and follow the authorization procedure again. Do not remove other systemd drop-ins or backup credentials. On an authorization failure, automatic ingestion is paused. No new Plaid Items, paid refresh endpoint, or paid hosting is introduced.
