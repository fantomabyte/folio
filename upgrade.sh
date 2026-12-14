#!/usr/bin/env bash
# Conservative upgrade of the local main branch to an already fetched release.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
root=$PWD
[[ $# == 1 && "$1" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo 'Usage: bash upgrade.sh vX.Y.Z (fetch tags first)' >&2; exit 1; }
[[ $(git branch --show-current) == main ]] || { echo 'Switch to main first' >&2; exit 1; }
[[ -z $(git status --porcelain) ]] || { echo 'Working tree must be clean' >&2; exit 1; }
commit=$(git rev-parse --verify "refs/tags/$1^{commit}")
git merge-base --is-ancestor HEAD "$commit" || { echo 'Only fast-forward upgrades are supported' >&2; exit 1; }
git merge-base --is-ancestor "$commit" refs/remotes/origin/main || { echo 'Release must be on fetched origin/main' >&2; exit 1; }
[[ $(git rev-parse HEAD) != "$commit" ]] || { echo 'Already at requested release'; exit 0; }
# Stop the server yourself. A port check is a precaution, not a process lock.
.venv/bin/python - <<'PY'
import socket
with socket.socket() as s:
    try: s.bind(('127.0.0.1', 8768))
    except OSError: raise SystemExit('Stop Folio before upgrading (port 8768 is in use)')
PY
# Never let the scheduler race a code upgrade or retention operation.
if systemctl cat folio.service >/dev/null 2>&1; then
  for unit in folio.service folio-backup.timer folio-backup.service; do
    if systemctl is-active --quiet "$unit"; then echo "Stop $unit before upgrading" >&2; exit 1; fi
  done
else
  systemctl --user show-environment >/dev/null || { echo "Cannot verify user backup services are stopped" >&2; exit 1; }
  for unit in folio-backup.timer folio-backup.service; do
    if systemctl --user is-active --quiet "$unit"; then echo "Stop $unit before upgrading" >&2; exit 1; fi
  done
fi
if ! git diff --quiet HEAD "$commit" -- requirements.txt; then
  echo 'Dependencies changed. Review release instructions and upgrade dependencies manually.' >&2; exit 1
fi
# Refuse a target that would track an ignored private file or directory.
if git ls-tree -r --name-only "$commit" | grep -Ei '(^|/)(data|backups|secrets|\.venv)/|(^|/)\.env($|\.)|\.(key|pem|sqlite3?|db|ods|xlsx|csv|folio-backup)$' ; then
  echo 'Target tracks potentially private files; inspect manually.' >&2; exit 1
fi
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
umask 077
git archive "$commit" | tar -xf - -C "$scratch"
# No live credentials or mode flags in the candidate test process.
(cd "$scratch" && env -u FOLIO_LIVE -u FOLIO_SANDBOX -u FOLIO_DEMO -u FOLIO_DB -u FOLIO_AUTO_SYNC_MINUTES -u FOLIO_CONFIRM_FREE_TRIAL -u PLAID_CLIENT_ID -u PLAID_SECRET -u PLAID_PRODUCTION_SECRET -u FOLIO_LOCAL_PASSWORD "$root/.venv/bin/python" -m unittest discover -s tests -v)
read -rp "Create verified backup and fast-forward to $1? Type UPGRADE: " answer
[[ "$answer" == UPGRADE ]] || exit 1
.venv/bin/python backup.py create
# No application startup or database migration is performed here.
git merge --ff-only "$commit"
printf '%s\n' 'Upgrade installed. Review release notes, then start Folio and validate. Re-enable your backup timer if desired.'
