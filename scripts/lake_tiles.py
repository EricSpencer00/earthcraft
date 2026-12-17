"""Lake Michigan as procedural water tiles: a bathymetry crop instead of region files.

    PYTHONPATH=scripts python scripts/lake_tiles.py crop --frame configs/world-frame.json \
        --tif michigan_lld.tif --bbox -215 -168 114 251 --out lake/
    PYTHONPATH=scripts python scripts/lake_tiles.py features --frame configs/world-frame.json --out lake/
    PYTHONPATH=scripts python scripts/lake_tiles.py select --frame configs/world-frame.json --out lake/
    PYTHONPATH=scripts python scripts/lake_tiles.py index --frame configs/world-frame.json \
        --templates templates/ --out lake/ --jobs 8
    PYTHONPATH=scripts python scripts/lake_tiles.py materialize --frame configs/world-frame.json \
        --templates templates/ --out lake/ --tiles 24_-168 --region-dir region/

A water tile is fully determined by the lake bed, so the dataset stores only the
inputs (``lake/v1``): ``bathymetry.bin.gz`` + ``bathymetry.json`` (the NOAA grid
cropped to the plan's box, gzipped int16 decimetres, ~0.7 MB) and ``index.json`` (every lake tile,
with the SHA-256 of its decompressed chunks). The installer rebuilds a tile with
``materialize`` and checks that digest; the site builds the same chunks in the
browser (dashboard/lake.mjs). One packed water tile is ~540 KB, so storing every
open-water tile of the plan's box would take ~15 GB; the inputs take ~2 MB.

Bed: NOAA NCEI Great Lakes Bathymetry, Lake Michigan, 3 arc-second (public
domain; metres relative to Low Water Datum 176.0 m), bilinear at each block
centre: bed y = 60 + round(depth). The surface is y=60 (OSM ``ele=176`` with the
frame's -116 m vertical offset), as in the shore water layer. Each column holds
a two-block sand bed, water up to the surface and air above; beds below the
world floor are clamped and counted. A tile is selected when at least 95% of a
16 m grid over it is lake and no OpenStreetMap feature inside Lake Michigan
touches it (``osm-features.json.gz``: piers, breakwaters, groynes, cribs,
lighthouses, beaches, the shoreline; ODbL). Charted-only and underwater
features (fairways, submarine cables, wrecks, bays) do not count. Plan tiles
that are selected are open water: the regional pipeline retires them instead
of building them (Journal.retire_tiles).
"""
import argparse
import copy
import gzip
import hashlib
import json
import math
import os
from pathlib import Path

import nbtlib as n
import numpy as np
from pyproj import Transformer

from contributions import chunk_digest
from dataset_coverage import projection
from inspect_world import chunks
from metric_world import BLOCK, PALETTE, packed, palette_indices, region_write

TILE = 512
SURFACE_Y = 60
MIN_Y = -64
BED_DEPTH = 2
LAKE_FRACTION = 0.95
NODATA = -32768
SCHEMA = 'earthcraft.lake-tiles.v1'
SOURCE = {'name': 'NOAA NCEI Great Lakes Bathymetry, Lake Michigan (3 arc-second)',
          'url': 'https://www.ngdc.noaa.gov/mgg/greatlakes/michigan.html',
          'license': 'U.S. Government public domain',
          'vertical_datum': 'Low Water Datum 176.0 m (IGLD 1985); values are metres, negative below datum'}
OVERPASS = 'https://overpass-api.de/api/interpreter'
OSM = {'name': 'OpenStreetMap features inside Lake Michigan (Overpass API)', 'url': OVERPASS,
       'license': 'ODbL 1.0 (c) OpenStreetMap contributors'}
FEATURE_QUERY = ('[out:json][timeout:300][maxsize:67108864];'
                 'area["name"="Lake Michigan"]["natural"="water"]->.lake;'
                 '(node(area.lake)({s},{w},{n},{e})[~"."~"."];way(area.lake)({s},{w},{n},{e}););out geom tags qt;')
FEATURE_CAP = 64 * 2**20
FEATURE_STEP = 64  # metres between points tested along a way
BOUNDARY_SPACING = 1000  # metres: an untagged open way this sparse is a boundary line, not a structure
SUBMERGED = {'waterway': {'fairway', 'flowline', 'link'}, 'natural': {'bay', 'water', 'shoal', 'strait'}}
CHARTED = ('cable_submarine', 'pipeline_submarine', 'wreck', 'anchorage', 'restricted_area', 'fairway',
           'sea_area', 'recommended_track', 'navigation_line', 'separation')


