"""Move tiles built in per-page frames (tiles/atlas/v3/ec1) into the one Earth grid, without rebuilding.

Those frames are turned and scaled against the grid by a different amount on every page, so shifting whole
chunks leaves steps of 3 to 30 blocks between pages. Each block column of a grid tile is instead copied from
the built column standing on the same ground (the nearest, at most 0.71 m away), with every height unchanged.
Nothing is fetched but the published tiles.

What the copy costs: walls that ran along the old axes become stepped at the grid's angle; where the grid is
larger than one block a metre some columns repeat, and where it is smaller (9 of the 334 pages published when
this was written, by at most 0.6%) a few are skipped. Tiles whose ground is not all published are left for the generator.

  atlas_adapt.py pages                              grid pages the published pages reach
  atlas_adapt.py run [--page ec2/x-1015/z-461 ...]  adapt whole pages into --out, laid out as the dataset

It reads every shard of the dataset and writes only to local disk. --out's ledger.json is merged with the published
one before each page is made (the newer entry of a page wins), and a page it holds as active or complete is not made.
A page that fails is recorded as failed, made again by the next run, and the run exits 1. A full disk, or OUTAGE_PAGES
pages in a row lost to one outage, stops the run and fails no page; the next run makes the pages an outage left last.
The output ends with the failed pages and their reasons. One process per --out.

Uploading is by hand, during the run or after it:
  python scripts/hf_store.py --scratch SCRATCH --cap 6GiB --min-free 8GiB push-files --src OUT/tiles --dest tiles
It merges ledger.json into the published one by the same rule and commits it last. Use no other uploader: it would
overwrite the published ledger. Deleting is by hand too: delete a page folder only once the published ledger lists the
page, and keep ledger.json.
"""
import argparse
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import errno
import fcntl
from functools import lru_cache
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys

import nbtlib as n
import numpy as np
from pyproj import Transformer

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_page  # noqa: E402
import atlas_water  # noqa: E402
import global_projection as atlas  # noqa: E402
import layers  # noqa: E402
import regional_tiles  # noqa: E402
from detail_anvil import block_bits, decode_states, encode_region, pack, state_compound  # noqa: E402
from detail_anvil import AIR, FLUIDS, _heightmap_flags, block_name  # noqa: E402
from hf_store import DiskGuardError, VerificationError, error_status, is_retryable, merge_ledger  # noqa: E402
from region_pack import unpack  # noqa: E402
from region_records import atomic, records  # noqa: E402
from tile_jobs import digest  # noqa: E402

VERSION = 'nearest-column-v1'
TILE_M = atlas.TILE_M
REACH_M = 1100         # a page's tiles stand at most a 512 m halo and one tile past its own ground
CHUNK_CACHE = 6000     # decoded source chunks kept: a few tiles' worth
OUTAGE_PAGES = 3       # pages in a row lost to one cause outside them before the run stops
SEA, MISSING = -1, -2  # where a column comes from, when it is not a source tile


class Stopped(RuntimeError):
    """The run cannot go on, and no page is to blame."""


class SourceChanged(ValueError):
    """A file of a source page is not the one the dataset listed."""

    def __init__(self, page, message):
        super().__init__(message)
        self.page = page


class States:
    """Block states as numbers, 0 is air."""

    def __init__(self):
        self.keys, self.codes = [AIR], {AIR: 0}

    def code(self, key):
        if key not in self.codes:
            self.codes[key] = len(self.keys)
            self.keys.append(key)
        return self.codes[key]

    def flags(self):
        """(solid, motion blocking, leaves, fluid) by code."""
        return np.array([(*_heightmap_flags(key), block_name(key) in FLUIDS) for key in self.keys], bool)


