"""Restricted SSH backup receiver and sender. Only immutable encrypted bundles."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

NAME = re.compile(r'folio-(?:auto|live|pre-migration|pre-deferred)-[0-9]{8}T[0-9]{12}Z\.folio-backup\Z')
MAGIC = b'FOLIO-BACKUP-1\x00'
LIMIT = 257 * 1024 * 1024


def private_directory(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError('Private owned backup directory required')
    return path


def inspect_file(path):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077 or st.st_size > LIMIT:
        raise ValueError('Invalid backup file')
    with path.open('rb') as f:
        if f.read(len(MAGIC)) != MAGIC:
            raise ValueError('Invalid bundle header')
        f.seek(0)
        sha = hashlib.file_digest(f, 'sha256').hexdigest()
    return {'name': path.name, 'size': st.st_size, 'sha256': sha}


def receive(stream, directory):
    directory = private_directory(directory)
    info = json.loads(stream.readline(4096))
    if (set(info) != {'name', 'size', 'sha256'} or not NAME.fullmatch(info['name'])
            or type(info['size']) is not int or not len(MAGIC) + 44 <= info['size'] <= LIMIT
            or not re.fullmatch('[0-9a-f]{64}', info['sha256'])):
        raise ValueError('Invalid transfer metadata')
    dest = directory / info['name']
    fd, tmp = tempfile.mkstemp(prefix='.incoming-', dir=directory)
    tmp = Path(tmp)
    try:
        with os.fdopen(fd, 'wb') as f:
            left = info['size']
            while left:
                chunk = stream.read(min(left, 1024 * 1024))
                if not chunk:
                    raise ValueError('Truncated transfer')
                f.write(chunk)
                left -= len(chunk)
            if stream.read(1):
                raise ValueError('Unexpected trailing bytes')
            f.flush(); os.fsync(f.fileno())
        actual = inspect_file(tmp)
        if actual['sha256'] != info['sha256']:
            raise ValueError('Transfer checksum mismatch')
        try:
            os.link(tmp, dest)  # never overwrite
        except FileExistsError:
            if inspect_file(dest) != info:
                raise ValueError('Existing backup differs') from None
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try: os.fsync(fd)
        finally: os.close(fd)
    finally:
        tmp.unlink(missing_ok=True)
    return info


def send(directory, target, key, hosts):
    if not re.fullmatch(r'[a-zA-Z0-9_.-]+@[a-zA-Z0-9][a-zA-Z0-9.-]*', target):
        raise ValueError('Invalid SSH destination')
    directory = private_directory(directory)
    paths = sorted(p for p in directory.iterdir() if NAME.fullmatch(p.name))
    if not paths:
        raise ValueError('No encrypted bundles to replicate')
    for p in paths:
        info = inspect_file(p)
        command = ['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                   '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=15',
                   '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3',
                   '-o', 'UserKnownHostsFile='+str(hosts), '-i', str(key), target, 'folio-receive-v1']
        payload = json.dumps(info).encode()+b'\n'+p.read_bytes()
        result = subprocess.run(command, input=payload, capture_output=True, timeout=180, check=True)
        if json.loads(result.stdout) != info:
            raise ValueError('Secondary did not confirm transfer')
    print('Verified transfer checksums for', len(paths), 'encrypted bundles')


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    for mode in ('receive', 'send'):
        p = sub.add_parser(mode)
        p.add_argument('--directory', type=Path, required=True)
        if mode == 'send':
            p.add_argument('--target', required=True)
            p.add_argument('--key', type=Path, required=True)
            p.add_argument('--hosts', type=Path, required=True)
    a = parser.parse_args()
    try:
        if a.mode == 'receive':
            if os.getenv('SSH_ORIGINAL_COMMAND') != 'folio-receive-v1':
                raise ValueError('Restricted SSH receiver required')
            print(json.dumps(receive(sys.stdin.buffer, a.directory)))
        else: send(a.directory, a.target, a.key, a.hosts)
    except (ValueError, OSError, TypeError, subprocess.SubprocessError):
        raise SystemExit('Encrypted backup replication failed') from None


if __name__ == '__main__': main()
