"""Source files fetched once, hash-checked and kept with their receipts."""
import hashlib
import http.client
import fcntl
import json
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request

from region_records import atomic, sha
import keepalive
import regional_cache

_VERIFIED_FILES = {}


def frozen_file(url, path, limit=4*2**20):
    """Acquire once and hash once per unchanged file identity in this process.

    A per-source lock serializes receipt publication across workers. Receipts
    remain the authority, including on a restart; size/inode/mtime/ctime changes
    invalidate the in-memory hash shortcut. No LAZ byte array is needed to crop
    an already indexed node.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(path.name+'.lock').open('a+') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        return _frozen_file(url,path,limit)


def _frozen_file(url, path, limit):
    receipt = path.with_name(path.name+'.receipt.json')
    if receipt.exists():
        record = json.loads(receipt.read_text())
        stat=path.stat()
        identity=(stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns,record['sha256'])
        if record['url'] != url or stat.st_size!=record['bytes'] or stat.st_size>limit:
            raise ValueError('Frozen scan source changed')
        if _VERIFIED_FILES.get(str(path.resolve()))!=identity:
            if sha(path)!=record['sha256']:raise ValueError('Frozen scan source changed')
            _VERIFIED_FILES[str(path.resolve())]=identity
        regional_cache.touch(path)
        return record
    for attempt in range(3):
        try:
            raw = keepalive.get(url, limit, timeout=45)  # checks Content-Length; one connection per host per thread
            break
        except (OSError,http.client.IncompleteRead) as error:
            # Retry a transient source connection, rather than throwing away a
            # whole tile/worker. Missing or forbidden sources remain explicit.
            if (isinstance(error,urllib.error.HTTPError) and error.code not in (429,500,502,503,504)) or attempt==2:
                raise
            time.sleep(2**attempt)
    if len(raw) > limit:
        raise ValueError('Scan response exceeds bounded download')
    # A stop after the payload rename but before its receipt must not strand
    # a lease. Prove the same original bytes from the requested URL before
    # completing that interrupted transition; never replace changed evidence.
    if path.exists():
        if path.read_bytes()!=raw:raise ValueError('Unreceipted scan payload differs from publisher; retain it')
    else:
        regional_cache.admit(path, len(raw)+8192, what=path.name)
        atomic(path, raw)
    record={'url': url, 'sha256': hashlib.sha256(raw).hexdigest(),'bytes': len(raw)}
    atomic(receipt, json.dumps(record).encode())
    return record


def frozen_get(url, path, limit=4*2**20):
    frozen_file(url,path,limit)
    return Path(path).read_bytes()