class SourcePage:
    """One published page: its own frame, the ground it owns and published(), the tiles it has."""

    def __init__(self, root, plan, published):
        frame, bounds = plan['frame'], plan['atlas']['geographic_bounds']
        self.root, self.plan, self.published = root, plan, lru_cache(lambda: frozenset(published()))
        self.planned = {tile['id'] for tile in plan['tiles']}
        self.west, self.north, self.layer = frame['west'], frame['north'], frame.get('layer', 0)
        self.bounds = bounds
        self.forward = Transformer.from_crs(4326, frame['crs'], always_xy=True)
        self.size = (plan['atlas']['envelope']['east'] - self.west, self.north - plan['atlas']['envelope']['south'])

    def reaches(self, lon, lat):
        b, dy = self.bounds, REACH_M / 110000
        dx = dy / max(0.05, math.cos(math.radians(b['center_latitude'])))
        return (lon.max() > b['west'] - dx and lon.min() < b['east'] + dx
                and lat.max() > b['south'] - dy and lat.min() < b['north'] + dy)

    def owns(self, lon, lat):
        b = self.bounds
        return (lon >= b['west']) & (lon < b['east']) & (lat >= b['south']) & (lat < b['north'])

    def blocks(self, lon, lat):
        x, y = self.forward.transform(lon, lat)
        return np.floor(np.asarray(x) - self.west).astype(np.int64), np.floor(self.north - np.asarray(y)).astype(np.int64)


class Sources:
    """Published pages and their tiles. read(path) -> bytes."""

    def __init__(self, pages, read):
        self.pages, self.read, self.states = pages, read, States()
        self.chunks = OrderedDict()
        self.regions = OrderedDict()
        self.manifests = {}  # held by this object, so it goes when the page is done

    def fetch(self, page, path):
        try:
            return self.read(path)
        except Exception as error:
            if isinstance(error, VerificationError) or error_status(error) == 404:
                raise SourceChanged(self.pages[page], str(error)) from error
            raise

    def manifest(self, page, tile):
        if (page, tile) not in self.manifests:
            self.manifests[page, tile] = json.loads(self.fetch(page, f'{self.pages[page].root}/{tile}/tile.json'))
        return self.manifests[page, tile]

    def region(self, page, tile):
        key = (page, tile)
        if key not in self.regions:
            entry = next(f for f in self.manifest(page, tile)['files'] if f['role'] == 'region')
            raw = self.fetch(page, entry['path'])
            if regional_tiles.sha_bytes(raw) != entry['sha256']:
                raise SourceChanged(self.pages[page], f'{entry["path"]} does not match its tile.json')
            self.regions[key] = records(unpack(raw) if entry['path'].endswith('.mcp') else raw)
            while len(self.regions) > 24:
                self.regions.popitem(last=False)
        self.regions.move_to_end(key)
        return self.regions[key]

    def chunk(self, page, cx, cz):
        """(tag, lowest y, codes[y, z, x], lowest block of each column) of a source chunk."""
        key = (page, cx, cz)
        if key not in self.chunks:
            record, _ = self.region(page, f'{cx >> 5}_{cz >> 5}')[(cx & 31) + (cz & 31) * 32]
            tag = n.File.parse(io.BytesIO(regional_tiles.bounded_decompress(record[5:], record[4], 4 * 2**20)))
            sections = {int(s['Y']): s for s in tag['sections'] if 'block_states' in s}
            low = min(sections)
            volume = np.zeros(((max(sections) - low + 1) * 16, 16, 16), np.uint16)
            for y, section in sections.items():
                if [str(b) for b in section['biomes']['palette']] != ['minecraft:plains']:
                    raise ValueError('Only generated chunks are adapted: unexpected biome')
                palette, values = decode_states(section['block_states'])
                volume[(y - low) * 16:(y - low + 1) * 16] = np.array(
                    [self.states.code(k) for k in palette], np.uint16)[values].reshape(16, 16, 16)
            solid = volume != 0
            bottom = np.where(solid.any(0), low * 16 + solid.argmax(0), 2**20)
            self.chunks[key] = (tag, low * 16, volume, bottom)
            while len(self.chunks) > CHUNK_CACHE:
                self.chunks.popitem(last=False)
        self.chunks.move_to_end(key)
        return self.chunks[key]


