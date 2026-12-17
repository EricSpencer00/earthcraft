"""Atlas v4 page archive: one uncompressed zip per atlas page, holding every tile's files.

Step toward issue #157 (one dataset, no shards). Each member is `<tile>/<file>` and is stored
without compression, so a reader can take one tile's bytes with a single HTTP Range request
(zipfile records each member's offset in the central directory).

Off by default: atlas_page.py writes a page archive only when EARTHCRAFT_ATLAS_LAYOUT=v4, and
readers keep their v3 fallback. This module only defines the layout and proves it round-trips.
"""
import io
import zipfile

FIXED_TIME = (1980, 1, 1, 0, 0, 0)  # fixed timestamps: the same tiles always pack to the same bytes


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
