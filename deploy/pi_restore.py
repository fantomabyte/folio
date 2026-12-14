"""Restore a verified encrypted cutover bundle into a fresh checkout only."""
import argparse
import getpass
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import backup


def restore_new(root, files):
    root = Path(root)
    if any((root / name).exists() or (root / name).is_symlink() for name in ('.env.live', 'data')):
        raise ValueError('Refusing to overwrite an existing workspace')
    required = {'data/imports/' + n for n in ('rocketmoney.csv', 'account-map-v5.json',
                'migration-preview-v5.json', 'migration-review-v1.json', 'migration-decisions-v1.json')}
    if not required.issubset(files):
        raise ValueError('Cutover bundle is missing active migration inputs')
    stats = backup.validate(files)
    with tempfile.TemporaryDirectory(dir=root.parent, prefix='.folio-restore-') as tmp:
        dest = Path(tmp) / 'workspace'
        backup.restore(files, dest)
        os.rename(dest / 'data', root / 'data')
        try:
            os.rename(dest / '.env.live', root / '.env.live')
        except BaseException:
            os.rename(root / 'data', dest / 'data')
            raise
    return stats


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('bundle', type=Path)
    p.add_argument('--install-credential', action='store_true')
    a = p.parse_args()
    password = getpass.getpass('Existing backup passphrase: ')
    files, stats = backup.decrypt(backup.private_file(a.bundle).read_bytes(), password)
    if a.install_credential:
        subprocess.run(['sudo', 'test', '!', '-e', '/etc/folio/backup-passphrase.cred'], check=True)
        subprocess.run(['sudo', 'install', '-d', '-m', '700', '/etc/folio'], check=True)
        subprocess.run(['sudo', 'systemd-creds', 'encrypt', '--name=folio-backup-passphrase', '-', '/etc/folio/backup-passphrase.cred'],
                       input=password.encode(), check=True)
        subprocess.run(['sudo', 'chmod', '600', '/etc/folio/backup-passphrase.cred'], check=True)
    restore_new(ROOT, files)
    print('Restored and validated:', stats)


if __name__ == '__main__':
    try: main()
    except (OSError, ValueError, subprocess.SubprocessError):
        raise SystemExit('Restore refused or failed; existing workspace not overwritten. Inspect before retrying.') from None