def match_columns(tx, tz, sources):
    """Where each column of a grid tile comes from: (page, x, z, turn), 514 x 514 with a one-block rim.

    page is an index into sources.pages, SEA or MISSING; x and z are blocks of that page's frame."""
    x, z = np.meshgrid(tx * TILE_M + np.arange(-1, TILE_M + 1) + 0.5, tz * TILE_M + np.arange(-1, TILE_M + 1) + 0.5)
    from_x, from_z = np.zeros(x.shape, np.int64), np.zeros(x.shape, np.int64)
    page_of = np.full(x.shape, MISSING)
    lobe = atlas.lobe_at(x[1, 1], z[1, 1])
    if lobe is None:
        return page_of, from_x, from_z, 0.0
    lon, lat = (np.asarray(v) for v in atlas._transformers(lobe)[1].transform(x, -z))
    turn = 0.0
    near = [i for i, page in enumerate(sources.pages) if page.reaches(lon, lat)]
    found = {i: sources.pages[i].blocks(lon, lat) for i in near}
    for own in (True, False):  # the page whose ground it is, then a neighbour whose edge tiles cover it
        for i in near:
            page, (px, pz) = sources.pages[i], found[i]
            want = page_of == MISSING
            if own:
                want &= page.owns(lon, lat)
            else:
                want &= (px >= 0) & (pz >= 0) & (px < page.size[0]) & (pz < page.size[1])
            if not want.any():
                continue
            tiles = np.stack((px[want] >> 9, pz[want] >> 9), 1)
            names, which = np.unique(tiles, axis=0, return_inverse=True)
            ids = [f'{a}_{b}' for a, b in names]
            # A tile its own page never planned is open sea; one it planned and lacks is missing.
            source = np.array([i if t in page.published() else SEA if own and t not in page.planned else MISSING
                               for t in ids])[which.ravel()]
            page_of[want], from_x[want], from_z[want] = source, px[want], pz[want]
    for i in near:
        if (page_of == i).any():
            a, b = sources.pages[i].forward.transform(lon[256, [1, 512]], lat[256, [1, 512]])
            turn = max(turn, abs(math.degrees(math.atan2(b[1] - b[0], a[1] - a[0]))))
    return page_of, from_x, from_z, turn


def sea_column(states):
    """(lowest y, codes) of the sea Minecraft generates where nothing is built."""
    codes, y = [], atlas_page.DIMENSION_MIN_Y
    low = None
    for block, height in atlas_water.ocean_layers(y):
        if block != 'air':
            low = y if low is None else low
            codes += [states.code(f'minecraft:{block}')] * height
        y += height
    return low, np.array(codes, np.uint16)


def heightmaps(volume, low, flags):
    solid, blocking, leaves, fluid = (flags[:, i][volume] for i in range(4))
    maps = {}
    for name, mask in (('WORLD_SURFACE', solid), ('MOTION_BLOCKING', blocking),
                       ('MOTION_BLOCKING_NO_LEAVES', blocking & ~leaves), ('OCEAN_FLOOR', blocking & ~fluid)):
        top = np.where(mask.any(0), low + len(mask) - np.argmax(mask[::-1], 0) - atlas_page.DIMENSION_MIN_Y, 0)
        maps[name] = pack(top.ravel(), atlas_page.DIMENSION_HEIGHT.bit_length())
    return n.Compound(maps)


