#!/usr/bin/env bash
# Run as the existing non-root Pi SSH user; never deploy from an untrusted checkout.
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
ROOT=$PWD
U=$(id -un)
[[ $EUID != 0 && $ROOT == "$HOME/Projects/folio" && $ROOT =~ ^/[a-zA-Z0-9_./-]+$ && $U =~ ^[a-zA-Z0-9_-]+$ ]] || { echo 'Use your normal SSH user and ~/Projects/folio.' >&2; exit 1; }
mode=${1:?primary, secondary, or activate}
BACKUPS="$HOME/Backups/folio-encrypted"
CONFIG="$HOME/.config/folio"
mkdir -p "$CONFIG" "$BACKUPS"
chmod 700 "$CONFIG" "$BACKUPS"
if [[ $mode == secondary ]]; then
  # Only the dedicated key can run this fixed receiver; no shell or forwarding.
  read -r pub
  [[ $pub =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+(\ .*)?$ ]] || exit 1
  [[ ! -L "$HOME/.ssh" && ! -L "$HOME/.ssh/authorized_keys" ]] || exit 1
  mkdir -p "$HOME/.ssh"; chmod 700 "$HOME/.ssh"
  touch "$HOME/.ssh/authorized_keys"; chmod 600 "$HOME/.ssh/authorized_keys"
  blob=$(awk '{print $2}' <<< "$pub")
  if grep -Fq "$blob" "$HOME/.ssh/authorized_keys"; then
    echo 'Replication key already present; refusing to add another rule.' >&2; exit 1
  fi
  printf 'restrict,command="/usr/bin/python3 %s/deploy/replicate.py receive --directory %s" %s\n' "$ROOT" "$BACKUPS" "$pub" >> "$HOME/.ssh/authorized_keys"
  echo 'Secondary receiver installed; no banking service or plaintext workspace on secondary.'
  exit 0
fi
if [[ $mode == activate ]]; then
  sudo systemctl enable --now folio.service
  # Verify local login gate and actual authenticated state before starting backup timer.
  set +x
  source ./.env.live
  export FOLIO_LOCAL_PASSWORD
  for i in {1..20}; do
    if .venv/bin/python - <<'PY'
import base64, json, os, urllib.request, urllib.error
url='http://127.0.0.1:8768/api/state'
try:
    urllib.request.urlopen(url, timeout=2)
    raise SystemExit(1)
except urllib.error.HTTPError as e:
    if e.code != 401: raise SystemExit(1)
except OSError: raise SystemExit(1)
req=urllib.request.Request(url,headers={'Authorization':'Basic '+base64.b64encode(('folio:'+os.environ['FOLIO_LOCAL_PASSWORD']).encode()).decode()})
with urllib.request.urlopen(req, timeout=5) as r: state=json.load(r)
assert state['live'] and state['accounts'] and state['transactions']
print('Authenticated live health check:',len(state['accounts']),'accounts,',len(state['transactions']),'visible transactions')
PY
    then break; fi
    [[ $i != 20 ]] || { echo 'Health check failed; stop the Pi before any Fedora rollback.' >&2; exit 1; }
    sleep 1
  done
  sudo systemctl start folio-backup.service
  sudo systemctl enable --now folio-backup.timer
  sudo systemctl --no-pager status folio.service
  sudo systemctl list-timers folio-backup.timer --no-pager
  sudo tailscale serve status
  exit 0
fi
[[ $mode == primary ]] || exit 1
bundle=${2:?Encrypted backup path}; target=${3:?Secondary SSH user@host}
[[ $target =~ ^[a-zA-Z0-9_.-]+@[a-zA-Z0-9][a-zA-Z0-9.-]*$ ]] || exit 1
sudo -v
for unit in folio.service folio-backup.service folio-backup.timer; do
  if sudo test -e "/etc/systemd/system/$unit" || systemctl cat "$unit" >/dev/null 2>&1; then
    echo "Existing system unit $unit; refusing to replace it." >&2; exit 1
  fi
done
[[ -f "$CONFIG/replication_key" && -f "$CONFIG/replication_known_hosts" ]] || exit 1
if ss -H -ltn 'sport = :8768' | grep -q .; then echo 'Port 8768 already in use.' >&2; exit 1; fi
# Refuse to take over an existing Serve/Funnel listener. Leave all other ports untouched.
sudo tailscale serve status --json | python3 -c 'import json,sys; x=json.load(sys.stdin) or {}; assert not any(str(k)=="8443" for k in (x.get("TCP") or {})); assert not any(str(k).endswith(":8443") for name in ("Web","AllowFunnel") for k in (x.get(name) or {})), "Port 8443 in use"'
origin=$(tailscale status --json | .venv/bin/python -c 'import json,sys; from deployment_security import configured_origin; print(configured_origin("https://"+json.load(sys.stdin)["Self"]["DNSName"].rstrip(".")+":8443"))')
# Restore includes the active private review documents; passphrase used once for restore and host-local credential.
.venv/bin/python deploy/pi_restore.py "$bundle" --install-credential
install -m 600 "$bundle" "$BACKUPS/$(basename "$bundle")"
# Verify restricted SSH replication before any live process is enabled.
.venv/bin/python deploy/replicate.py send --directory "$BACKUPS" --target "$target" --key "$CONFIG/replication_key" --hosts "$CONFIG/replication_known_hosts"
# Use system-scoped encrypted credentials (works on systemd >=250; no user credential/linger requirement).
units=$(mktemp -d); trap 'rm -rf "$units"' EXIT
cat > "$units/folio.service" <<EOF
[Unit]
Description=Folio private personal finance
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=$U
WorkingDirectory=$ROOT
Environment=FOLIO_LIVE=1
Environment=FOLIO_CONFIRM_FREE_TRIAL=YES
Environment=FOLIO_AUTO_SYNC_MINUTES=360
Environment=FOLIO_HTTPS_ORIGIN=$origin
ExecStart=/bin/bash $ROOT/deploy/serve-live.sh
Restart=on-failure
RestartSec=15
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
EOF
cat > "$units/folio-backup.service" <<EOF
[Unit]
Description=Folio encrypted backup and secondary replication
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=$U
WorkingDirectory=$ROOT
ExecStart=$ROOT/.venv/bin/python scheduled_backup.py --keep 14 --directory $BACKUPS
ExecStartPost=$ROOT/.venv/bin/python deploy/replicate.py send --directory $BACKUPS --target $target --key $CONFIG/replication_key --hosts $CONFIG/replication_known_hosts
LoadCredentialEncrypted=folio-backup-passphrase:/etc/folio/backup-passphrase.cred
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
TimeoutStartSec=20min
EOF
cp deploy/systemd/folio-backup.timer "$units/"
sudo install -m 644 "$units/folio.service" "$units/folio-backup.service" "$units/folio-backup.timer" /etc/systemd/system/
sudo systemctl daemon-reload
sudo tailscale serve --bg --https=8443 http://127.0.0.1:8768
printf 'Prepared, not started. Private URL: %s\n' "$origin"