class Bathymetry:
    """The published crop: int16 decimetres on a lon/lat grid, bilinear at block centres."""

    def __init__(self, folder, frame):
        header = json.loads((Path(folder) / 'bathymetry.json').read_text())
        raw = np.frombuffer(gzip.decompress((Path(folder) / 'bathymetry.bin.gz').read_bytes()), dtype='<i2')
        grid = raw.reshape(header['height'], header['width']).astype(np.float64)
        grid[raw.reshape(grid.shape) == NODATA] = np.nan
        self.depth = grid * header['scale']
        self.lon0, self.lat0, self.step = header['west'], header['north'], header['step_deg']
        self.to_lonlat = Transformer.from_crs(frame['crs'], 'EPSG:4326', always_xy=True)
        self.frame = frame

    def sample(self, x, z):
        lon, lat = self.to_lonlat.transform(self.frame['west'] + np.asarray(x, float), self.frame['north'] - np.asarray(z, float))
        col = (np.asarray(lon) - self.lon0) / self.step - 0.5
        row = (self.lat0 - np.asarray(lat)) / self.step - 0.5
        c0, r0 = np.floor(col).astype(int), np.floor(row).astype(int)
        fc, fr = col - c0, row - r0
        h, w = self.depth.shape
        ok = (c0 >= 0) & (r0 >= 0) & (c0 + 1 < w) & (r0 + 1 < h)
        c0, r0 = np.clip(c0, 0, w - 2), np.clip(r0, 0, h - 2)
        d = self.depth
        value = (d[r0, c0] * (1 - fc) * (1 - fr) + d[r0, c0 + 1] * fc * (1 - fr)
                 + d[r0 + 1, c0] * (1 - fc) * fr + d[r0 + 1, c0 + 1] * fc * fr)
        return np.where(ok, value, np.nan)

    def bed(self, tx, tz):
        """[z, x] bed y for one tile and the number of columns clamped at the world floor."""
        centre = np.arange(TILE) + 0.5
        gx, gz = np.meshgrid(centre, centre)
        depth = self.sample(tx * TILE + gx, tz * TILE + gz)
        bed = SURFACE_Y + np.round(np.nan_to_num(depth, nan=-1.0)).astype(int)
        clamped = int((bed < MIN_Y + BED_DEPTH - 1).sum())
        return np.clip(bed, MIN_Y + BED_DEPTH - 1, SURFACE_Y - 1), clamped


def crop(a):
    import rasterio
    frame = json.loads(a.frame.read_text())
    inverse = Transformer.from_crs(frame['crs'], 'EPSG:4326', always_xy=True)
    x0, z0, x1, z1 = a.bbox
    corners = [inverse.transform(frame['west'] + x * TILE, frame['north'] - z * TILE)
               for x in (x0, x1 + 1) for z in (z0, z1 + 1)]
    lons, lats = zip(*corners)
    with rasterio.open(a.tif) as src:
        step = src.res[0]
        if abs(src.res[1] - step) > 1e-12 or src.transform.b or src.transform.d:
            raise ValueError('Expected a north-up grid with square cells')
        col0 = max(0, int(math.floor((min(lons) - src.bounds.left) / step)) - 2)
        col1 = min(src.width, int(math.ceil((max(lons) - src.bounds.left) / step)) + 2)
        row0 = max(0, int(math.floor((src.bounds.top - max(lats)) / step)) - 2)
        row1 = min(src.height, int(math.ceil((src.bounds.top - min(lats)) / step)) + 2)
        data = src.read(1, window=((row0, row1), (col0, col1))).astype(np.float64)
        data[data == src.nodata] = np.nan
        source_sha = hashlib.sha256(Path(a.tif).read_bytes()).hexdigest()
        west, north = src.bounds.left + col0 * step, src.bounds.top - row0 * step
        crs = str(src.crs)
    grid = np.where(np.isnan(data), NODATA, np.clip(np.round(data * 10), -32767, 32767)).astype('<i2')
    a.out.mkdir(parents=True, exist_ok=True)
    raw = grid.tobytes()
    (a.out / 'bathymetry.bin.gz').write_bytes(gzip.compress(raw, 9, mtime=0))
    header = {'schema': 'earthcraft.bathymetry-crop.v1', 'width': grid.shape[1], 'height': grid.shape[0],
              'west': west, 'north': north, 'step_deg': step, 'scale': 0.1, 'nodata': NODATA, 'dtype': 'int16 little-endian',
              'crs': crs, 'note': 'NAD83 lon/lat; within ~1 m of WGS 84 here, sampled as WGS 84',
              'source': {**SOURCE, 'sha256': source_sha}, 'bbox_tiles': a.bbox,
              'file': 'bathymetry.bin.gz', 'bin_sha256': hashlib.sha256(raw).hexdigest()}
    (a.out / 'bathymetry.json').write_text(json.dumps(header, indent=1))
    print(f'crop {grid.shape[1]} x {grid.shape[0]} cells, {(a.out / "bathymetry.bin.gz").stat().st_size} bytes gzipped')