def adapt_tile(tx, tz, layer, sources):
    """(region bytes, report) of one grid tile, or (None, report) when some of its ground is not published."""
    page_of, from_x, from_z, turn = match_columns(tx, tz, sources)
    inner = page_of[1:-1, 1:-1]
    report = {'tile': f'{tx}_{tz}', 'missing_columns': int((inner == MISSING).sum()),
              'sea_columns': int((inner == SEA).sum()), 'turn_degrees': round(turn, 3)}
    if report['missing_columns'] or (inner == SEA).all():
        return None, report
    if turn > 45:
        raise ValueError(f'{report["tile"]}: turned {turn:.0f} degrees; doors, stairs and signs would face the wrong way')
    states = sources.states
    sea_low, sea = sea_column(states)
    if layer and report['sea_columns']:
        raise ValueError(f'{report["tile"]}: sea in a raised layer')
    # Ground is a thin slab reaching down to the lowest neighbouring ground. New neighbours can stand lower
    # than the old ones did, so every slab is extended to the lowest bottom beside it.
    shift = np.array([(page.layer - layer) * atlas_page.LAYER_STEP_M for page in sources.pages] or [0])
    bottom = np.full(page_of.shape, 2**20)
    bottom[page_of == SEA] = sea_low
    built = page_of >= 0
    chunk_of = np.stack((page_of, from_x >> 4, from_z >> 4), -1)
    keys, which = np.unique(chunk_of[built], axis=0, return_inverse=True)
    which = which.ravel()
    lx, lz = from_x[built] & 15, from_z[built] & 15
    lows = np.empty(len(which), np.int64)
    order = np.argsort(which, kind='stable')
    for key, cells in zip(keys, np.split(order, np.cumsum(np.bincount(which))[:-1])):
        lows[cells] = sources.chunk(*map(int, key))[3][lz[cells], lx[cells]] + shift[key[0]]
    bottom[built] = lows
    reach = bottom.copy()
    for axis in (0, 1):
        for step in (1, -1):
            reach = np.minimum(reach, np.roll(bottom, step, axis))
    chunks, filled, used = {}, 0, set()
    for cz in range(32):
        for cx in range(32):
            rows, cols = slice(cz * 16 + 1, cz * 16 + 17), slice(cx * 16 + 1, cx * 16 + 17)
            of, floor = page_of[rows, cols], reach[rows, cols]
            parts = []
            for key in np.unique(chunk_of[rows, cols].reshape(-1, 3), axis=0):
                if key[0] < 0:
                    continue
                tag, low, volume, _ = sources.chunk(*map(int, key))
                here = (chunk_of[rows, cols] == key).all(-1)
                parts.append((tag, low + int(shift[key[0]]), volume, here))
                used.add((int(key[0]), f'{int(key[1]) >> 5}_{int(key[2]) >> 5}'))
            wet = of == SEA
            low = min([part[1] for part in parts] + ([sea_low] if wet.any() else []) + [int(floor.min())]) >> 4 << 4
            high = max([part[1] + len(part[2]) for part in parts] + ([sea_low + len(sea)] if wet.any() else []))
            high = -(-high // 16) * 16
            volume = np.zeros((high - low, 16, 16), np.uint16)
            for _, start, blocks, here in parts:
                z, x = np.nonzero(here)
                sz, sx = from_z[rows, cols][here] & 15, from_x[rows, cols][here] & 15
                volume[start - low:start - low + len(blocks), z, x] = blocks[:, sz, sx]
            if wet.any():
                volume[sea_low - low:sea_low - low + len(sea), wet] = sea[:, None]
            own = bottom[rows, cols]
            z, x = np.nonzero(floor < own)
            y = np.arange(low, high)[:, None]
            gap = (y >= floor[z, x]) & (y < own[z, x])
            volume[:, z, x] = np.where(gap, volume[own[z, x] - low, z, x], volume[:, z, x])
            filled += int(gap.sum())
            tag = n.Compound((parts[0][0] if parts else next(iter(sources.chunks.values()))[0]))
            sections = []
            for i in range(0, len(volume), 16):
                values, index = np.unique(volume[i:i + 16], return_inverse=True)
                if len(values) == 1 and values[0] == 0:
                    continue
                block_states = n.Compound({'palette': n.List[n.Compound](
                    [state_compound(states.keys[v]) for v in values])})
                if len(values) > 1:
                    block_states['data'] = pack(index.ravel(), block_bits(len(values)))
                sections.append(n.Compound({'Y': n.Byte((low + i) >> 4), 'block_states': block_states,
                                            'biomes': n.Compound({'palette': n.List[n.String](['minecraft:plains'])})}))
            at = (tx * 32 + cx, tz * 32 + cz)
            tag.update({'xPos': n.Int(at[0]), 'zPos': n.Int(at[1]), 'yPos': n.Int(atlas_page.DIMENSION_MIN_Y >> 4),
                        'isLightOn': n.Byte(0), 'sections': n.List[n.Compound](sections),
                        'Heightmaps': heightmaps(volume, low, states.flags()),
                        'PostProcessing': n.List[n.List[n.Short]]([n.List[n.Short]([]) for _ in sections])})
            chunks[at] = {'tag': tag, 'timestamp': 0}
    # Columns used once, skipped or repeated, over the square of source ground the tile covers.
    report.update({'support_blocks_added': filled, 'used': sorted(used), 'distinct_columns': len(np.unique(
        np.stack((inner, from_x[1:-1, 1:-1], from_z[1:-1, 1:-1]), -1).reshape(-1, 3), axis=0))})
    return encode_region(chunks), report


def package(tile, plan, region, report, sources, root):
    """The tile as the generator would publish it, receipts included, under root/package."""
    root = Path(root)
    world = root / 'world'
    (world / 'region').mkdir(parents=True, exist_ok=True)
    name = regional_tiles.region_name(tile['id'])
    (world / 'region' / name).write_bytes(region)
    origin = []
    for page, source in report['used']:
        manifest = sources.manifest(page, source)
        origin.append({'tile': f'{sources.pages[page].root}/{source}', 'quality': manifest['quality'],
                       'region_sha256': next(f['sha256'] for f in manifest['files'] if f['role'] == 'region'),
                       'layers': manifest.get('layers') or {}, 'attribution': manifest.get('attribution') or []})
    credits = list({json.dumps(entry, sort_keys=True): entry for o in origin for entry in o.pop('attribution')}.values())
    # A part of the tile is current only when all of its sources are; otherwise it carries an older version.
    versions = {}
    for key in regional_tiles.LAYER_KEYS:
        found = sorted({str(o['layers'].get(key)) for o in origin})
        old = [v for v in found if v != atlas_page.versions()[key]]
        versions[key] = None if 'None' in old else old[0] if old else found[0]
    qualities = {o['quality'] for o in origin}
    quality = qualities.pop() if len(qualities) == 1 else 'LQ'
    (world / 'earthcraft.json').write_text(json.dumps({
        'status': 'adapted', 'adapter': VERSION, 'world_offset_xz': tile['world_offset_xz'], 'world_frame': plan['frame'],
        'source': {'size': TILE_M, 'west': tile['west'], 'north': tile['north'], 'crs': plan['frame']['crs'],
                   'building_source_kind': 'osm-presentation'}, 'origin': origin}, sort_keys=True))
    receipt = {'tile': tile['id'], 'result': 'pass', 'method': VERSION, 'world': str(world), 'quality': quality,
               'checks': {'every_column_has_a_source': True, 'heights_unchanged': True},
               'regions': {name: regional_tiles.sha_bytes(region)}, 'origin': origin,
               'world_manifest_sha256': regional_tiles.sha_file(world / 'earthcraft.json'),
               **{k: report[k] for k in ('sea_columns', 'turn_degrees', 'support_blocks_added', 'distinct_columns')}}
    receipts = {stage: {**receipt, 'stage': stage} for stage in ('sources', 'geometry')}
    if quality != 'LQ':
        receipts['appearance'] = {**receipt, 'stage': 'appearance'}
    regional_tiles.set_prefix(plan['tile_prefix'])
    return regional_tiles.package_tile(
        tile, root, receipts=receipts, delivered=world, plan_sha256=digest(plan), frame_sha256=digest(plan['frame']),
        generator={'name': 'atlas_adapt', 'version': VERSION}, plan={**plan, **versions}, credits=credits,
        notes=['Moved from per-page frames by copying block columns; nothing was generated again.'])


# --------------------------------------------------------------------------
# Published pages


def published_pages(dataset, ledger, listing=None):
    """[SourcePage] of every page of the archive that holds tiles. listing collects what the dataset said about their
    files, so reading one asks nothing again."""
    listing = {} if listing is None else listing
    pages = []
    roots = [f'{layers.EARTH_PAGES}/{page_id.split("/", 1)[1]}' for page_id, entry in sorted(ledger.get('pages', {}).items())
             if entry.get('state') in ('complete', 'active', 'partial')]
    with ThreadPoolExecutor(8) as pool:
        plans = list(pool.map(lambda root: atlas_page.read_json(dataset, f'{root}/plan.json'), roots))
    for root, plan in zip(roots, plans):
        if plan:
            paths = {f'{root}/{tile["id"]}/tile.json': tile['id'] for tile in plan['tiles']}
            pages.append(SourcePage(root, plan, lambda root=root, paths=paths: _published(dataset, root, paths, listing)))
    return pages


def _published(dataset, root, paths, listing):
    """The tile ids of paths ({tile.json path: id}) that exist, looked up together with their region files."""
    regions = [f'{root}/{tile}/region/{regional_tiles.packed_name(tile)}' for tile in paths.values()]
    found = dataset.info([*paths, *regions])
    listing.update(found)
    return [paths[p] for p in found if p in paths]


def reached_pages(source):
    """Grid pages a source page stands on."""
    b = source.bounds
    lon, lat = np.meshgrid(np.linspace(b['west'], b['east'], 9), np.linspace(b['south'], b['north'], 9))
    return {atlas.address_for(float(a), float(c)) for a, c in zip(lon.ravel(), lat.ravel())}


def adapt_page(address, sources, plan, out, log=print):
    """Write every grid tile of the page the sources cover to out/<tile>/. Returns the adapted tile ids."""
    done = []
    for tile in sorted(plan['tiles'], key=lambda t: (t['tz'], t['tx'])):
        region, report = adapt_tile(tile['tx'], tile['tz'], plan['frame']['layer'], sources)
        if region is None:
            continue
        work = Path(out) / 'work'
        packed = package(tile, plan, region, report, sources, work)
        shutil.move(packed.directory, Path(out) / tile['id'])
        shutil.rmtree(work)
        done.append(tile['id'])
        log(json.dumps({'event': 'tile_adapted', 'page': address.id, **{k: v for k, v in report.items() if k != 'used'}}),
            flush=True)
    return done


def forget(page, listing):
    """Drop what the dataset said about a source page's files, so the next use looks them up again."""
    for path in [path for path in listing if path.startswith(f'{page.root}/')]:
        del listing[path]
    page.published.cache_clear()


def causes(error):
    """The error and the errors behind it."""
    while error is not None:
        yield error
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)


