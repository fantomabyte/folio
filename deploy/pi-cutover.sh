#!/usr/bin/env bash
# One guided cutover from Fedora. No public endpoints, no new bank connections.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
umask 077
P=${1:-pi-node1}; S=${2:-pi-node2}
for host in "$P" "$S"; do [[ $host =~ ^([a-zA-Z0-9_.-]+@)?[a-zA-Z0-9][a-zA-Z0-9.-]*$ ]] || exit 1; done
[[ $P != "$S" && ! -e data/.production-retired ]] || exit 1
[[ -z $(git status --porcelain) ]] || { echo 'Commit the deployment code first.' >&2; exit 1; }
[[ -z $(git ls-files 'data/*' '.env*' '*.csv' '*.ods' '*.sqlite*') ]] || { echo 'Potential private files tracked; refusing transfer.' >&2; exit 1; }
for port in 8768 8770; do
  if ss -H -ltn "sport = :$port" | grep -q .; then echo "Stop Folio/Migration Center on port $port first." >&2; exit 1; fi
done
# SSH host keys must be verified by you on first contact; do not bypass SSH checking.
for host in "$P" "$S"; do
  ssh "$host" 'set -e; test "$(id -u)" != 0; for cmd in git python3 ssh-keygen sudo systemctl systemd-creds tailscale ss; do command -v "$cmd" >/dev/null; done; python3 -c "import sys,sqlite3; assert sys.version_info >= (3,11) and hasattr(sqlite3.Connection, \"serialize\")"; test ! -e "$HOME/Projects/folio"; test ! -e "$HOME/.config/folio/replication_key"; hostname; uname -m; df -h "$HOME"'
done
ph=$(ssh "$P" hostname); sh=$(ssh "$S" hostname)
[[ $ph != "$sh" ]] || { echo 'Both SSH targets resolve to the same host.' >&2; exit 1; }
suser=$(ssh "$S" id -un); target="$suser@${S#*@}"
read -rp 'Confirm Plaid Dashboard still shows free Trial, then type FREE TRIAL: ' trial
[[ $trial == 'FREE TRIAL' ]] || exit 1
branch=$(git symbolic-ref --short HEAD)
[[ $branch =~ ^[a-zA-Z0-9_./-]+$ ]] || exit 1
work=$(mktemp -d)
marker=data/.production-retired
( set -o noclobber; printf '%s\n' PREPARING > "$marker" )
retired=0
cleanup() {
  rm -rf "$work"
  if [[ $retired == 0 && $(cat "$marker" 2>/dev/null || true) == PREPARING ]]; then rm -f "$marker"; fi
}
trap cleanup EXIT
source_digest() {
  .venv/bin/python - <<'PYCODE'
import backup, hashlib
files=backup.snapshot(backup.ROOT)
h=hashlib.sha256()
for name, content in sorted(files.items()):
    h.update(name.encode()+b'\0'+hashlib.sha256(content).digest())
print(h.hexdigest())
PYCODE
}
original_digest=$(source_digest)
# Create an independently verified encrypted snapshot including private review files.
.venv/bin/python backup.py create --directory "$work"
[[ $(source_digest) == "$original_digest" ]] || { echo "Source changed during backup." >&2; exit 1; }
backup=("$work"/folio-live-*.folio-backup); [[ ${#backup[@]} == 1 && -f ${backup[0]} ]] || exit 1
mkdir -p "$HOME/Backups/folio-encrypted"; chmod 700 "$HOME/Backups/folio-encrypted"
install -m600 "${backup[0]}" "$HOME/Backups/folio-encrypted/$(basename "${backup[0]}")"
git bundle create "$work/code.bundle" HEAD "refs/heads/$branch"
for host in "$P" "$S"; do
  ssh "$host" 'umask 077; mkdir -p "$HOME/Projects"; mkdir -m700 "$HOME/.folio-cutover"'
  scp -p "$work/code.bundle" "$host:.folio-cutover/code.bundle"
  ssh "$host" "set -e; umask 077; git clone --branch '$branch' \"\$HOME/.folio-cutover/code.bundle\" \"\$HOME/Projects/folio\"; cd \"\$HOME/Projects/folio\"; git remote set-url origin https://github.com/fantomabyte/folio.git; python3 -m venv .venv; .venv/bin/python -m pip install -r requirements.txt httpx; rm \"\$HOME/.folio-cutover/code.bundle\""
done
# Verify the actual primary CPU/Python environment before touching production data.
ssh "$P" 'cd "$HOME/Projects/folio"; env -u FOLIO_LIVE -u FOLIO_SANDBOX -u FOLIO_DEMO -u FOLIO_DB -u FOLIO_AUTO_SYNC_MINUTES -u FOLIO_HTTPS_ORIGIN .venv/bin/python -m unittest discover -s tests -q'
# Pin the secondary SSH host key obtained through the already authenticated SSH channel.
ssh "$S" 'cat /etc/ssh/ssh_host_ed25519_key.pub' > "$work/secondary.pub"
awk -v host="${S#*@}" 'NR==1 && $1=="ssh-ed25519" {print host, $1, $2}' "$work/secondary.pub" > "$work/replication_known_hosts"
[[ -s $work/replication_known_hosts ]] || exit 1
ssh "$P" 'umask 077; mkdir -p "$HOME/.config/folio"; chmod 700 "$HOME/.config/folio"; ssh-keygen -q -t ed25519 -N "" -f "$HOME/.config/folio/replication_key"'
scp -p "$work/replication_known_hosts" "$P:.config/folio/replication_known_hosts"
ssh "$P" 'cat "$HOME/.config/folio/replication_key.pub"' | ssh "$S" 'bash "$HOME/Projects/folio/deploy/pi-node.sh" secondary'
scp -p "${backup[0]}" "$P:.folio-cutover/$(basename "${backup[0]}")"
ssh -t "$P" "bash \"\$HOME/Projects/folio/deploy/pi-node.sh\" primary \"\$HOME/.folio-cutover/$(basename "${backup[0]}")\" '$target'"
# Independently decrypt and validate the secondary copy before retiring Fedora.
ssh -t "$S" "cd \"\$HOME/Projects/folio\"; .venv/bin/python backup.py verify \"\$HOME/Backups/folio-encrypted/$(basename "${backup[0]}")\""
# At this point only encrypted copies and a stopped restored primary exist.
read -rp 'Type CUTOVER to retire Fedora production and start pi-node1: ' confirmation
[[ $confirmation == CUTOVER ]] || { echo 'Primary prepared but not running. Fedora remains authoritative.'; exit 1; }
for port in 8768 8770; do
  if ss -H -ltn "sport = :$port" | grep -q .; then echo 'Folio was restarted; cutover refused.' >&2; exit 1; fi
done
[[ $(source_digest) == "$original_digest" ]] || { echo "Source changed since snapshot; cutover refused." >&2; exit 1; }
systemctl --user disable --now folio-backup.timer
systemctl --user stop folio-backup.service
printf '%s\n' "$P" > "$marker"
retired=1
echo 'Fedora production retired. Do not remove the marker unless Pi production is stopped and data reconciled.'
ssh -t "$P" 'bash "$HOME/Projects/folio/deploy/pi-node.sh" activate'
origin=$(ssh "$P" 'tailscale status --json' | .venv/bin/python -c 'import json,sys; print("https://"+json.load(sys.stdin)["Self"]["DNSName"].rstrip(".")+":8444")')
printf 'Primary active, Fedora retired. Open %s and sign in as folio.\n' "$origin"
