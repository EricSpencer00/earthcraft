"""Read one published atlas tile: the v4 batch archive first, then the v3 tile folder (issue #157).

v4 (scripts/atlas_pack.py, written by atlas_page.py only when EARTHCRAFT_ATLAS_LAYOUT=v4) keeps a page's
tiles in batch zips tiles/atlas/v4/ec1/bBBBB/cCCCC/part-NNNNN.zip, listed by index.json beside them.
v3 keeps each tile's files under tiles/atlas/v3/ec1/bBBBB/cCCCC/<tx>_<tz>/, listed by its tile.json.

read_tile() asks v4 first. A missing index, a tile the index does not list, a missing or unreadable part,
or a member that does not match the tile's own tile.json all fall back to v3 without an error, so no
reader fails because v4 is absent. Both layouts answer with the same {file relative to the tile: bytes},
tile.json included, each file checked against tile.json's size and sha256.

`dataset` is anything with read(path, *, limit) that raises FileNotFoundError for a missing path, such as
hf_store.DatasetReader (which already looks in the newest shard first).
"""
import hashlib
import io
import json
import logging
import re

import atlas_pack
import layers

V3_ROOT = layers.EARTH
V4_ROOT = layers.EARTH_V4
PAGE_INDEX = 'index.json'
INDEX_LIMIT = 4 * 2**20                # a page index lists at most ~1,000 tiles
PART_LIMIT = atlas_pack.BATCH_CAP      # a batch archive is capped when it is written
TILE_LIMIT = 256 * 2**20               # bytes one tile's listed files may total
MANIFEST_LIMIT = 4 * 2**20
_PAGE = re.compile(r'b\d{4}/c\d{4}')
_PART = re.compile(r'part-\d{5}\.zip')
_TILE = re.compile(r'-?\d+_-?\d+')

log = logging.getLogger(__name__)


def v4_page_root(page_root):
    """tiles/atlas/v3/ec1/bBBBB/cCCCC -> tiles/atlas/v4/ec1/bBBBB/cCCCC, or None for any other root."""
    prefix = V3_ROOT + '/'
    if not page_root.startswith(prefix) or not _PAGE.fullmatch(page_root[len(prefix):]):
        return None
    return f'{V4_ROOT}/{page_root[len(prefix):]}'


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _checked(base, manifest, fetch):
    """{name: bytes} for every file tile.json lists, each from fetch(name) and checked against its entry."""
    files, total = {'tile.json': manifest}, len(manifest)
    for entry in json.loads(manifest).get('files', []):
        path = entry['path']
        if not path.startswith(base + '/'):
            raise ValueError(f'{base}/tile.json lists a file outside its tile: {path}')
        total += int(entry['bytes'])
        if total > TILE_LIMIT:
            raise ValueError(f'{base} lists more than {TILE_LIMIT} bytes')
        name = path[len(base) + 1:]
        data = fetch(name, path)
        if data is None or len(data) != int(entry['bytes']) or _sha256(data) != entry['sha256']:
            raise ValueError(f'{path} does not match its tile.json entry')
        files[name] = data
    return files


def v4_tile(dataset, page_root, tile):
    """{name: bytes} for tile from its page's v4 batch archive, or None when v4 does not hold it.

    Never raises for a v4 problem: anything missing, unreadable or mismatched is logged and answers None."""
    root = v4_page_root(page_root)
    if root is None or not _TILE.fullmatch(tile):
        return None
    try:
        index = json.loads(dataset.read(f'{root}/{PAGE_INDEX}', limit=INDEX_LIMIT))
        if not isinstance(index, dict) or index.get('schema') != atlas_pack.INDEX_SCHEMA:
            return None
        part = atlas_pack.find_part(index, tile)
        if part is None or not _PART.fullmatch(str(part)):
            return None
        members = atlas_pack.read_tile(io.BytesIO(dataset.read(f'{root}/{part}', limit=PART_LIMIT)), tile)
        if 'tile.json' not in members:
            return None
        files = _checked(f'{page_root}/{tile}', members['tile.json'], lambda name, path: members.get(name))
        if set(members) != set(files):
            raise ValueError(f'{root}/{part} holds files for {tile} that its tile.json does not list')
        return files
    except FileNotFoundError:
        return None
    except Exception as error:  # a broken v4 copy must never stop a reader; v3 answers instead
        log.warning('v4 read of %s/%s failed, reading v3: %s', page_root, tile, error)
        return None


def v3_tile(dataset, page_root, tile):
    """{name: bytes} for tile from its v3 folder, or None when it has no tile.json."""
    base = f'{page_root}/{tile}'
    try:
        manifest = dataset.read(f'{base}/tile.json', limit=MANIFEST_LIMIT)
    except FileNotFoundError:
        return None
    return _checked(base, manifest, lambda name, path: dataset.read(path, limit=TILE_LIMIT))


def read_tile(dataset, page_root, tile):
    """('v4' | 'v3', {name: bytes}) for a published tile, v4 first; (None, None) when neither has it."""
    files = v4_tile(dataset, page_root, tile)
    if files is not None:
        return 'v4', files
    files = v3_tile(dataset, page_root, tile)
    return ('v3', files) if files is not None else (None, None)
