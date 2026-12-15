#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
umask 077
[[ ! -e data/.production-retired && -f data/plaid-live.sqlite3 && -f data/plaid-production.key ]] || { echo 'Active production workspace required' >&2; exit 1; }
[[ -f .env.live && ! -L .env.live && -O .env.live && "$(stat -c %a .env.live)" == 600 ]] || exit 1
service_sync_interval=${FOLIO_AUTO_SYNC_MINUTES-}
source ./.env.live
# The systemd setting takes priority over a stale value in the private env file.
if [[ -n $service_sync_interval ]]; then export FOLIO_AUTO_SYNC_MINUTES="$service_sync_interval"; fi
unset FOLIO_DEMO FOLIO_SANDBOX FOLIO_DB PLAID_SECRET
[[ ${FOLIO_CONFIRM_FREE_TRIAL:-} == YES ]] || { echo 'Explicit free Trial authorization required' >&2; exit 1; }
exec .venv/bin/python app.py