def features(a):
    """Fetch the OSM features inside Lake Michigan over the crop (one Overpass query)."""
    import urllib.parse
    import urllib.request
    header = json.loads((a.out / 'bathymetry.json').read_text())
    w, n = header['west'], header['north']
    e, s = w + header['width'] * header['step_deg'], n - header['height'] * header['step_deg']
    query = FEATURE_QUERY.format(s=round(s, 4), w=round(w, 4), n=round(n, 4), e=round(e, 4))
    request = urllib.request.Request(OVERPASS, urllib.parse.urlencode({'data': query}).encode(),
                                     headers={'User-Agent': 'earthcraft-lake-tiles'})
    with urllib.request.urlopen(request, timeout=400) as response:
        raw = response.read(FEATURE_CAP + 1)
    if len(raw) > FEATURE_CAP:
        raise ValueError(f'Overpass answer exceeds {FEATURE_CAP} bytes')
    data = json.loads(raw)
    if not isinstance(data.get('elements'), list):
        raise ValueError('Overpass answer has no elements: ' + raw[:200].decode(errors='replace'))
    out = {'schema': 'earthcraft.lake-osm-features.v1', 'source': OSM, 'query': query, 'response': data}
    (a.out / 'osm-features.json.gz').write_bytes(gzip.compress(json.dumps(out, separators=(',', ':')).encode(), 9, mtime=0))
    print(f'{len(data["elements"])} OSM features, {(a.out / "osm-features.json.gz").stat().st_size} bytes gzipped')


def submerged(tags):
    """True for a feature with nothing above the water: charted lines and areas, underwater cables and pipes."""
    if tags.get('location') in ('underwater', 'underground'):
        return True
    if 'man_made' in tags or 'building' in tags:
        return False
    if any(tags.get(key) in values for key, values in SUBMERGED.items()):
        return True
    return tags.get('seamark:type', '').startswith(CHARTED)


def touched(frame, elements):
    """Tile ids that any non-submerged feature touches; ways are tested every FEATURE_STEP metres."""
    to_frame = Transformer.from_crs('EPSG:4326', frame['crs'], always_xy=True)
    tiles = set()
    for element in elements:
        if submerged(element.get('tags') or {}):
            continue
        points = ([(element['lon'], element['lat'])] if element['type'] == 'node'
                  else [(p['lon'], p['lat']) for p in element.get('geometry') or [] if p])
        if not points:
            continue
        east, north = to_frame.transform(*map(np.asarray, zip(*points)))
        x, z = np.atleast_1d(east - frame['west']), np.atleast_1d(frame['north'] - north)
        # State and county lines cross the lake as untagged member ways of boundary relations, a few
        # vertices tens of kilometres apart. Closed or densely drawn untagged ways stay: harbour areas.
        if (element['type'] == 'way' and not element.get('tags') and points[0] != points[-1] and len(x) > 1
                and np.hypot(np.diff(x), np.diff(z)).mean() > BOUNDARY_SPACING):
            continue
        xs, zs = [x[:1]], [z[:1]]
        for i in range(1, len(x)):
            steps = max(1, math.ceil(math.hypot(x[i] - x[i - 1], z[i] - z[i - 1]) / FEATURE_STEP))
            t = np.arange(1, steps + 1) / steps
            xs.append(x[i - 1] + (x[i] - x[i - 1]) * t)
            zs.append(z[i - 1] + (z[i] - z[i - 1]) * t)
        tx, tz = np.floor(np.concatenate(xs) / TILE).astype(int), np.floor(np.concatenate(zs) / TILE).astype(int)
        tiles.update(f'{i}_{j}' for i, j in zip(tx.tolist(), tz.tolist()))
    return tiles


