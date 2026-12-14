"""Create verified encrypted backups using a systemd-provided credential."""
import argparse
import fcntl
import os
import re
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

import backup

AUTO_NAME = re.compile(r'folio-auto-\d{8}T\d{12}Z\.folio-backup\Z')


def credential():
    directory = os.environ.get('CREDENTIALS_DIRECTORY')
    if not directory:
        raise ValueError('Run via the configured systemd service; no credential available')
    path = Path(directory) / 'folio-backup-passphrase'
    # systemd provides a read-only credential file, often mode 0400.
    if not path.is_file() or path.stat().st_size > 4096:
        raise ValueError('Invalid backup credential')
    password = path.read_bytes().decode('utf-8')
    if len(password) < 16:
        raise ValueError('Backup passphrase must contain at least 16 characters')
    return password


def prune(directory, keep, new_path):
    if keep < 2 or keep > 365:
        raise ValueError('Retention must be 2 to 365 automatic backups')
    if not new_path.is_file() or not AUTO_NAME.fullmatch(new_path.name):
        raise ValueError('A new verified automatic backup is required before retention')
    candidates = []
    for path in directory.iterdir():
        st = path.lstat()
        if AUTO_NAME.fullmatch(path.name) and stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077:
            candidates.append(path)
    # Always preserve the newly verified file, even if the clock moved back.
    others = sorted((p for p in candidates if p != new_path), key=lambda p: p.name, reverse=True)
    for path in others[keep-1:]:
        path.unlink()
    return max(0, len(others) - (keep-1))


def run(root, directory, password, keep=14):
    if not 2 <= keep <= 365:
        raise ValueError('Retention must be 2 to 365 automatic backups')
    directory = backup.outside_project(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = directory.stat()
    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError('Backup directory must be owned and private (0700)')
    # Serialize automated runs. Manual backups have a different filename prefix.
    lockfd = os.open(directory / '.auto.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lockfd, 'rb') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        files = backup.snapshot(root)
        payload = backup.encrypt(files, password)
        name = 'folio-auto-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.folio-backup'
        path = directory / name
        # A crash before the atomic rename leaves only an ignored partial file.
        partial = directory / (name + '.partial')
        try:
            backup.write_new(partial, payload)
            _, stats = backup.decrypt(partial.read_bytes(), password)
            if path.exists():
                raise FileExistsError('Backup name collision')
            partial.rename(path)
            fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            partial.unlink(missing_ok=True)
        removed = prune(directory, keep, path)
        return path, stats, removed


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--keep', type=int, default=14)
    parser.add_argument('--directory', type=Path, default=Path.home() / 'Backups' / 'folio-encrypted')
    args = parser.parse_args()
    try:
        path, stats, removed = run(backup.ROOT, args.directory, credential(), args.keep)
        print('Verified encrypted backup:', path.name)
        print('Retired automatic backups:', removed)
    except Exception as e:
        # Do not log secrets, database contents, or decrypted credentials.
        print('Scheduled backup failed: ' + type(e).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
