#!/usr/bin/env bash
# Install the OAuth credential locally, with no plaintext token in Git or systemd environment.
set -euo pipefail
umask 077
cd "$HOME/Projects/folio"
[[ $EUID != 0 && -f .env.live && -f data/plaid-live.sqlite3 && ! -e data/.production-retired ]] || { echo 'Active primary required.'; exit 1; }
sourcefile="$HOME/.config/folio/gmail-oauth.pending"
[[ -f "$sourcefile" && ! -L "$sourcefile" && -O "$sourcefile" && $(stat -c %a "$sourcefile") == 600 ]] || { echo 'Missing private pending credential.'; exit 1; }
.venv/bin/python - "$sourcefile" <<'PY'
import sys,json
from pathlib import Path
from gmail_orders import validate_credential
validate_credential(json.loads(Path(sys.argv[1]).read_text()))
print('Private OAuth credential format verified.')
PY
sudo -v
sudo install -d -m 700 /etc/folio
sudo install -d -m 755 /etc/systemd/system/folio.service.d
# Do not replace an existing credential without deliberate operator intervention.
if sudo test -e /etc/folio/gmail-oauth.cred || sudo test -e /etc/systemd/system/folio.service.d/60-gmail.conf; then
  echo 'Gmail credential already installed. Pause/revoke before replacing it; no changes made.'; exit 1
fi
sudo systemd-creds encrypt --name=folio-gmail-oauth "$sourcefile" /etc/folio/gmail-oauth.cred
sudo chmod 600 /etc/folio/gmail-oauth.cred
printf '[Service]\nLoadCredentialEncrypted=folio-gmail-oauth:/etc/folio/gmail-oauth.cred\n' | sudo tee /etc/systemd/system/folio.service.d/60-gmail.conf >/dev/null
sudo systemctl daemon-reload
sudo systemctl restart folio.service
systemctl is-active --quiet folio.service
rm -- "$sourcefile"
echo 'Gmail credential installed. Automatic processing is disabled until enabled in Folio Settings.'