def select(a):
    frame = json.loads(a.frame.read_text())
    bathy = Bathymetry(a.out, frame)
    raw = (a.out / 'osm-features.json.gz').read_bytes()
    blocked = touched(frame, json.loads(gzip.decompress(raw))['response']['elements'])
    x0, z0, x1, z1 = json.loads((a.out / 'bathymetry.json').read_text())['bbox_tiles']
    grid = np.arange(8, TILE, 16)
    gx, gz = np.meshgrid(grid, grid)
    tiles, kept_out = [], 0
    for tz in range(z0, z1 + 1):
        for tx in range(x0, x1 + 1):
            depth = bathy.sample(tx * TILE + gx, tz * TILE + gz)
            if np.mean(np.nan_to_num(depth, nan=1.0) < 0) < LAKE_FRACTION:
                continue
            if f'{tx}_{tz}' in blocked:
                kept_out += 1
            else:
                tiles.append(f'{tx}_{tz}')
    (a.out / 'selection.json').write_text(json.dumps({
        'tiles': tiles, 'lake_fraction': LAKE_FRACTION,
        'osm_features': {'file': 'osm-features.json.gz', 'sha256': hashlib.sha256(raw).hexdigest(),
                         'source': OSM, 'open_water_tiles_kept_out': kept_out}}))
    print(f'{len(tiles)} open-water tiles; {kept_out} more touch an OSM feature and stay with the pipeline')


