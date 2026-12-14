# Scheduled backups and upgrades

The manual backup workflow in BACKUPS.md remains available and unchanged.
Scheduled backups use the same encrypted recovery format and snapshot SQLite
with its backup API while Folio is running. Do not change the live credential
file or Plaid key, restore a database, or run upgrades during a backup.
No banking API calls are made by the backup service.

## Optional Fedora daily timer

The supplied user-level systemd units assume the checkout is at
`~/Projects/folio` with `.venv` installed. Requires systemd 256 or later
with user-scoped encrypted credentials supported by the host. Keep the backup
passphrase in your password manager independently of systemd. User-scoped
credentials protect the stored passphrase, but code running as your user can
potentially recover it; use full-disk encryption. Do not enable the timer on
an untrusted machine. No plaintext credential file is intentionally written.

From a Bash terminal, run once (choose the same passphrase as manual backups):

```bash
umask 077
mkdir -p ~/.config/folio ~/.config/systemd/user
chmod 700 ~/.config/folio
read -rsp 'Backup passphrase: ' FOLIO_BACKUP_PASSPHRASE; echo
if [[ ${#FOLIO_BACKUP_PASSPHRASE} -ge 16 && ! -e ~/.config/folio/folio-backup-passphrase.cred ]]; then
  printf '%s' "$FOLIO_BACKUP_PASSPHRASE" | systemd-creds encrypt --user --name=folio-backup-passphrase - ~/.config/folio/folio-backup-passphrase.cred
else
  echo 'Short passphrase or existing encrypted credential; not overwritten.'
fi
unset FOLIO_BACKUP_PASSPHRASE
```

If credential creation fails, do not proceed; manual backups still work.
Never send credentials or passphrases to GitHub or support. Next:

```bash
install -m 644 deploy/systemd/folio-backup.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user start folio-backup.service
journalctl --user -u folio-backup.service -n 20 --no-pager
```

Verify the resulting bundle with `python backup.py verify PATH` using your
saved passphrase before enabling the timer:

```bash
systemctl --user enable --now folio-backup.timer
systemctl --user list-timers folio-backup.timer
```

The timer runs daily at 02:00 local time when the user service manager is
available. Persistent scheduling catches a missed calendar run when it next
activates; this does not guarantee a backup while powered off or logged out.
Default retention is 14 successful automatic backup filenames; set `--keep`
(2 through 365) in a user service override if needed. Manual `folio-live-*`
bundles are never pruned by this service. The automated service validates the
new on-disk archive before retiring older automatic bundles; it does not
independently decrypt every old bundle before deletion. Keep independent
verified manual backups, including before upgrades. The working database is
still plaintext. Test recovery periodically with the manual restore command.

Disable with `systemctl --user disable --now folio-backup.timer`; stop any
running service separately before maintenance. Do not delete the credential
until you have retained the passphrase independently.

## Upgrade preflight

`bash upgrade.sh vX.Y.Z` is for a future trusted release, not a feature branch.
Stop Folio and stop the backup timer and service, switch to a clean `main`,
then `git fetch origin --tags`. Do not pull the new code first. The script
accepts only a fast-forward tag on fetched origin/main, refuses dependency
changes or potentially private tracked paths, tests the candidate in a
scratch directory without live credentials, prompts for a verified manual
backup, then fast-forwards the code. It does not install dependencies,
automatically migrate databases, or start the app. Review release notes for
schema changes and restore/rollback guidance. This is not a transactional
code-and-database rollback mechanism. Only use trusted release code; a test
suite is not a sandbox. Restart the backup timer after verifying the release.
