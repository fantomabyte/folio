# Live workspace recovery bundles

Stop Folio before creating a backup. From the activated virtual environment:

```sh
python backup.py create
```

The default destination is `~/Backups/folio-encrypted/`. A separate, strong
backup passphrase is required and is not stored by Folio. Keep it in your
password manager; without it the bundle cannot be decrypted. The encrypted
bundle contains the live SQLite snapshot, matching Plaid encryption key and
`.env.live`. It uses AES-256-GCM with a random nonce and a per-bundle scrypt
salt. The database is copied using SQLite's backup API. No bank API is called.

Use the printed path to verify a bundle:

```sh
python backup.py verify /path/to/folio-live-TIMESTAMP.folio-backup
```

Verify checks authenticated encryption, database integrity and whether the
stored Plaid tokens can be decrypted with the bundled key. It does not check
whether Plaid still accepts the tokens or whether configuration is current.

To rehearse recovery, choose a new directory outside the repository on an
encrypted local disk (its parent must exist):

```sh
python backup.py restore /path/to/folio-live-TIMESTAMP.folio-backup \
    --to "$HOME/Backups/folio-recovery-test"
```

This does not touch the running installation or connect to Plaid. The recovered
files are plaintext with private permissions, so protect them and remove the
rehearsal copy when finished. The restore command refuses existing targets.
For real recovery, stop Folio and preserve the current workspace separately
before replacing all three private files together from a verified bundle.
Do not relink institutions simply to recover a local database.

This tool backs up only the live workspace. Demo, manual and Sandbox workspaces
are excluded. The archive is processed in memory and limited to 256 MiB of
uncompressed input. The manual command does not perform automatic backups or retention. The working database and configuration remain
unencrypted by the application; continue using full-disk encryption. Keep an
independent copy of the encrypted backup and passphrase in separate locations.

For optional daily automated backups and automatic-only retention, see
OPERATIONS.md. The manual create, verify and restore commands remain unchanged.
