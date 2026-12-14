# Folio v0.4.0: permanent Pi deployment

One guided cutover from Fedora to a single active primary (pi-node1) and an
encrypted backup receiver (pi-node2). The secondary is not an active database
replica. No additional Plaid Items are created. Never run two live instances.

## Prerequisites

- Both Pi hosts accessible by ordinary SSH as non-root users, with verified
  host keys, Python 3.11+ (including SQLite serialize/deserialize), Git, sudo,
  systemd with system-scoped encrypted credentials, and Tailscale installed.
  On Raspberry Pi OS/Debian, `python3-venv` may need to be installed. Tailscale
  MagicDNS and HTTPS must be enabled. The node names appear in public TLS
  certificate transparency logs; the service itself stays private.
- Use an OpenSSH route to pi-node2 for restricted-key replication. If Tailscale
  SSH intercepts the connection and does not honor authorized_keys, replication
  fails closed. Use a verified LAN DNS name/IP for that SSH destination instead.
- The checkout must not already exist at ~/Projects/folio on either Pi. Port
  8768 and Tailscale Serve port 8443 must be free on the primary. Existing
  services are not reset. Use existing approved tailnet ACLs/grants to limit
  access to your devices. Never enable Funnel or router port forwarding.
- Confirm the existing Plaid account is on the free Trial, and retain the
  backup passphrase independently. Folio cannot verify billing status. Check
  Trial status regularly; stop the service if free access ends.

## Cutover

Stop Folio and the Migration Center on Fedora with Ctrl+C. Commit only reviewed
code changes to the current feature branch. Then run from the checkout:

    bash deploy/pi-cutover.sh pi-node1 pi-node2

Use `user@hostname` instead of a bare host if SSH usernames differ. The script
preflights both hosts, asks for FREE TRIAL, creates a verified encrypted bundle,
transfers the committed code via a Git bundle, installs a virtual environment,
and runs the offline suite on the primary. It restores the workspace on the
primary, installs system-scoped service credentials, configures private HTTPS,
sets up a restricted SSH receiver, and verifies the encrypted backup on the
secondary. Enter the existing backup passphrase at the requested prompts.
Enter CUTOVER only after those checks pass. Fedora's backup timer is disabled
and a private retirement marker prevents the normal live launcher and
production migration commands from running there. The primary service and
backup timer start automatically, including on reboot.

The cutover never deletes the original Fedora database. It transfers the live
DB, Plaid key, live configuration, original Rocket Money CSV and all recognized
account mapping/preview/review/decision JSON versions. Scratch stage databases
are not required and are excluded. Backups created by v0.4.0 with optional review
files require v0.4.0 or newer recovery code; old three-file bundles remain
readable. The working database is plaintext on the primary; backups and SSH
transfers of the live workspace are encrypted. Protect the primary's physical
storage, OS account and SSH access.

## Acceptance and operation

Open the printed https://...ts.net:8443 URL on a Tailscale-connected device.
Confirm a login challenge appears, sign in as `folio` with the existing Folio
password, inspect transactions and balances, then edit a noncritical note and
verify it persists. The app retains HTTP Basic authentication over TLS (no new
session-cookie system). Backend listens only on 127.0.0.1; only the exact
configured HTTPS proxy origin is accepted. No public access is configured.

    ssh pi-node1
    sudo systemctl status folio.service
    sudo systemctl list-timers folio-backup.timer
    sudo journalctl -u folio-backup.service -n 30 --no-pager

Daily backup at 02:00 primary local time, 14 automatic backups on the primary.
Each successful backup is verified and replicated via the dedicated restricted
SSH key; the secondary checks the SHA-256 transfer checksum and refuses overwrite.
The initial secondary backup is independently decrypted during cutover. Later
secondary backups should periodically be independently decrypted using
`python backup.py verify PATH` and the original passphrase. Secondary retention
is manual (no remote deletion permission is granted). Monitor disk space and
failed backup/replication units. Older Fedora backups remain on Fedora.

For deferred review, use the existing Migration Center on the primary via an
SSH tunnel, not a public proxy. Start the review process on pi-node1 with its
existing mapping/report/review/decisions arguments. On your workstation:

    ssh -N -L 8770:127.0.0.1:8770 pi-node1

Open http://127.0.0.1:8770 locally. Stop primary folio.service before executing
any incremental production migration and use the existing plan/apply commands
on the primary. Stop the backup timer/service during sensitive maintenance.
Restart them after validation.

## Failure and recovery

The cutover is deliberately not an unattended retry/overwrite tool. If it fails
before CUTOVER, Fedora is still authoritative; the temporary retirement marker
is normally removed. Partial Pi folders/units/keys may remain: inspect and
clean only the newly created resources before retrying. Do not blindly rerun.
If the laptop loses power during preparation, a PREPARING marker may remain.
Confirm the primary never started before removing that marker.

After CUTOVER, never simply restart the old Fedora workspace. If the Pi is
unreachable or activation fails, determine which host is authoritative first.
Stop and disable Pi folio.service and its backup timer before any recovery to
another host. Restore the newest verified encrypted backup to a *new* private
recovery directory using backup.py restore, inspect counts, and explicitly move
the recovered workspace into a clean checkout. Avoid losing changes since the
last backup. The secondary is manual disaster recovery, not automatic failover.
To disable only the Folio Serve listener on the primary, use
`sudo tailscale serve --https=8443 off`; do not reset other Serve services.

After merging/releasing v0.4.0, fetch the release on both Pis and switch to main
only after stopping relevant services and confirming the release contains the
same deployment commit. The Git origin is set to the project's public GitHub
URL. Use the documented safe upgrade workflow for later releases.
