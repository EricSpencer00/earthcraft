"""Files the generator trusts: hashes, atomic writes, and Anvil region records copied byte for byte."""
import hashlib
import json
import os
from pathlib import Path


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def sha_memo(path):
    """sha(path), remembered beside the file by its identity (device, inode, size, mtime, ctime):
    a multi-GB index is hashed once, not at every worker start. Any change re-hashes it."""
    path = Path(path)
    stat = path.stat()
    identity = [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
    memo = path.with_name(path.name + '.sha256.json')
    try:
        record = json.loads(memo.read_text())
        if record.get('identity') == identity:
            return record['sha256']
    except (OSError, ValueError):
        pass
    digest = sha(path)
    atomic(memo, json.dumps({'identity': identity, 'sha256': digest}).encode())
    return digest


def records(raw):
    """Read compressed Anvil records without decompressing the block volume."""
    if not raw:
        return {}
    if len(raw) < 8192 or len(raw) % 4096:
        raise ValueError('Invalid region size')
    result, occupied = {}, set()
    for slot in range(1024):
        offset = int.from_bytes(raw[slot*4:slot*4+3], 'big')
        count = raw[slot*4+3]
        if not offset:
            if count:
                raise ValueError('Sector count without location')
            continue
        sectors = set(range(offset, offset+count))
        if offset < 2 or not count or (offset+count)*4096 > len(raw) or occupied & sectors:
            raise ValueError('Invalid or overlapping region sectors')
        occupied |= sectors
        begin = offset*4096
        length = int.from_bytes(raw[begin:begin+4], 'big')
        if not 1 < length <= count*4096-4 or raw[begin+4] not in (1, 2, 3):
            raise ValueError('Unsupported or invalid compressed chunk')
        result[slot] = (raw[begin:begin+4+length], raw[4096+slot*4:4100+slot*4])
    return result


def encode(items):
    header, payload = bytearray(8192), bytearray()
    for slot, (record, stamp) in sorted(items.items()):
        count = (len(record)+4095)//4096
        offset = 2+len(payload)//4096
        if not 0 <= slot < 1024 or not 1 <= count <= 255 or offset >= 2**24 or len(stamp) != 4:
            raise ValueError('Invalid output record')
        header[slot*4:slot*4+3] = offset.to_bytes(3, 'big')
        header[slot*4+3] = count
        header[4096+slot*4:4100+slot*4] = stamp
        payload.extend(record)
        payload.extend(bytes(count*4096-len(record)))
    return bytes(header+payload)


def atomic(path, raw):
    # Per-process temporary name: workers sharing a cache may write the same file at once.
    temporary = Path(f'{path}.{os.getpid()}.partial')
    with temporary.open('wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)
