"""Encrypted, local-only recovery bundles. No bank API calls or live restores."""
import argparse
import getpass
import io
import os
import re
import sqlite3
import stat
import sys
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

ROOT = Path(__file__).resolve().parent
FILES = ('.env.live', 'data/plaid-production.key', 'data/plaid-live.sqlite3')
REVIEW_FILE = re.compile(r'data/imports/(?:rocketmoney\.csv|account-map(?:-v[0-9]+)?\.json|migration-(?:preview|review|decisions)(?:-v[0-9]+)?\.json)\Z')
MAGIC = b'FOLIO-BACKUP-1\x00'
MAX_SIZE = 256 * 1024 * 1024


def key_for(password, salt):
    return Scrypt(salt=salt, length=32, n=2**17, r=8, p=1).derive(password.encode('utf-8'))


def private_file(path):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_mode & 0o077 or st.st_uid != os.getuid():
        raise ValueError('Expected an owned private regular file: ' + path.name)
    if st.st_size > MAX_SIZE:
        raise ValueError('Recovery file exceeds size limit')
    return path


def valid_names(names):
    names = list(names)
    return (len(names) == len(set(names)) and set(FILES).issubset(names)
            and all(n in FILES or REVIEW_FILE.fullmatch(n) for n in names))


def validate(files):
    if not valid_names(files) or not files['.env.live']:
        raise ValueError('Incomplete recovery bundle')
    box = Fernet(files['data/plaid-production.key'])
    with closing(sqlite3.connect(':memory:')) as c:
        c.deserialize(files['data/plaid-live.sqlite3'])
        if c.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('Database integrity check failed')
        for table in ('accounts', 'transactions', 'audit', 'plaid_items'):
            c.execute('SELECT 1 FROM ' + table + ' LIMIT 1').fetchall()
        tokens = c.execute('SELECT token FROM plaid_items').fetchall()
        for (token,) in tokens:
            try:
                if not box.decrypt(token).startswith(b'access-production-'):
                    raise ValueError('Unexpected token environment')
            except InvalidToken:
                raise ValueError('Database and encryption key do not match') from None
        return {'accounts': c.execute('SELECT COUNT(*) FROM accounts').fetchone()[0],
                'transactions': c.execute('SELECT COUNT(*) FROM transactions').fetchone()[0],
                'connections': len(tokens)}


def snapshot(root):
    # SQLite backup includes committed WAL data; keep credentials/key stable during snapshot.
    root = Path(root)
    if (root / 'data').is_symlink():
        raise ValueError('Refusing symlinked data directory')
    files = {name: private_file(root / name).read_bytes() for name in FILES[:2]}
    db = private_file(root / FILES[2])
    src = sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)
    dst = sqlite3.connect(':memory:')
    try:
        src.backup(dst)
        image = bytearray(dst.serialize())
        # SQLite deserialize requires rollback journal format, not WAL.
        # The backup API has already copied committed WAL pages into the image.
        image[18:20] = b'\x01\x01'
        files[FILES[2]] = bytes(image)
    finally:
        src.close()
        dst.close()
    imports = root / 'data' / 'imports'
    if imports.exists() or imports.is_symlink():
        if imports.is_symlink() or not imports.is_dir() or imports.stat().st_mode & 0o077:
            raise ValueError('Private import directory required')
        for path in sorted(imports.iterdir()):
            name = 'data/imports/' + path.name
            if REVIEW_FILE.fullmatch(name):
                files[name] = private_file(path).read_bytes()
    if sum(map(len, files.values())) > MAX_SIZE:
        raise ValueError('Backup exceeds size limit')
    validate(files)
    return files


def encrypt(files, password):
    if len(password) < 16:
        raise ValueError('Use a backup passphrase of at least 16 characters')
    if sum(map(len, files.values())) > MAX_SIZE:
        raise ValueError('Backup exceeds size limit')
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        if not valid_names(files):
            raise ValueError('Unexpected backup files')
        for name in sorted(files):
            z.writestr(name, files[name])
    salt, nonce = os.urandom(16), os.urandom(12)
    header = MAGIC + salt + nonce
    return header + AESGCM(key_for(password, salt)).encrypt(nonce, stream.getvalue(), header)


def decrypt(payload, password):
    offset = len(MAGIC)
    if not payload.startswith(MAGIC) or len(payload) < offset + 44 or len(payload) > MAX_SIZE + 1048576:
        raise ValueError('Invalid or unsupported recovery bundle')
    salt, nonce = payload[offset:offset+16], payload[offset+16:offset+28]
    header = payload[:offset+28]
    try:
        plain = AESGCM(key_for(password, salt)).decrypt(nonce, payload[offset+28:], header)
    except InvalidTag:
        raise ValueError('Incorrect passphrase or damaged backup') from None
    with zipfile.ZipFile(io.BytesIO(plain)) as z:
        info = z.infolist()
        if not valid_names(x.filename for x in info) or sum(x.file_size for x in info) > MAX_SIZE:
            raise ValueError('Unexpected recovery bundle contents')
        files = {x.filename: z.read(x) for x in info}
    return files, validate(files)


def outside_project(path):
    path = Path(path).expanduser().resolve()
    if path == ROOT or ROOT in path.parents:
        raise ValueError('Use a backup or recovery destination outside the Folio repository')
    return path


def write_new(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def restore(files, target):
    # Never replace a live installation. Recover to a new private directory only.
    validate(files)
    target.mkdir(mode=0o700, parents=False, exist_ok=False)
    (target / 'data').mkdir(mode=0o700)
    if any(REVIEW_FILE.fullmatch(name) for name in files):
        (target / 'data' / 'imports').mkdir(mode=0o700)
    for name, content in files.items():
        write_new(target / name, content)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    create = sub.add_parser('create', help='Stop Folio first; encrypt live database, key and configuration')
    create.add_argument('--directory', type=Path, default=Path.home() / 'Backups' / 'folio-encrypted')
    for action in ('verify', 'restore'):
        command = sub.add_parser(action)
        command.add_argument('bundle', type=Path)
        if action == 'restore':
            command.add_argument('--to', type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == 'create':
            password = getpass.getpass('Backup passphrase (16+ characters): ')
            if password != getpass.getpass('Confirm backup passphrase: '):
                raise ValueError('Passphrases do not match')
            directory = outside_project(args.directory)
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            if directory.stat().st_mode & 0o077:
                raise ValueError('Backup directory must be private (chmod 700)')
            files = snapshot(ROOT)
            data = encrypt(files, password)
            filename = 'folio-live-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.folio-backup'
            destination = directory / filename
            write_new(destination, data)
            _, stats = decrypt(destination.read_bytes(), password)
            print('Encrypted backup:', destination)
        else:
            bundle = args.bundle.expanduser()
            if bundle.stat().st_size > MAX_SIZE + 1048576:
                raise ValueError('Backup exceeds size limit')
            files, stats = decrypt(bundle.read_bytes(), getpass.getpass('Backup passphrase: '))
            if args.action == 'restore':
                target = outside_project(args.to)
                restore(files, target)
                print('Recovered private files to:', target)
                print('Live installation unchanged. Protect or remove the recovered copy.')
        print('Validated:', ', '.join(f'{v} {k}' for k, v in stats.items()))
    except (OSError, ValueError, sqlite3.Error, zipfile.BadZipFile) as e:
        # Do not print data or secrets from backup content.
        print('Backup operation failed: ' + (str(e) if isinstance(e, (ValueError, FileExistsError, FileNotFoundError, PermissionError)) else type(e).__name__), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
