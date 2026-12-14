# Folio v0.3.0

Local-only personal finance development preview. This release adds opt-in Plaid live banking for users on the free Trial plan. No payment or transfer API is present. Do not expose the app to a LAN, Tailscale or the internet.

## Install on Fedora

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Live banking (free Trial only)

1. Check https://dashboard.plaid.com/ and verify the team explicitly shows the free Trial plan and a remaining Item slot. If necessary apply at https://dashboard.plaid.com/trial-plan. Never upgrade to a paid plan for this project. The local app cannot check billing status, and local connection count is not Plaid's cumulative count. Removing Items does not restore slots. Do not relink already connected institutions. Connect one institution first.
2. Retrieve Client ID and **Production** Secret from Team Settings / Keys. Do not share these or use the Sandbox Secret.
3. Run `bash start-live.sh` in the project directory. It prompts for Trial confirmation every launch, and saves credentials and your unique local password in `.env.live` (0600, plaintext, gitignored). Protect this file, use full-disk encryption, and do not sync it to cloud storage. To change credentials, stop the app and edit or securely replace the file locally. Never delete the database or encryption key to fix a connection.
4. Visit http://127.0.0.1:8768/ in a desktop browser, sign in as `folio` using the local password you selected, go to Accounts, and link one new institution. Desktop OAuth is intended to use Plaid Link's popup flow without a redirect URI. If a bank requires a redirect or popup fails, stop and report the non-sensitive error rather than relinking. Live OAuth has not been tested in this build.
5. Select Sync now. Posted USD transactions and supported account balances are imported. Initial transaction history requests 90 days. Repeated sync uses a cursor and unique provider IDs, preserving manually edited categories, tags, notes and exclusions. Pending/non-USD transactions are skipped. Some accounts may not be supported by Transactions; investment holdings and detailed liabilities are not implemented. The dashboard is not yet an accurate cash flow report until transfers and repayments are categorized.

## Separate workspaces

- `FOLIO_DEMO=1 python app.py` uses `data/demo.sqlite3` (fictional demo).
- Export `PLAID_CLIENT_ID` and `PLAID_SECRET` (Sandbox secret) then run `FOLIO_SANDBOX=1 python app.py` for `data/plaid-sandbox.sqlite3` and `data/plaid-sandbox.key`. Unset `FOLIO_LIVE` first.
- `python app.py` without mode variables uses `data/folio.sqlite3` for manual data/CSV imports. No bank API calls. Do not import historical data into the live workspace yet; cross-provider duplicate matching is pending.
- `bash start-live.sh` uses `data/plaid-live.sqlite3` and `data/plaid-production.key`. Live and Sandbox tokens use different keys. Basic authentication protects the live browser/API, but is only intended for loopback HTTP. Database contents and local configuration are not encrypted at rest by the app. Use a trusted personal machine with disk encryption. Protect the entire data directory. No remote access until hardened.

## Backup and restore

Stop Folio before backing up. Copy `data/` and `.env.live` to a secure encrypted offline backup. Restore the live database and matching encryption key together; losing the key may prevent access to existing Items and force another connection. Never commit or share these files. The project directory contains no real data when distributed.

## Tests

```bash
pip install httpx
python -m unittest discover -s tests -v
```

26 local automated tests use mock API responses, including live mode and credential separation, local authentication, slot/duplicate guards, and sync behavior. No real requests, browser tests or production bank linking were performed by the developer. Sandbox v0.2.0 passed the user's nine manual checks. Live mode does not implement automatic plan verification, a global quota tracker, reconnect/update mode, scheduled sync, webhooks, secure remote deployment, or cross-provider historical reconciliation. If Plaid changes the plan or shows any charge, stop Folio and do not continue until reviewed.