def disk_full(error):
    return any(isinstance(e, DiskGuardError) or getattr(e, 'errno', None) in (errno.ENOSPC, errno.EDQUOT)
               for e in causes(error))


def outage(error):
    """The cause outside the page, 'HTTP 503' or 'network', or None when the failure is the page's own."""
    for e in causes(error):
        if is_retryable(e):
            return f'HTTP {error_status(e)}' if error_status(e) else 'network'
    return None


def reason_for(error, root):
    """The error as the published ledger may show it: without this machine's paths."""
    text = f'{type(error).__name__}: {error}'.replace(str(root), '<out>')
    word = r"""[^\s'",;:)]+"""
    # An unquoted path may hold spaces, so it runs to a quote, colon, semicolon, line end or web address.
    rest = r"""(?:(?!https?://)(?:[^'":;\n]|'(?=\w)))*"""
    return re.sub(rf"""(https?://{word}(?::{word})*)|(?<=')/[^']+|(?<=")/[^"]+"""
                  rf"""|{re.escape(str(Path.home()))}(?:/{rest})?|file:/+{word}{rest}|(?<![\w.<>/])/{word}{rest}""",
                  lambda found: found[1] or '<path>', text)


@contextmanager
def only_run(out):
    """Hold --out for this process. The lock is on the folder itself: no file to upload, and it ends with the process."""
    out.mkdir(parents=True, exist_ok=True)
    folder = os.open(out, os.O_RDONLY)
    try:
        try:
            fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit(f'Another atlas_adapt.py run is using {out}. '
                             'Wait for it, or give this one its own --out.') from None
        yield
    finally:
        os.close(folder)


