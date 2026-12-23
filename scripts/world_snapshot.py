"""Read a closed Minecraft save: hold its session lock, list its files, refuse credentials and symlinks."""
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path

EXCLUDED = {'session.lock', '.DS_Store'}
EXCLUDED_TREES = {'pre-expansion-evidence'}
FORBIDDEN = {'launcher_accounts.json', 'launcher_profiles.json', '.env', 'token'}


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for data in iter(lambda: stream.read(1024**2), b''):
            value.update(data)
    return value.hexdigest()


@contextmanager
def save_lock(world):
    """Use the same POSIX record lock as Minecraft Java, never flock."""
    with (Path(world)/'session.lock').open('r+b') as lock:
        try:
            fcntl.lockf(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError('Minecraft has this world open; Save and Quit to Title first') from error
        try:
            yield
        finally:
            fcntl.lockf(lock.fileno(), fcntl.LOCK_UN)


def inventory(world):
    world = Path(world).resolve()
    if not (world/'level.dat').is_file():
        raise ValueError('A Minecraft save with level.dat is required')
    selected, excluded = [], []
    for root, directories, files in os.walk(world, followlinks=False):
        for name in directories[:]:
            path = Path(root)/name
            if path.is_symlink():
                raise ValueError('Symlink inside save: '+str(path.relative_to(world)))
            if name in EXCLUDED_TREES or name.startswith('.'):
                directories.remove(name)
                excluded.append(str(path.relative_to(world))+'/')
        for name in sorted(files):
            path = Path(root)/name
            relative = path.relative_to(world).as_posix()
            if path.is_symlink() or not path.is_file():
                raise ValueError('Nonregular save file: '+relative)
            if name in FORBIDDEN or path.suffix.lower() in ('.jar', '.key', '.pem'):
                raise ValueError('Unexpected application/credential file in save: '+relative)
            # LOD caches are derived and can contain open SQLite journals. Keep
            # the full blocks and let the installed renderer rebuild its cache.
            if (name in EXCLUDED or name.startswith('._') or
                    'distanthorizons' in name.lower() or 'distant_horizons' in name.lower()):
                excluded.append(relative)
                continue
            stat = path.stat()
            selected.append({'path': relative, 'bytes': stat.st_size,
                             'mtime_ns': stat.st_mtime_ns})
    return sorted(selected, key=lambda item: item['path']), sorted(excluded)
