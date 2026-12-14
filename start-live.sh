#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
umask 077
[[ ! -e data/.production-retired ]] || { echo "Production retired on this host; use the primary server." >&2; exit 1; }
printf '%s\n' 'Check https://dashboard.plaid.com/ for FREE Trial status and remaining Items.' 'Do not continue on a paid plan. Folio cannot independently check billing.'
read -rp 'Type FREE TRIAL to confirm: ' confirmation
[[ "$confirmation" == 'FREE TRIAL' ]] || exit 1
if [[ ! -e .env.live ]]; then
  read -rp 'Plaid Client ID: ' PLAID_CLIENT_ID
  read -rsp 'Plaid Production Secret: ' PLAID_PRODUCTION_SECRET; echo
  read -rsp 'Choose a unique local Folio password (16+ characters): ' FOLIO_LOCAL_PASSWORD; echo
  [[ -n "$PLAID_CLIENT_ID" && -n "$PLAID_PRODUCTION_SECRET" && ${#FOLIO_LOCAL_PASSWORD} -ge 16 ]] || { echo 'Missing credentials or short password.' >&2; exit 1; }
  (set -o noclobber; printf 'export PLAID_CLIENT_ID=%q\nexport PLAID_PRODUCTION_SECRET=%q\nexport FOLIO_LOCAL_PASSWORD=%q\n' "$PLAID_CLIENT_ID" "$PLAID_PRODUCTION_SECRET" "$FOLIO_LOCAL_PASSWORD" > .env.live)
fi
[[ -f .env.live && ! -L .env.live && -O .env.live && "$(stat -c %a .env.live)" == 600 ]] || { echo '.env.live must be your own regular 0600 file.' >&2; exit 1; }
source ./.env.live
unset FOLIO_DEMO FOLIO_SANDBOX FOLIO_DB PLAID_SECRET
export FOLIO_LIVE=1 FOLIO_CONFIRM_FREE_TRIAL=YES
exec .venv/bin/python app.py
