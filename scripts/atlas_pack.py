"""Atlas v4 archives: uncompressed zips holding tiles' files, a few tiles per zip.

Step toward issue #157 (one dataset, no shards). Each member is `<tile>/<file>` and is stored
without compression, so a reader can take one tile's bytes with a single HTTP Range request
(zipfile records each member's offset in the central directory).

A page is split into batch archives of at most BATCH_TILES tiles and BATCH_CAP bytes (batches()),
so only one small batch is ever staged locally before it is published; a page index lists which
tiles each batch holds (page_index()).

Off by default: atlas_page.py writes archives only when EARTHCRAFT_ATLAS_LAYOUT=v4, and readers
keep their v3 fallback. This module only defines the layout and proves it round-trips.
"""
import io
import zipfile

FIXED_TIME = (1980, 1, 1, 0, 0, 0)  # fixed timestamps: the same tiles always pack to the same bytes
INDEX_SCHEMA = 'earthcraft-atlas-v4-index-1'
BATCH_TILES = 20         # tiles per batch archive (a tile is about 1.5 MiB, so about 30 MiB a batch)
BATCH_CAP = 64 * 2**20   # bytes one batch archive may hold, zip headers included
_ARCHIVE_TAIL = 22       # end-of-central-directory record
_MEMBER_OVERHEAD = 30 + 46  # local file header + central directory entry, before the name


def member_bound(name, size):
    """Bytes one stored member takes in the archive: its data, both headers and its name twice."""
    return size + _MEMBER_OVERHEAD + 2 * len(name.encode('utf-8'))


def tile_bound(tile, files):
    """Bytes one tile's members take in a stored archive (exact for archives under 4 GiB)."""
    return sum(member_bound(f'{tile}/{name}', len(data)) for name, data in files.items())


def archive_bound(tiles):
    """Bytes a stored archive of tiles [(tile, files)] takes, computed before anything is written."""
    return _ARCHIVE_TAIL + sum(tile_bound(tile, files) for tile, files in tiles)


def batch_name(index):
    return f'part-{index:05d}.zip'


def batches(tiles, *, max_tiles=BATCH_TILES, cap=BATCH_CAP):
    """Group a stream of (tile, files), in ascending tile order, into consecutive batches.

    Each batch holds at most max_tiles tiles and packs to at most cap bytes. The split depends only
    on the tiles and their sizes, so the same page always splits the same way. At most one batch
    (plus the tile being read) is held in memory. A tile that alone exceeds cap is refused."""
    if max_tiles < 1:
        raise ValueError('max_tiles must be at least 1')
    batch, size = [], _ARCHIVE_TAIL
    for tile, files in tiles:
        need = tile_bound(tile, files)
        if _ARCHIVE_TAIL + need > cap:
            raise ValueError(f'Tile {tile} needs {need} bytes, over the {cap} byte batch cap')
        if batch and (len(batch) >= max_tiles or size + need > cap):
            yield batch
            batch, size = [], _ARCHIVE_TAIL
        batch.append((tile, files))
        size += need
    if batch:
        yield batch


def page_index(page, parts):
    """The page index: which tiles each batch archive holds, in order. No timestamps, so it is
    deterministic. parts: [{'name', 'tiles', 'members', 'bytes', 'sha256'}]."""
    seen = set()
    for part in parts:
        if seen & set(part['tiles']):
            raise ValueError(f'{part["name"]} repeats a tile held by an earlier batch')
        seen.update(part['tiles'])
    return {'schema': INDEX_SCHEMA, 'page': page, 'tiles': len(seen),
            'bytes': sum(int(part['bytes']) for part in parts),
            'parts': [{key: part[key] for key in ('name', 'tiles', 'members', 'bytes', 'sha256')}
                      for part in parts]}


def find_part(index, tile):
    """The batch archive name that holds tile, from a page index, or None."""
    for part in index.get('parts', []):
        if tile in part['tiles']:
            return part['name']
    return None


def write_archive(target, tiles):
    """Stream tiles into target (a path or a writable binary file), one tile in memory at a time.

    tiles: iterable of (tile, {file_name: bytes}) in ascending tile order. Every member is stored
    uncompressed. Returns {member name: size}."""
    written, previous = {}, None
    with zipfile.ZipFile(target, 'w', compression=zipfile.ZIP_STORED) as archive:
        for tile, files in tiles:
            if previous is not None and tile <= previous:
                raise ValueError(f'Tiles must come in ascending order: {tile!r} after {previous!r}')
            previous = tile
            for name in sorted(files):
                info = zipfile.ZipInfo(f'{tile}/{name}', date_time=FIXED_TIME)
                info.compress_type = zipfile.ZIP_STORED
                archive.writestr(info, files[name])
                written[info.filename] = len(files[name])
    return written


def pack_tiles(tiles):
    """tiles: {tile: {file_name: bytes}} -> zip bytes with every member stored uncompressed."""
    buf = io.BytesIO()
    write_archive(buf, ((tile, tiles[tile]) for tile in sorted(tiles)))
    return buf.getvalue()


def read_tile(archive, tile):
    """archive: a path or a seekable binary file. -> {file_name: bytes} for one tile ({} if absent)."""
    prefix = f'{tile}/'
    with zipfile.ZipFile(archive) as zf:
        return {info.filename[len(prefix):]: zf.read(info)
                for info in zf.infolist() if info.filename.startswith(prefix)}