def save_book(book, ledger, work):
    """Replace the ledger in one step. It is written in work, so a kill leaves nothing beside the pages to upload."""
    work.mkdir(parents=True, exist_ok=True)
    book.parent.mkdir(parents=True, exist_ok=True)
    try:
        atomic(work / book.name, json.dumps(ledger, indent=1, sort_keys=True).encode())
        (work / book.name).replace(book)
    finally:
        drop_partials(book, work)


def read_counts(path):
    """{page: runs that left it}, empty when the file is missing or damaged."""
    try:
        return dict(json.loads(path.read_text()))
    except (FileNotFoundError, ValueError, TypeError):
        return {}


def drop_partials(book, work):
    for folder in (book.parent, work):
        for left in folder.glob(f'{book.name}.*.partial'):
            left.unlink()


def make_page(address, pages, listing, dataset, plan_page, root, log):
    """Build the page in root/work, move it into place and return its ledger entry."""
    near = [page for page in pages if address in reached_pages(page)]
    sources = Sources(near, lambda path: dataset.read(path, limit=64 * 2**20, expected=listing.get(path)))
    plan, entry = plan_page(address, root / 'work/terrain')
    if entry is not None:
        return entry
    out = root / 'work/page'
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    atlas_page._check_space(out, len(plan['tiles']) * 4 * 2**20, atlas_page.BATCH_ARCHIVE_MIN_FREE)
    done = adapt_page(address, sources, plan, out, log=log)
    (out / 'plan.json').write_text(json.dumps(plan, sort_keys=True))
    page = root / atlas_page.page_root(address)
    page.parent.mkdir(parents=True, exist_ok=True)
    out.rename(page)
    # 'active': the generator adopts the adapted tiles, builds the rest and closes the page.
    # No first_built_utc: moved ground is not new ground to monitor.py.
    return {'state': 'active', 'tiles': len(plan['tiles']), 'adapted': len(done), 'first_built_utc': None}


