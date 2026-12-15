# Bill intelligence and payment center (v0.6.1)

Open **Payments**. All new tables are in the existing encrypted SQLite backup. No email bodies, attachments, OAuth tokens or IMAP credentials are stored in the database. No payment, transfer, email-send or email-modification endpoint is present.

## Proton and optional Gmail

Proton Bridge runs separately under its dedicated systemd service. Folio uses the existing `LoadCredentialEncrypted=folio-proton-imap` credential, validates the trusted local certificate, connects only to loopback port 1143 with STARTTLS, selects `Labels/Folio-Bills` read-only and uses BODY.PEEK. Gmail bill retrieval is optional and requires a separate Gmail label `Folio-Bills`; it reuses the existing read-only OAuth credential, not the Amazon label. Existing Amazon ingestion is unchanged.

1. Start with **Preview recent emails**. It reads up to the latest 100 messages from the selected label, skips oversized messages and reports counts only; nothing is stored.
2. **Import recent bills** stores only extracted sender, amount, due date, date received, source and review status, with a hashed message identifier for deduplication. Later imports skip known identifiers. Emails outside the latest 100 are not backfilled in this release.
3. Map an exact sender email address to the exact name of a Planning bill. Optional prefill updates a unique unconfirmed item in the period containing the due date, once, if no conflicting amount was found. Confirm the resulting amount against the original statement; a From address alone does not prove authenticity. Missing/ambiguous fields remain review-only. Confirmed or closed plan items are not changed automatically.
4. To confirm an imported amount, select **Review & confirm**, choose the bill item and verify its amount/due date. This recalculates Planning totals immediately. Enable automatic sync only after validating the preview. The worker runs every 30 minutes (first run 30 minutes after service startup); sources are independently opt-in.

Extraction covers explicit US-dollar amount-due and full date labels in text and HTML. Proton PDF attachment extraction is optional: install Debian `poppler-utils` if desired. PDFs are restricted to 4 MiB, the first three pages, an eight-second subprocess deadline and process memory/CPU limits. Encrypted, image-only and unsupported PDFs remain manual review. Gmail PDF attachment retrieval and custom vendor-specific extraction patterns are not implemented. No links in messages are opened. Parser accuracy must be checked against actual vendor templates.

## Plaid liabilities

Confirm the Plaid dashboard still shows the free Trial plan before opting in. Only `/liabilities/get` on existing Items is used; no new Items, relinking or paid payment products. Actual institution coverage varies. An unsupported or consent-required connection is logged as unavailable, not recreated. Sync manually first, then optionally enable the daily worker. Displayed fields include the last statement balance, minimum payment, due date and last payment when provided. A credit card statement balance is NOT the unpaid amount remaining and cannot confirm a planned bill automatically.

Map a connected loan account to a Planning bill and explicitly enable automatic confirmation if desired. Fresh scheduled loan payment evidence can confirm an unconfirmed uniquely matching bill in the current due-date period. Conflicts and previously confirmed bills are never overwritten automatically. Historical estimates use up to three prior confirmed closed-period plan lines; increase/decrease comparisons use earlier applied email evidence. These are not statements or verified amounts owed.

## Payment queue

Select an open paycheck period in Payments, resolve Planning issues, and queue a recommended transfer, card payment or confirmed external bill. Open the bank's official site using its shortcut; verify the recipient, amount, available funds, autopay arrangements and existing payments yourself. Copy amount is a convenience only. Record initiation only AFTER actually initiating the payment outside Folio. No money is moved by Folio. For external bills optionally provide the exact merchant description used on posted bank transactions. A queue entry is a reminder, not a second bill or a bank transaction. Queued entries cannot be duplicated for the same period, route and purpose; a changed plan requires manual reconciliation.

Posted transaction matches are suggestions only. Internal transfers/card payments require unique debit and credit candidates of the same amount within the 14-day post-initiation window, dated within three days of each other. External bills require an exact merchant match. Manually verify the proposed transaction(s) before recording a match. A queued/verified payment does not automatically remove future bills from Planning projections or change account balances; adjust or close the period yourself after reconciling. Never initiate a second payment solely because a match is missing. Portal shortcuts are limited to a small static list of official bank/vendor homepages; use your own bookmarks for others.

## Operations

The existing Folio service, Proton Bridge, Tailscale, credentials and backup configuration are preserved. Bill source workers are disabled until explicitly enabled. Bridge certificate rotation may require refreshing the pinned certificate in the encrypted IMAP credential. The new data and payment APIs use the existing private authentication and Scramble mutation guard. Scramble masks currency displays but is not anonymization; sender names and dates remain visible. Actual provider responses, live email templates, production browser behavior and reboot persistence require local verification.