def chunk_tag(sample, cx, cz, bed):
    """One 16x16 water chunk; bed is [z, x] lake-bed y (sand top)."""
    height = SURFACE_Y - MIN_Y + 1
    yy = np.arange(MIN_Y, SURFACE_Y + 1)[:, None, None]
    volume = np.full((height, 16, 16), BLOCK['air'], np.uint8)
    volume[(yy > bed[None]) & (yy <= SURFACE_Y)] = BLOCK['water']
    volume[(yy <= bed[None]) & (yy > bed[None] - BED_DEPTH)] = BLOCK['sand']
    tag = copy.copy(sample)
    for name in ('entities', 'block_entities', 'block_ticks', 'fluid_ticks'):
        tag[name] = n.List[n.Compound]([])
    tag['structures'] = n.Compound({'starts': n.Compound({}), 'References': n.Compound({})})
    tag['xPos'], tag['zPos'], tag['yPos'] = n.Int(cx), n.Int(cz), n.Int(MIN_Y // 16)
    tag['isLightOn'] = n.Byte(0)
    sections = []
    for si in range(math.ceil(height / 16)):
        section = volume[si * 16:si * 16 + 16]
        if not section.any():
            continue
        if len(section) < 16:
            section = np.concatenate([section, np.zeros((16 - len(section), 16, 16), np.uint8)])
        values, inverse = palette_indices(section)
        states = n.Compound({'palette': n.List[n.Compound]([n.Compound({'Name': n.String('minecraft:' + PALETTE[v])}) for v in values])})
        if len(values) > 1:
            states['data'] = packed(inverse, max(4, (len(values) - 1).bit_length()))
        sections.append(n.Compound({'Y': n.Byte(si + MIN_Y // 16), 'block_states': states,
                                    'biomes': n.Compound({'palette': n.List[n.String](['minecraft:plains'])})}))
    tag['sections'] = n.List[n.Compound](sections)
    bits = (1024).bit_length()
    surface = packed(np.full(256, SURFACE_Y + 1 - MIN_Y), bits)
    tag['Heightmaps'] = n.Compound({'WORLD_SURFACE': surface, 'MOTION_BLOCKING': surface,
                                    'MOTION_BLOCKING_NO_LEAVES': surface,
                                    'OCEAN_FLOOR': packed((bed + 1 - MIN_Y).ravel(), bits)})
    tag['PostProcessing'] = n.List[n.List[n.Short]]([n.List[n.Short]([]) for _ in sections])
    return tag


def region_bytes(bathy, sample, tile, scratch):
    """The tile's .mca bytes, its bed range and clamped column count."""
    tx, tz = map(int, tile.split('_'))
    bed, clamped = bathy.bed(tx, tz)
    records = [(tx * 32 + cx, tz * 32 + cz, chunk_tag(sample, tx * 32 + cx, tz * 32 + cz,
                                                     bed[cz * 16:cz * 16 + 16, cx * 16:cx * 16 + 16]))
               for cz in range(32) for cx in range(32)]
    path = Path(scratch) / f'r.{tx}.{tz}.mca'
    path.unlink(missing_ok=True)
    region_write(path, records)
    raw = path.read_bytes()
    path.unlink()
    return raw, [int(bed.min()), int(bed.max())], clamped


def template_sample(templates):
    _, sample, _ = next(chunks(Path(templates) / 'chicago-water-tower-64/Arnis World 1/region/r.0.0.mca'))
    return copy.deepcopy(sample)


_worker = None


def _index_start(folder, frame, templates):
    global _worker
    scratch = Path(folder) / f'index-{os.getpid()}'
    scratch.mkdir(exist_ok=True)
    _worker = (Bathymetry(folder, frame), template_sample(templates), scratch)


def _index_tile(tile):
    bathy, sample, scratch = _worker
    raw, bed, clamped = region_bytes(bathy, sample, tile, scratch)
    return tile, {'chunks_sha256': chunk_digest(raw), 'bed_y': bed, **({'clamped_columns': clamped} if clamped else {})}


def index(a):
    """Digest every selected tile; entries of an earlier index over the same bathymetry are kept, not rebuilt."""
    import multiprocessing
    import shutil
    frame = json.loads(a.frame.read_text())
    selection = json.loads((a.out / 'selection.json').read_text())
    tiles = selection['tiles']
    header = json.loads((a.out / 'bathymetry.json').read_text())
    entries = {}
    previous = a.out / 'index.json'
    if previous.exists():
        old = json.loads(previous.read_text())
        if old.get('bathymetry', {}).get('bin_sha256') == header['bin_sha256']:
            entries = {tile: old['tiles'][tile] for tile in tiles if tile in old['tiles']}
    todo = [tile for tile in tiles if tile not in entries]
    print(f'{len(entries)} tiles kept from the earlier index, {len(todo)} to build', flush=True)
    with multiprocessing.get_context('spawn').Pool(a.jobs, _index_start, (str(a.out), frame, str(a.templates))) as pool:
        for i, (tile, entry) in enumerate(pool.imap_unordered(_index_tile, todo, chunksize=8), 1):
            entries[tile] = entry
            if i % 500 == 0:
                print(f'{i}/{len(todo)}', flush=True)
    for scratch in a.out.glob('index-*'):
        shutil.rmtree(scratch, ignore_errors=True)
    entries = {tile: entries[tile] for tile in tiles}
    out = {'schema': SCHEMA, 'frame': {k: frame[k] for k in ('crs', 'west', 'north')}, 'projection': projection(frame),
           'surface_y': SURFACE_Y, 'surface_m': 176.0, 'bed_depth_blocks': BED_DEPTH, 'min_y': MIN_Y,
           'lake_fraction': LAKE_FRACTION, 'bathymetry': {'json': 'bathymetry.json', 'bin_sha256': header['bin_sha256'],
                                                           'source': header['source']},
           'osm_features': selection.get('osm_features'),
           'generator': 'scripts/lake_tiles.py (materialize)', 'site_generator': 'dashboard/lake.mjs',
           'digest': 'chunks_sha256 = contributions.chunk_digest: SHA-256 of every decompressed chunk, slot by slot',
           'tiles': entries}
    (a.out / 'index.json').write_text(json.dumps(out, separators=(',', ':')))
    print(f'indexed {len(entries)} tiles')


def materialize(a):
    """Write .mca files for the given tiles and check each against the index."""
    frame = json.loads(a.frame.read_text())
    bathy = Bathymetry(a.out, frame)
    sample = template_sample(a.templates)
    entries = json.loads((a.out / 'index.json').read_text())['tiles']
    a.region_dir.mkdir(parents=True, exist_ok=True)
    for tile in a.tiles:
        raw, _, _ = region_bytes(bathy, sample, tile, a.region_dir)
        if chunk_digest(raw) != entries[tile]['chunks_sha256']:
            raise ValueError(f'{tile}: rebuilt chunks differ from the index')
        tx, tz = map(int, tile.split('_'))
        target = a.region_dir / f'r.{tx}.{tz}.mca'
        if target.exists():
            raise FileExistsError(target)
        target.write_bytes(raw)
        print(f'{target}: {len(raw)} bytes, chunks match the index')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='command', required=True)
    commands = {'crop': crop, 'features': features, 'select': select, 'index': index, 'materialize': materialize}
    for name in commands:
        s = sub.add_parser(name)
        s.add_argument('--frame', type=Path, required=True)
        s.add_argument('--out', type=Path, required=True, help='folder holding the lake inputs and index')
    sub.choices['crop'].add_argument('--tif', type=Path, required=True)
    sub.choices['crop'].add_argument('--bbox', type=int, nargs=4, required=True, metavar=('X0', 'Z0', 'X1', 'Z1'))
    for name in ('index', 'materialize'):
        sub.choices[name].add_argument('--templates', type=Path, required=True)
    sub.choices['index'].add_argument('--jobs', type=int, default=os.cpu_count() or 1)
    sub.choices['materialize'].add_argument('--tiles', nargs='+', required=True)
    sub.choices['materialize'].add_argument('--region-dir', type=Path, required=True)
    a = p.parse_args()
    commands[a.command](a)


if __name__ == '__main__':
    main()