def run(args, **kwargs):
    if args.command == 'pages':
        return _run(args, **kwargs)
    with only_run(Path(args.out).resolve()):
        return _run(args, **kwargs)


def _run(args, *, dataset=None, plan_page=atlas_page.plan_page, log=print):
    dataset = dataset or atlas_page.reader(args.repo)
    archive = {'pages': {}}
    for name in ('breadth-ledger', 'ledger'):
        found = atlas_page.read_json(dataset, f'{layers.EARTH_PAGES}/{name}.json') or {}
        archive['pages'].update(found.get('pages', {}))
    listing = {}
    pages = published_pages(dataset, archive, listing)
    wanted = sorted(set().union(*(reached_pages(page) for page in pages)) if pages else set())
    if args.command == 'pages':
        for address in wanted:
            log(address.id)
        return 0
    if args.page:
        wanted = [atlas_page.parse_page(page) for page in args.page]
    root = Path(args.out).resolve()
    work, book = root / 'work', root / layers.EARTH_LEDGER
    drop_partials(book, work)

    def merged(ledger):  # with what the generator and uploads published meanwhile
        return merge_ledger(atlas_page.read_json(dataset, layers.EARTH_LEDGER) or {}, ledger)

    ledger = merged(json.loads(book.read_text()) if book.exists()
                    else {'schema': atlas_page.LEDGER_SCHEMA, 'pages': {}})
    # Pages an outage left go last, so that a rerun gets past one that never ends.
    behind = read_counts(work / 'left.json')
    wanted = sorted(wanted, key=lambda address: behind.get(address.id, 0))
    failed, left = False, {}  # left: pages not made for a cause outside them, which the ledger does not blame
    last, row = None, 0
    try:
        for address in wanted:
            if ledger['pages'].get(address.id, {}).get('state') in ('active', 'complete'):
                continue
            ledger = merged(ledger)
            if ledger['pages'].get(address.id, {}).get('state') in ('active', 'complete'):
                continue
            atlas_page._check_space(root, 0, atlas_page.BATCH_ARCHIVE_MIN_FREE)
            old = root / atlas_page.page_root(address)
            if old.exists():  # finished by a run that was killed before it recorded the page
                shutil.rmtree(old)
            cause = None
            try:
                forgotten = set()  # each source is looked up again once, so one that keeps changing ends
                while True:
                    try:
                        entry = make_page(address, pages, listing, dataset, plan_page, root, log)
                        break
                    except SourceChanged as change:
                        if change.page.root in forgotten:
                            raise
                        forgotten.add(change.page.root)
                        forget(change.page, listing)
                        log(json.dumps({'event': 'source_changed', 'page': address.id, 'source': change.page.root}),
                            flush=True)
            except Exception as error:  # not done: the next run makes this page again
                if disk_full(error):
                    raise
                reason, cause = reason_for(error, root), outage(error)
                entry = {'state': 'failed', 'reason': reason}
            row = row + 1 if cause and cause == last else 1
            last = cause
            if cause or address.id in behind:
                if cause:
                    behind[address.id] = behind.get(address.id, 0) + 1
                else:
                    del behind[address.id]
                work.mkdir(parents=True, exist_ok=True)
                atomic(work / 'left.json', json.dumps(behind).encode())
            if cause:
                left[address.id] = reason
                if row == OUTAGE_PAGES:
                    raise Stopped(f'{cause}, {row} pages in a row')
                continue
            failed = failed or entry['state'] == 'failed'
            atlas_page.record_page(ledger, address, entry)
            save_book(book, ledger, work)
            log(json.dumps({'event': 'page_failed' if entry['state'] == 'failed' else 'page_adapted',
                            'page': address.id, **entry}), flush=True)
    except Exception as error:
        log(json.dumps({'event': 'run_stopped', 'reason': reason_for(error, root)}), flush=True)
        if disk_full(error):
            raise Stopped(str(error)) from error
        raise
    finally:  # for a person to decide on: every page the ledger holds as failed, then those left
        for page, entry in sorted(ledger['pages'].items()):
            if entry.get('state') == 'failed':
                log(json.dumps({'event': 'still_failed', 'page': page, 'reason': entry.get('reason')}), flush=True)
        for page, reason in left.items():
            log(json.dumps({'event': 'page_left', 'page': page, 'reason': reason}), flush=True)
    return 1 if failed or left else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=('pages', 'run'))
    parser.add_argument('--page', action='append', help='a grid page (default: every page the archive reaches)')
    parser.add_argument('--repo', default='EricSpencer00/earthcraft')
    parser.add_argument('--out', default='runs/scratch/atlas-adapt')
    try:
        return run(parser.parse_args(argv))
    except Stopped:  # the run has said why
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
