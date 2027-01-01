"""Generate the whole Earth one atlas page at a time with the regional generator.

The atlas (global_projection.py, earthcraft-atlas-v1) splits the planet into ~16 km pages, each
with its own transverse Mercator chart and page-local block coordinates. This tool turns one
page into a regional plan the unchanged generator builds in its LQ lane:

  frame     the page chart; west/north at the page's generation envelope; y = metres above sea
            level on every page (vertical offset 0), 1 block = 1 m, Minecraft's whole y -2032..2031;
            a page with higher ground goes up a layer (layer_for): same save, y = metres - 2048 k
  tiles     512 m tiles of the envelope grid that touch the page's own area (its halo belongs to
            its neighbours) and hold land; all-sea tiles and open-ocean pages are not built: the
            save's flat generator is sea up to y 0, so Minecraft colours them in
  water     sea and lake volumes in built tiles from coastline polygons and bathymetry (atlas_water.py)
  indexes   one way index cropped from Overture Maps (overture_ways.py), local to the run
  root      tiles/atlas/v3/ec1/bBBBB/cCCCC/<tx>_<tz>/ on the dataset, never tiles/v2
  archive   off by default: with EARTHCRAFT_ATLAS_LAYOUT=v4 a finished page's tiles are also packed into
            batch zips tiles/atlas/v4/ec1/bBBBB/cCCCC/part-NNNNN.zip of about 20 tiles each, listed by
            index.json beside them (atlas_pack.py, issue #157); readers stay on v3

Pages are taken in rings around configs/atlas-seeds.json. tiles/atlas/v3/ec1/ledger.json on the
dataset records each finished, empty or deferred page, so any runner resumes where the last
stopped; a page's plan and index are published beside its tiles and reused, not rebuilt.

  atlas_page.py page --lonlat LON LAT                    the page and its manifest
  atlas_page.py next [--count N]                         the next pages to build
  atlas_page.py plan --page ec1/b0865/c0309 --out DIR    plan one page locally (no upload)
  atlas_page.py prepare --page ec1/b0865/c0309           plan and index one page and publish them
  atlas_page.py run --budget-minutes 50                  build pages until the budget is spent
  atlas_page.py archive --page ec1/b0865/c0309           publish a finished page's v4 parts and index

Placement: every page also records save_offset_blocks, a fixed position for page (b, c) in one
Minecraft save. Pages sit on an 18,432-block (36-region) grid: x from the column's offset from
the band's middle column, z from the band's offset from the equator band. The whole Earth fits
inside the +/-29,999,984-block world border.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import itertools
import json
import math
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import zlib

import numpy as np
from pyproj import Transformer
from shapely.geometry import box
from shapely.ops import transform

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_canopy  # noqa: E402
import atlas_colour  # noqa: E402
import atlas_cover  # noqa: E402
import atlas_water  # noqa: E402
import atlas_terrain  # noqa: E402
import layers  # noqa: E402
import global_projection as atlas  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ATLAS_ROOT = layers.EARTH   # v3: y 0 = sea level everywhere; v1 and v2 used per-page offsets
LEDGER = layers.EARTH_LEDGER
BREADTH_LEDGER = layers.EARTH_BREADTH
BREADTH_CHUNK = 80  # tiles a publish: 400 files, exactly one Hub commit, and the most a killed job can lose
BREADTH_RESERVE = 180  # seconds of a breadth budget kept for the last commit and the page record
BREADTH_STUCK = 3  # passes in a row that built nothing on a page before breadth stops picking it
FRONT_SILENCE = 3 * 3600  # no runner commit for this long: another machine takes the front
BREADTH = 'breadth.json'  # beside plan.json: a page built by breadth jobs, ahead of the runner
# A page that `prepare` found nothing to build on (sea or deferred). The ledger stays the runner's alone;
# this file only tells the site's address search, which otherwise would ask for the page again.
PAGE_SKIP = 'skip.json'
LEDGER_SCHEMA = 'earthcraft-atlas-ledger-v1'
PLAN_SCHEMA = 'earthcraft-atlas-page-plan-v1'
SEEDS = ROOT / 'configs' / 'atlas-seeds.json'
TILE_M = 512
STRIDE_TILES = 36
STRIDE_BLOCKS = STRIDE_TILES * TILE_M
WORLD_LIMIT = 29_999_984
DIMENSION_MIN_Y = -2032   # Minecraft's whole vertical range at 1 block = 1 m: y -2032 .. 2031
DIMENSION_HEIGHT = 4064
SEA_LEVEL_Y = 0           # one global datum: y = metres above mean sea level, on every page
BUILDING_HEADROOM_M = 200  # above the highest sampled ground, for buildings
# High ground is appended upward in the same save. Layer 0 is the overworld; layer k is the dimension
# earthcraft:layer_k (atlas_layers.py writes its datapack), the same y range with every block standing
# 2048 m higher: y = metres above sea level - 2048 k. 1 block = 1 m holds in every layer, and each layer
# has one datum. Neighbouring layers overlap by 2016 m, so any page with up to ~1,750 m of relief fits
# whole in one of them; the transfer function moves players into a page's layer and back out.
LAYER_STEP_M = 2048
MAX_LAYER = 4              # layer 4 tops out at 10,222 m: Everest with its headroom fits
LAYER_FLOOR_MARGIN_M = 64  # below the lowest sampled ground in a raised layer (sampling misses valley floors)
SAMPLES_PER_TILE = 8       # terrain samples per tile edge (64 per tile)
TERRAIN_ZOOM = 12          # ~38 m Terrarium pixels at the equator
TERRAIN_VERSION = 'filled-v6'  # terrain model of a built page; older pages (nearest-pixel terraces and coarser-zoom fills, see-through steps, flat roofs for roof:shape, grey stone-brick walls, walls not taken from the roof colour or shaded darker than it) are rebuilt
SEA_M = -2.0               # a tile whose every sample is below this is sea: Minecraft generates it
WEB_MERCATOR_LIMIT = 85.0
WAY_INDEX = 'overture-ways'
DONE_STATES = ('complete', 'empty', 'sea', 'deferred')
# Pages once deferred because their ground stood above the overworld; layers now hold them.
HEIGHT_DEFERRAL = 'building headroom'
LANE_STAGES = (0, 1)       # the lq lane: sources and geometry
JOURNAL = 'journal/jobs.sqlite'  # a paused page's job journal, under its page root, for the next run
# v4 archives (issue #157): stored batch zips of about 20 tiles each plus a page index, written beside the
# v3 tiles when EARTHCRAFT_ATLAS_LAYOUT=v4. Off by default: v3 stays the published layout and readers read v3.
# Only one batch (BATCH_ARCHIVE_CAP bytes at most) is staged locally at a time; the page is never staged whole.
LAYOUT_ENV = 'EARTHCRAFT_ATLAS_LAYOUT'
LAYOUTS = ('v3', 'v4')
ATLAS_V4_ROOT = 'tiles/atlas/v4/ec1'
PAGE_INDEX = 'index.json'
PAGE_INDEX_CAP = 4 * 2**20          # bytes the page index may hold (~1,000 tile names)
PAGE_ARCHIVE_CAP = 4 * 2**30        # bytes of v3 tiles one page may read back in total (read bound only)
BATCH_ARCHIVE_TILES = 20            # tiles per batch archive (about 30 MiB at ~1.5 MiB a tile)
BATCH_ARCHIVE_CAP = 64 * 2**20      # bytes one batch archive may hold, headers included
BATCH_ARCHIVE_MIN_FREE = 2 * 2**30  # free space that must remain after a batch is staged
TILE_MANIFEST_LIMIT = 16 * 2**20


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


# --------------------------------------------------------------------------
# Pages


def parse_page(text):
    """'ec1/b0865/c0309', 'b0865/c0309' or '865,309' -> PageAddress."""
    text = str(text).strip()
    if ',' in text:
        band, column = (int(part) for part in text.split(','))
    else:
        pieces = [p for p in text.split('/') if p and p != 'ec1']
        if len(pieces) != 2 or pieces[0][0] != 'b' or pieces[1][0] != 'c':
            raise ValueError(f'Page must look like ec1/bBBBB/cCCCC, not {text!r}')
        band, column = int(pieces[0][1:]), int(pieces[1][1:])
    if not 0 <= band < atlas.BAND_COUNT or not 0 <= column < atlas.columns_in_band(band):
        raise ValueError(f'Page outside the atlas: {text!r}')
    return atlas.PageAddress(band, column)


def page_root(address):
    return f'{ATLAS_ROOT}/b{address.band:04d}/c{address.column:04d}'


def save_offset(address):
    """Fixed block position of the page's frame origin in one save (see module docstring)."""
    columns = atlas.columns_in_band(address.band)
    x = (address.column - columns // 2) * STRIDE_BLOCKS
    z = (atlas.BAND_COUNT // 2 - 1 - address.band) * STRIDE_BLOCKS
    if abs(x) + STRIDE_BLOCKS >= WORLD_LIMIT or abs(z) + STRIDE_BLOCKS >= WORLD_LIMIT:
        raise ValueError('Page placement outside the Minecraft world border')
    return [x, z]


def load_seeds(path=SEEDS):
    seeds = json.loads(Path(path).read_text())['seeds']
    if not seeds:
        raise ValueError('At least one atlas seed is required')
    return [(seed['id'], float(seed['lonlat'][0]), float(seed['lonlat'][1])) for seed in seeds]


def _band_center_lat(band):
    return atlas.band_latitudes(band)[1]


def ring(lon, lat, k):
    """Pages at Chebyshev distance k (in bands, and in columns of each band) from (lon, lat)."""
    origin = atlas.address_for(lon, lat)
    for band in range(origin.band - k, origin.band + k + 1):
        if not 0 <= band < atlas.BAND_COUNT:
            continue
        columns = atlas.columns_in_band(band)
        center = atlas.address_for(lon, _band_center_lat(band)).column
        edge = abs(band - origin.band) == k
        for offset in (range(-k, k + 1) if edge else (-k, k)):
            if 2 * k + 1 > columns and abs(offset) > columns // 2:
                continue
            yield atlas.PageAddress(band, (center + offset) % columns)


def page_order(seeds, *, max_ring=None):
    """Every page once: ring 0 of each seed, then ring 1 of each seed, and so on."""
    seen = set()
    limit = max_ring if max_ring is not None else atlas.BAND_COUNT + max(
        atlas.columns_in_band(b) for b in range(atlas.BAND_COUNT))
    for k in range(limit + 1):
        for _, lon, lat in seeds:
            for address in ring(lon, lat, k):
                if address not in seen:
                    seen.add(address)
                    yield address


# Per-page layers read by every tile, stored beside the way index: plan key -> module (VERSION, NAME, build).
PAGE_LAYERS = {'cover': atlas_cover, 'canopy': atlas_canopy, 'colour': atlas_colour}


def versions():
    """The current version of each part of an atlas page. Plans, ledger entries, tile manifests (layers) and the
    site (dashboard/atlas-versions.json, checked by tests) all compare against this one definition."""
    return {'terrain': TERRAIN_VERSION, 'water': atlas_water.VERSION,
            **{key: layer.VERSION for key, layer in PAGE_LAYERS.items()}}


def stale_parts(record):
    """The parts of a plan, ledger entry or tile's layers that are missing or not current."""
    return sorted(key for key, version in versions().items() if record.get(key) != version)


def current_layers(record):
    """True when a plan or ledger entry carries every page layer at its current version."""
    return all(record.get(key) == layer.VERSION for key, layer in PAGE_LAYERS.items())


def done(entry):
    """A page that needs no more work; a page deferred only for height is retried in a raised layer."""
    if entry.get('state') == 'deferred' and HEIGHT_DEFERRAL in str(entry.get('reason', '')):
        return False
    if entry.get('state') == 'complete' and (entry.get('terrain') != TERRAIN_VERSION or not current_layers(entry)):
        return False  # built before the current terrain, land cover, trees or colour: rebuilt in place, newest shard wins
    return entry.get('state') in DONE_STATES


def layer_for(low, high):
    """The lowest layer whose y range holds ground low..high m plus the building headroom, or None."""
    top = DIMENSION_MIN_Y + DIMENSION_HEIGHT - 2
    for layer in range(MAX_LAYER + 1):
        offset = SEA_LEVEL_Y - layer * LAYER_STEP_M
        if high + offset + BUILDING_HEADROOM_M >= top:
            continue
        # Layer 0 keeps the sea and clamps sea floor deeper than its bottom (atlas_water); a raised layer
        # has no sea, so its lowest ground must stand above the floor.
        if layer and low + offset < DIMENSION_MIN_Y + 1 + LAYER_FLOOR_MARGIN_M:
            return None
        return layer
    return None


def layer_dimension(layer):
    return 'minecraft:overworld' if layer == 0 else f'earthcraft:layer_{layer}'


def layer_save_dir(layer):
    """Where the layer's region files sit inside the one save."""
    return '.' if layer == 0 else f'dimensions/earthcraft/layer_{layer}'


def work_order(ledger, seeds, breadth=None):
    """Every page left to build: started pages, then ground nobody has built, then finished pages of an older version.
    A version bump used to restart the whole world at the first seed, and new ground stopped (2026-12-16 to 12-23)."""
    pages, elsewhere = ledger.get('pages', {}), (breadth or {}).get('pages', {})
    started = [parse_page(pid) for pid, entry in pages.items() if entry.get('state') == 'active']
    yield from started
    for address in page_order(seeds):
        entry = pages.get(address.id, {})
        if (address not in started and entry.get('state') != 'complete' and not done(entry)
                and elsewhere.get(address.id, {}).get('state') not in DONE_STATES):
            yield address
    yield from (parse_page(pid) for pid, entry in pages.items() if entry.get('state') == 'complete' and not done(entry))


def next_pages(ledger, seeds, count=1, breadth=None):
    return list(itertools.islice(work_order(ledger, seeds, breadth), count))


# --------------------------------------------------------------------------
# Terrain sample and plan


def sample_tiles(address, frame, candidates, cache, source=atlas_terrain.DEFAULT):
    """{tile id: (min, max)} of the plan's terrain (Terrarium by default) on a SAMPLES_PER_TILE grid in each tile."""
    inverse = Transformer.from_crs(frame['crs'], 4326, always_xy=True)
    step = TILE_M / SAMPLES_PER_TILE
    offsets = (np.arange(SAMPLES_PER_TILE) + 0.5) * step
    xs, ys, owners = [], [], []
    for tile in candidates:
        gx, gy = np.meshgrid(tile['west'] + offsets, tile['north'] - offsets)
        xs.append(gx.ravel())
        ys.append(gy.ravel())
        owners.extend([tile['id']] * gx.size)
    lon, lat = inverse.transform(np.concatenate(xs), np.concatenate(ys))
    lon, lat = np.asarray(lon), np.asarray(lat)
    values = atlas_terrain.sample(lon, lat, TERRAIN_ZOOM, cache, source=source)
    if not np.isfinite(values).all():
        raise ValueError('Missing terrain samples')
    result = {}
    owners = np.asarray(owners)
    for tile in candidates:
        chosen = values[owners == tile['id']]
        result[tile['id']] = (float(chosen.min()), float(chosen.max()))
    return result


def plan_page(address, cache, *, seed=None):
    """(plan, None) for a buildable page, or (None, {'state': ..., 'reason': ...}) for one to skip."""
    manifest = atlas.page_manifest(address)
    bounds = manifest['geographic_bounds']
    if max(abs(bounds['south']), abs(bounds['north'])) > WEB_MERCATOR_LIMIT:
        return None, {'state': 'deferred', 'reason': 'polar page: the terrain source stops at 85 degrees'}
    envelope = manifest['generation']['envelope']
    crs = manifest['projection']['wkt']
    if envelope['east'] - envelope['west'] > STRIDE_BLOCKS or envelope['north'] - envelope['south'] > STRIDE_BLOCKS:
        raise ValueError('Page envelope exceeds its save stride')
    frame = {'crs': crs, 'west': envelope['west'], 'north': envelope['north'], 'vertical_offset_m': SEA_LEVEL_Y,
             'dimension_min_y': DIMENSION_MIN_Y, 'dimension_height': DIMENSION_HEIGHT, 'atlas_page': address.id,
             'unbuilt_fill': atlas_water.OCEAN_FILL, 'layer': 0, 'dimension': layer_dimension(0)}
    project = Transformer.from_crs(4326, crs, always_xy=True)
    owned = transform(project.transform, box(bounds['west'], bounds['south'], bounds['east'], bounds['north'])
                      .segmentize(0.01))
    columns = math.ceil((envelope['east'] - envelope['west']) / TILE_M)
    rows = math.ceil((envelope['north'] - envelope['south']) / TILE_M)
    candidates = []
    for tz in range(rows):
        for tx in range(columns):
            west, north = envelope['west'] + tx * TILE_M, envelope['north'] - tz * TILE_M
            area = owned.intersection(box(west, north - TILE_M, west + TILE_M, north)).area
            if area > 0:
                candidates.append({'id': f'{tx}_{tz}', 'tx': tx, 'tz': tz, 'west': west, 'north': north,
                                   'size': TILE_M, 'city_area_m2': area,
                                   'source_bounds': [west - 32, north - TILE_M - 32, west + TILE_M + 32, north + 32],
                                   'world_offset_xz': [tx * TILE_M, tz * TILE_M]})
    elevations = sample_tiles(address, frame, candidates, cache)
    # Sea level is y 0 and the save's flat generator is sea up to y 0 (atlas_water.ocean_layers), so a
    # tile that is all sea costs nothing: it is not built or stored, Minecraft colours it in.
    tiles = [tile for tile in candidates if elevations[tile['id']][1] > SEA_M]
    if not tiles:
        return None, {'state': 'sea', 'reason': 'open ocean: generated by Minecraft at sea level, nothing to build'}
    low = min(elevations[tile['id']][0] for tile in tiles)
    high = max(elevations[tile['id']][1] for tile in tiles)
    # In the overworld only the top can overflow: no dry land lies below -2029 m, and sea floor deeper than
    # that is held above the dimension floor by atlas_water and counted. Higher pages go up a layer.
    layer = layer_for(low, high)
    if layer is None:
        return None, {'state': 'deferred', 'reason': f'ground {low:.0f} to {high:.0f} m spans more than one layer '
                      f'at 1 block = 1 m with {BUILDING_HEADROOM_M} m headroom', 'elevation_range_m': [low, high]}
    if layer:
        # A raised layer stands above the sea, so nothing is generated in its unbuilt chunks.
        frame.update(vertical_offset_m=SEA_LEVEL_Y - layer * LAYER_STEP_M, layer=layer,
                     dimension=layer_dimension(layer), unbuilt_fill=None)
    if seed is not None and atlas.address_for(*seed) == address:
        focus = atlas.page_coordinates(seed[0], seed[1], address)
        fx, fz = focus['x'], focus['z']
    else:
        fx = fz = None
    for tile in tiles:
        cx, cz = tile['tx'] * TILE_M + TILE_M / 2, tile['tz'] * TILE_M + TILE_M / 2
        if fx is None:
            fx, fz = (envelope['east'] - envelope['west']) / 2, (envelope['north'] - envelope['south']) / 2
        tile['priority'] = (cx - fx) ** 2 + (cz - fz) ** 2
        tile['sampled_elevation_m'] = list(elevations[tile['id']])
    tiles.sort(key=lambda tile: (tile['priority'], tile['id']))
    plan = {'schema': PLAN_SCHEMA, 'schema_version': 1,
            'scope': f'Atlas page {address.id}: tiles of the page area with land; all-sea tiles are generated '
                     'by Minecraft at sea level; the halo belongs to neighbouring pages',
            'frame': frame, 'tile_size_m': TILE_M, 'source_halo_m': 32, 'tiles': tiles,
            'city_area_m2': owned.area, 'tiled_area_m2': len(tiles) * TILE_M ** 2,
            # No footprint index: the way index already holds Overture's buildings theme with its heights
            # (regional_generate.building_provenance); the LQ footprint supplement would duplicate them.
            'tile_prefix': page_root(address), 'indexes': {'ways': [WAY_INDEX], 'footprints': None},
            'water': atlas_water.VERSION, 'terrain': TERRAIN_VERSION, 'cover': atlas_cover.VERSION,
            'canopy': atlas_canopy.VERSION, 'colour': atlas_colour.VERSION, 'sea_level_y': frame['vertical_offset_m'],
            'layer': {'index': layer, 'dimension': frame['dimension'], 'save_dir': layer_save_dir(layer),
                      'step_m': LAYER_STEP_M},
            'max_sampled_local_scale_error_ppm': manifest['projection']['maximum_sampled_scale_error_ppm'],
            'atlas': {'page_id': address.id, 'band': address.band, 'column': address.column,
                      'geographic_bounds': bounds, 'envelope': envelope, 'save_offset_blocks': save_offset(address),
                      'save_stride_blocks': STRIDE_BLOCKS, 'proj_version': manifest['proj_version'],
                      'terrain_sample': {'source': atlas_terrain.LABELS[atlas_terrain.DEFAULT], 'zoom': TERRAIN_ZOOM,
                                         'samples_per_tile': SAMPLES_PER_TILE ** 2, 'range_m': [low, high],
                                         'sea_threshold_m': SEA_M,
                                         'sea_tiles_generated_by_minecraft': len(candidates) - len(tiles)}},
            'quality_policy': 'LQ: terrain, Overture/OSM ways and buildings with presentation estimates',
            'llm_used': False, 'installed': False}
    return atlas_terrain.with_source(plan, atlas_terrain.DEFAULT), None


def way_window(plan):
    """WGS84 box around the page's generation envelope (plus the tile halo) for the way crop."""
    envelope = plan['atlas']['envelope']
    inverse = Transformer.from_crs(plan['frame']['crs'], 4326, always_xy=True)
    shape = transform(inverse.transform, box(envelope['west'] - 64, envelope['south'] - 64,
                                             envelope['east'] + 64, envelope['north'] + 64).segmentize(500))
    return list(shape.bounds)


# --------------------------------------------------------------------------
# Dataset state


def reader(repo):
    from hf_store import DatasetReader
    return DatasetReader(repo)


def read_json(dataset, path):
    try:
        return json.loads(dataset.read(path, limit=64 * 2**20))
    except FileNotFoundError:
        return None


def publish(paths_root, dest, *, repo, scratch, python=sys.executable, min_free='8GiB'):
    """Upload a small local folder to dest/ with hf_store (verified, ledgered commits)."""
    env = dict(os.environ)
    env.setdefault('HF_TOKEN', 'proxy-injected')  # cloud sessions: the network proxy supplies the real token
    command = [str(python), str(ROOT / 'scripts' / 'hf_store.py'), '--repo', repo, '--scratch', str(scratch),
               '--cap', '6GiB', '--min-free', min_free, 'push-files', '--src', str(paths_root), '--dest', dest]
    result = subprocess.run(command, env=env, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f'hf_store push-files {dest} failed: {result.stderr[-2000:]}')
    return result.stdout


def with_first_built(entry, before):
    """The entry with first_built_utc: when the page was first finished. A rebuild keeps it, so monitor.py can tell
    new ground from rebuilt ground. Pages finished before 2026-12-23 carry None."""
    if 'first_built_utc' in before or before.get('state') == 'complete':
        return {**entry, 'first_built_utc': before.get('first_built_utc')}
    return {**entry, 'first_built_utc': utc_now()} if entry.get('state') == 'complete' else dict(entry)


def record_page(ledger, address, entry):
    pages = ledger.setdefault('pages', {})
    pages[address.id] = {**with_first_built(entry, pages.get(address.id, {})), 'updated_utc': utc_now()}
    ledger['schema'], ledger['updated_utc'] = LEDGER_SCHEMA, utc_now()


def save_ledger(ledger, *, repo, scratch, python):
    staging = Path(scratch) / 'ledger'
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    (staging / 'ledger.json').write_text(json.dumps(ledger, indent=1, sort_keys=True))
    publish(staging, ATLAS_ROOT, repo=repo, scratch=Path(scratch) / 'hf', python=python)
    shutil.rmtree(staging, ignore_errors=True)


# --------------------------------------------------------------------------
# Prepare one page's control directory


def prepare_page(address, control, cache, *, dataset, repo, scratch, python, seed=None, log=print):
    """Control dir with plan.json, frame.json and indexes/, from the dataset if published, else built.

    Returns (plan, skip): skip is a ledger entry when the page has nothing to build."""
    control = Path(control)
    root = page_root(address)
    indexes = control / 'indexes'
    if (control / 'plan.json').exists() and (indexes / f'{WAY_INDEX}.sqlite').exists() \
            and all((indexes / layer.NAME).exists() for layer in PAGE_LAYERS.values()):
        return json.loads((control / 'plan.json').read_text()), None
    control.mkdir(parents=True, exist_ok=True)
    published = read_json(dataset, f'{root}/plan.json')
    if published is not None:
        plan = published
        if stale_parts(plan):
            # An older page being rebuilt: the new plan hash makes its published tiles ineligible for
            # adoption, so every tile is built again with the current terrain, water, land cover and trees.
            stale = [layer for key, layer in PAGE_LAYERS.items() if plan.get(key) != layer.VERSION]
            plan = {**plan, 'terrain': TERRAIN_VERSION, 'water': atlas_water.VERSION,
                    **{key: layer.VERSION for key, layer in PAGE_LAYERS.items()}}
            upgrade = Path(scratch) / 'plan-upgrade'
            shutil.rmtree(upgrade, ignore_errors=True)
            (upgrade / 'indexes').mkdir(parents=True)
            (upgrade / 'plan.json').write_text(json.dumps(plan, sort_keys=True))
            indexes.mkdir(parents=True, exist_ok=True)
            for layer in stale:
                (indexes / layer.NAME).write_bytes(layer.build(plan))
                os.link(indexes / layer.NAME, upgrade / 'indexes' / layer.NAME)
            publish(upgrade, root, repo=repo, scratch=Path(scratch) / 'hf', python=python)
            shutil.rmtree(upgrade, ignore_errors=True)
            log(json.dumps({'event': 'atlas_page_plan_upgraded', 'page': address.id, 'terrain': TERRAIN_VERSION}),
                flush=True)
        names = [f'{WAY_INDEX}.sqlite', f'{WAY_INDEX}.json', *(layer.NAME for layer in PAGE_LAYERS.values())]
        remote = dataset.info([f'{root}/indexes/{name}' for name in names])
        for name in names:
            if f'{root}/indexes/{name}' in remote and not (indexes / name).exists():
                dataset.download(f'{root}/indexes/{name}', indexes / name, expected=remote[f'{root}/indexes/{name}'])
        if (indexes / f'{WAY_INDEX}.sqlite').exists():
            log(json.dumps({'event': 'atlas_page_fetched', 'page': address.id, 'tiles': len(plan['tiles'])}), flush=True)
    else:
        started = time.time()
        plan, skip = plan_page(address, cache, seed=seed)
        if skip is not None:
            return None, skip
        log(json.dumps({'event': 'atlas_page_planned', 'page': address.id, 'tiles': len(plan['tiles']),
                        'vertical_offset_m': plan['frame']['vertical_offset_m'],
                        'seconds': round(time.time() - started, 1)}), flush=True)
    built = not (indexes / f'{WAY_INDEX}.sqlite').exists()
    if built:
        import overture_ways
        started = time.time()
        receipt = overture_ways.build_index(way_window(plan), indexes / f'{WAY_INDEX}.sqlite', plan['frame']['crs'],
                                            log=log)
        log(json.dumps({'event': 'atlas_ways_indexed', 'page': address.id, 'ways': receipt['metadata']['ways'],
                        'seconds': round(time.time() - started, 1)}), flush=True)
    # A plan the dataset does not have yet is published even when its index was built by an earlier attempt:
    # that attempt's publish may have failed, and a retry that skipped it left every tile "not planned yet".
    if built or published is None:
        staging = Path(scratch) / 'page-publish'
        shutil.rmtree(staging, ignore_errors=True)
        (staging / 'indexes').mkdir(parents=True)
        (staging / 'plan.json').write_text(json.dumps(plan, sort_keys=True))
        for layer in PAGE_LAYERS.values():
            if not (indexes / layer.NAME).exists():
                (indexes / layer.NAME).write_bytes(layer.build(plan))
        for name in (f'{WAY_INDEX}.sqlite', f'{WAY_INDEX}.json', *(layer.NAME for layer in PAGE_LAYERS.values())):
            os.link(indexes / name, staging / 'indexes' / name)
        publish(staging, root, repo=repo, scratch=Path(scratch) / 'hf', python=python)
        shutil.rmtree(staging, ignore_errors=True)
        log(json.dumps({'event': 'atlas_page_published', 'page': address.id, 'root': root}), flush=True)
    (control / 'plan.json').write_text(json.dumps(plan))
    (control / 'frame.json').write_text(json.dumps(plan['frame']))
    return plan, None


def open_stages(control):
    """{state: count} of the page's lq-lane jobs; empty before the first worker starts.

    A job behind a failed earlier stage of its tile is 'blocked': claim_tile never leases it, so it
    is as finished as the failure that stopped it."""
    path = Path(control) / 'jobs.sqlite'
    if not path.exists():
        return {}
    lane = ",".join(map(str, LANE_STAGES))
    with sqlite3.connect(path, timeout=20) as db:
        rows = db.execute(
            "SELECT CASE WHEN j.state NOT IN ('complete','failed') AND EXISTS (SELECT 1 FROM jobs p "
            "WHERE p.tile=j.tile AND p.stage<j.stage AND p.state='failed') THEN 'blocked' ELSE j.state END AS s, "
            f"count(*) FROM jobs j WHERE j.stage IN ({lane}) GROUP BY s").fetchall()
    return dict(rows)


def foreign_evidence(control, root):
    """Completed lq stages whose evidence is not a tile published under this page's root.

    A page is complete only when every finished tile was built and published here; any other
    evidence (another plan's index, a local path) means something retired tiles it should not have."""
    path = Path(control) / 'jobs.sqlite'
    if not path.exists():
        return 0
    with sqlite3.connect(path, timeout=20) as db:
        return db.execute(f'SELECT count(*) FROM jobs WHERE stage IN ({",".join(map(str, LANE_STAGES))}) '
                          "AND state='complete' AND coalesce(evidence,'') NOT LIKE ?",
                          (root + '/%',)).fetchone()[0]


# --------------------------------------------------------------------------
# Journal hand-over between runs
#
# Each scheduled run has its own short-lived machine, so a page's job journal (control/jobs.sqlite)
# ends with the run that paused it. Without it the next run starts the page from a fresh journal and
# re-verifies every tile it already published, one at a time, before it builds anything new. The run
# that pauses a page publishes its journal under the page root; the next run restores it, and falls
# back to that re-verification only when there is no usable copy.


def _reopen_for_resume(db):
    """Leases and local failure receipts do not survive the machine: both go back to pending."""
    db.execute("UPDATE jobs SET state='pending',token=NULL,owner=NULL,expires=NULL,not_before=0 "
               "WHERE state='running'")
    db.execute("UPDATE jobs SET state='pending',evidence=NULL,evidence_sha256=NULL,token=NULL,owner=NULL,"
               "expires=NULL,not_before=0 WHERE state='failed'")


def _lane_counts(db):
    lane = ",".join(map(str, LANE_STAGES))
    return dict(db.execute(f'SELECT state, count(*) FROM jobs WHERE stage IN ({lane}) GROUP BY state'))


def snapshot_journal(control, target):
    """A self-contained copy of the page's journal that a new machine can resume from."""
    source, target = Path(control) / 'jobs.sqlite', Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    with closing(sqlite3.connect(source, timeout=20)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        dst.execute('PRAGMA journal_mode=DELETE')
        _reopen_for_resume(dst)
        dst.commit()
        dst.execute('VACUUM')
    # Some SQLite builds (Homebrew's, pyenv's on a Mac) leave the source's shared-memory index beside the copy.
    Path(f'{target}-shm').unlink(missing_ok=True)
    return target


def save_journal(address, control, *, repo, scratch, python, log=print):
    """Publish a paused page's journal for the next run. Never fails the run: the fallback is re-verification."""
    if not (Path(control) / 'jobs.sqlite').exists():
        return False
    staging = Path(scratch) / 'journal-publish'
    try:
        shutil.rmtree(staging, ignore_errors=True)
        snapshot = snapshot_journal(control, staging / Path(JOURNAL).name)
        size = snapshot.stat().st_size
        publish(staging, f'{page_root(address)}/{Path(JOURNAL).parent}', repo=repo, scratch=Path(scratch) / 'hf',
                python=python)
        log(json.dumps({'event': 'atlas_journal_saved', 'page': address.id, 'bytes': size}), flush=True)
        return True
    except Exception as error:  # noqa: BLE001 - the next run can still resume without it
        log(json.dumps({'event': 'atlas_journal_save_failed', 'page': address.id, 'error': str(error)[-500:]}),
            flush=True)
        return False
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def restore_journal(address, control, plan, *, dataset, log=print):
    """Resume a page from the journal an earlier run published, if this machine has none of its own.

    The copy must be intact and must belong to this exact plan; anything else is discarded and the
    workers fall back to re-verifying published tiles. Its completed stages carry Hub-verified
    evidence, so they need no second check."""
    from tile_jobs import digest
    target = Path(control) / 'jobs.sqlite'
    if target.exists():
        return None
    path = f'{page_root(address)}/{JOURNAL}'
    incoming = Path(control) / 'jobs.sqlite.restore'
    try:
        expected = dataset.info([path]).get(path)
        if expected is None:
            return None
        incoming.unlink(missing_ok=True)
        dataset.download(path, incoming, expected=expected)
        with closing(sqlite3.connect(incoming)) as db:
            if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('journal copy is damaged')
            fingerprint = db.execute("SELECT value FROM meta WHERE key='plan'").fetchone()
            if not fingerprint or fingerprint[0] != digest(plan):
                raise ValueError('journal copy belongs to another plan')
            _reopen_for_resume(db)
            db.commit()
            states = _lane_counts(db)
        os.replace(incoming, target)
    except Exception as error:  # noqa: BLE001 - a fresh journal and re-verification still work
        incoming.unlink(missing_ok=True)
        log(json.dumps({'event': 'atlas_journal_restore_failed', 'page': address.id, 'error': str(error)[-500:]}),
            flush=True)
        return None
    log(json.dumps({'event': 'atlas_journal_restored', 'page': address.id, 'stages': states}), flush=True)
    return states


# --------------------------------------------------------------------------
# v4 page archive (off by default)
#
# With EARTHCRAFT_ATLAS_LAYOUT=v4, a finished page's published v3 tiles are read back (each file checked
# against its tile.json hash) and split into batches of at most BATCH_ARCHIVE_TILES tiles and
# BATCH_ARCHIVE_CAP bytes. Each batch is written to capped scratch as one stored zip, verified member by
# member, published as tiles/atlas/v4/ec1/bBBBB/cCCCC/part-NNNNN.zip, and deleted locally before the next
# batch is read. index.json, listing which tiles each part holds, is published last, so a page without an
# index is unfinished. The v3 tiles stay where they are and remain what readers use. Unset (or v3), nothing
# here runs and the published path is unchanged.


def atlas_layout(environ=None):
    """'v3' (default) or 'v4' from EARTHCRAFT_ATLAS_LAYOUT; anything else is refused."""
    value = str((os.environ if environ is None else environ).get(LAYOUT_ENV, '')).strip().lower() or 'v3'
    if value not in LAYOUTS:
        raise ValueError(f'{LAYOUT_ENV} must be one of {", ".join(LAYOUTS)}, not {value!r}')
    return value


def page_archive_root(address):
    return f'{ATLAS_V4_ROOT}/b{address.band:04d}/c{address.column:04d}'


def page_archive_path(address):
    """The page index; the batch archives it lists sit beside it."""
    return f'{page_archive_root(address)}/{PAGE_INDEX}'


def _sha256(data):
    import hashlib
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path):
    import hashlib
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(2**20), b''):
            digest.update(block)
    return digest.hexdigest()


def page_tile_files(address, plan, dataset, *, cap=PAGE_ARCHIVE_CAP, expected=None):
    """Yield (tile, {file relative to the tile: bytes}) for the page's published v3 tiles, in tile order.

    Each file comes from the tile's tile.json listing and must match its sha256; tile.json itself is
    included. Tiles with no tile.json (all-sea, failed) are left out. The listed bytes are counted
    against `cap` before each file is read. `expected`, if a dict, receives {member: sha256}."""
    root = page_root(address)
    total = 0
    for tile in sorted(t['id'] for t in plan['tiles']):
        base = f'{root}/{tile}'
        try:
            raw = dataset.read(f'{base}/tile.json', limit=TILE_MANIFEST_LIMIT)
        except FileNotFoundError:
            continue
        files = {'tile.json': raw}
        total += len(raw)
        for entry in json.loads(raw).get('files', []):
            path = entry['path']
            if not path.startswith(base + '/'):
                raise ValueError(f'{base}/tile.json lists a file outside its tile: {path}')
            total += int(entry['bytes'])
            if total > cap:
                raise ValueError(f'Page archive for {address.id} exceeds its {cap} byte cap')
            data = dataset.read(path, limit=cap)
            if len(data) != int(entry['bytes']) or _sha256(data) != entry['sha256']:
                raise ValueError(f'{path} does not match its tile.json entry')
            files[path[len(base) + 1:]] = data
        if expected is not None:
            expected.update({f'{tile}/{name}': _sha256(data) for name, data in files.items()})
        yield tile, files


def _check_space(directory, need, min_free):
    free = shutil.disk_usage(directory).free
    if free < need + min_free:
        raise RuntimeError(f'Not enough free space to stage {need} bytes with {min_free} bytes left ({free} free)')


def build_batch_archive(batch, target, *, cap=BATCH_ARCHIVE_CAP, min_free=BATCH_ARCHIVE_MIN_FREE):
    """Write one batch [(tile, files)] to `target` as a stored zip and verify every member.

    The byte cap and the free-space floor are checked before anything is written; the file is
    written once and removed again if anything fails. Returns the part entry for the page index:
    {'name', 'tiles', 'members', 'bytes', 'sha256'}."""
    import zipfile
    import atlas_pack
    target = Path(target)
    need = atlas_pack.archive_bound(batch)
    if need > cap:
        raise ValueError(f'Batch {target.name} needs {need} bytes, over its {cap} byte cap')
    if target.exists():
        raise FileExistsError(f'{target} is already staged')
    target.parent.mkdir(parents=True, exist_ok=True)
    _check_space(target.parent, need, min_free)
    expected = {f'{tile}/{name}': _sha256(data) for tile, files in batch for name, data in files.items()}
    try:
        written = atlas_pack.write_archive(target, batch)
        size = target.stat().st_size
        if size > cap:
            raise ValueError(f'Batch {target.name} is {size} bytes, over its {cap} byte cap')
        with zipfile.ZipFile(target) as archive:
            if any(info.compress_type != zipfile.ZIP_STORED for info in archive.infolist()):
                raise ValueError(f'Batch {target.name} holds a compressed member')
        tiles = [tile for tile, _ in batch]
        found = {}
        for tile in tiles:
            for name, data in atlas_pack.read_tile(target, tile).items():
                found[f'{tile}/{name}'] = _sha256(data)
        if found != expected:
            raise ValueError(f'Batch {target.name} does not round-trip its tiles')
        return {'name': target.name, 'tiles': tiles, 'members': len(written), 'bytes': size,
                'sha256': _sha256_file(target)}
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def page_batches(address, plan, dataset, *, tiles=BATCH_ARCHIVE_TILES, cap=BATCH_ARCHIVE_CAP):
    """The page's published v3 tiles in batches, read lazily: one batch in memory at a time."""
    import atlas_pack
    return atlas_pack.batches(page_tile_files(address, plan, dataset), max_tiles=tiles, cap=cap)


def part_published(dataset, path, sha256):
    """True when `path` is already on the Hub with this sha256 (an LFS hash), so it need not be sent again.

    Any lookup problem answers False: the part is then published as before, which costs bytes, not data."""
    try:
        remote = dataset.info([path]).get(path)
    except Exception:  # noqa: BLE001 - a failed lookup must never skip an upload
        return False
    return bool(remote and remote.sha256 and remote.sha256 == sha256)


def write_page_archive(address, plan, *, dataset, repo, scratch, python, log=print):
    """Publish a finished page's v4 batch archives and index beside its v3 tiles.

    One batch at a time is staged under scratch/page-archive, verified, published and deleted before
    the next is read. Never fails the run: v3 is still published. Returns the archive summary
    ({'path': index path, 'sha256': index sha256, 'tiles', 'bytes', 'parts'}), or None when it was not
    written."""
    import atlas_pack
    staging = Path(scratch) / 'page-archive'
    root = page_archive_root(address)
    try:
        parts = []
        for number, batch in enumerate(page_batches(address, plan, dataset, tiles=BATCH_ARCHIVE_TILES,
                                                    cap=BATCH_ARCHIVE_CAP)):
            shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir(parents=True)
            part = build_batch_archive(batch, staging / atlas_pack.batch_name(number), cap=BATCH_ARCHIVE_CAP,
                                       min_free=BATCH_ARCHIVE_MIN_FREE)
            # A rerun skips a part that is already published with the same bytes (the archive is
            # deterministic), so only missing or different parts are uploaded.
            kept = part_published(dataset, f'{root}/{part["name"]}', part['sha256'])
            if not kept:
                publish(staging, root, repo=repo, scratch=Path(scratch) / 'hf', python=python)
            shutil.rmtree(staging, ignore_errors=True)
            parts.append(part)
            log(json.dumps({'event': 'atlas_archive_part', 'page': address.id, 'part': part['name'],
                            'tiles': len(part['tiles']), 'bytes': part['bytes'], 'kept': kept}), flush=True)
        if not parts:
            log(json.dumps({'event': 'atlas_archive_skipped', 'page': address.id, 'reason': 'no published tiles'}),
                flush=True)
            return None
        index = atlas_pack.page_index(address.id, parts)
        data = (json.dumps(index, indent=1, sort_keys=True) + '\n').encode()
        if len(data) > PAGE_INDEX_CAP:
            raise ValueError(f'Page index for {address.id} is {len(data)} bytes, over its cap')
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        _check_space(staging, len(data), BATCH_ARCHIVE_MIN_FREE)
        (staging / PAGE_INDEX).write_bytes(data)
        publish(staging, root, repo=repo, scratch=Path(scratch) / 'hf', python=python)
        summary = {'path': page_archive_path(address), 'sha256': _sha256(data), 'tiles': index['tiles'],
                   'bytes': index['bytes'], 'parts': len(parts)}
        log(json.dumps({'event': 'atlas_archive_published', 'page': address.id, **summary}), flush=True)
        return summary
    except Exception as error:  # noqa: BLE001 - the v3 tiles are published either way
        log(json.dumps({'event': 'atlas_archive_failed', 'page': address.id, 'error': str(error)[-500:]}),
            flush=True)
        return None
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def archive_page(args, log=print):
    """Publish one finished page's v4 parts and index from its published v3 tiles, without a build.

    The page must be complete in the ledger and have its plan published. Parts go wherever hf_store
    writes (the newest shard). The ledger is not changed. Returns 0 when the index was published."""
    address = parse_page(args.page)
    dataset = reader(args.repo)
    entry = (read_json(dataset, LEDGER) or {}).get('pages', {}).get(address.id)
    if not entry or entry.get('state') != 'complete':
        log(json.dumps({'event': 'atlas_archive_refused', 'page': address.id,
                        'reason': f"ledger state is {(entry or {}).get('state')!r}, not 'complete'"}), flush=True)
        return 2
    plan = read_json(dataset, f'{page_root(address)}/plan.json')
    if not plan or not plan.get('tiles'):
        log(json.dumps({'event': 'atlas_archive_refused', 'page': address.id, 'reason': 'no published plan'}),
            flush=True)
        return 2
    work = Path(args.work).resolve()
    try:
        summary = write_page_archive(address, plan, dataset=dataset, repo=args.repo, scratch=work / 'scratch',
                                     python=sys.executable, log=log)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return 0 if summary else 1


# --------------------------------------------------------------------------
# Run: pages until the time budget is spent


def stop_session(child, grace):
    """End a child that leads its own session: SIGTERM, then SIGKILL after `grace` seconds."""
    if child.poll() is not None:
        return
    os.killpg(child.pid, signal.SIGTERM)
    try:
        child.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        os.killpg(child.pid, signal.SIGKILL)
        child.wait()


def run_generator(control, scratch, args, deadline, log=print, lane='lq', extra=()):
    """The regional supervisor on one page until its lane finishes or the deadline passes. The supervisor has its own
    session, so a SIGTERM to this process (atlas_host.sh, launchd, systemd) is passed on: no orphaned workers."""
    env = dict(os.environ, PYTHONPATH=str(ROOT / 'scripts'))
    env.setdefault('HF_TOKEN', 'proxy-injected')
    command = [sys.executable, '-u', str(ROOT / 'scripts' / 'regional_supervisor.py'),
               '--control', str(control), '--frame', str(Path(control) / 'frame.json'),
               '--scratch', str(scratch), '--lane', lane, '--workers', str(args.workers),
               '--index-dir', str(Path(control) / 'indexes'), '--hf-python', str(args.hf_python or sys.executable),
               '--cache-cap', args.cache_cap, '--footprint-cap', args.footprint_cap or footprint_for(args, extra),
               '--min-free', args.min_free,
               '--tile-cap', args.tile_cap, '--batch-tiles', str(args.batch_tiles), '--min-memory', '1GiB', *extra]
    logs = Path(control) / 'logs'
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / 'atlas-run.log').open('a') as out:
        child = subprocess.Popen(command, env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        previous = signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
        try:
            while child.poll() is None:
                if time.time() >= deadline:
                    log(json.dumps({'event': 'atlas_budget_spent', 'action': 'stopping workers after their tile'}),
                        flush=True)
                    stop_session(child, args.stop_grace)
                    break
                time.sleep(10)
        finally:
            stop_session(child, 45)  # atlas_host.sh kills what is left after 60 s
            signal.signal(signal.SIGTERM, previous)
    return child.returncode


def run(args, log=print):
    started = time.time()
    deadline = started + args.budget_minutes * 60
    seeds = load_seeds(args.seeds)
    dataset = reader(args.repo)
    work = Path(args.work).resolve()
    scratch = work / 'scratch'
    cache = work / 'terrain-sample-cache'
    ledger = read_json(dataset, LEDGER) or {'schema': LEDGER_SCHEMA, 'pages': {}}
    breadth = read_json(dataset, BREADTH_LEDGER)
    python = args.hf_python or sys.executable
    layout = atlas_layout()  # v3 unless EARTHCRAFT_ATLAS_LAYOUT=v4; a bad value stops the run before any page
    pages_seen = 0
    progress = {}  # page id -> open-stage counts after the last round that paused on it
    while time.time() < deadline - args.min_page_minutes * 60 and pages_seen < args.max_pages:
        address = next_pages(ledger, seeds, 1, breadth)[0]
        pages_seen += 1
        control = work / 'pages' / address.id.replace('/', '-')
        seed = next(((lon, lat) for _, lon, lat in seeds if atlas.address_for(lon, lat) == address), None)
        plan, skip = prepare_page(address, control, cache, dataset=dataset, repo=args.repo, scratch=scratch,
                                  python=python, seed=seed, log=log)
        if skip is not None:
            record_page(ledger, address, skip)
            save_ledger(ledger, repo=args.repo, scratch=scratch, python=python)
            log(json.dumps({'event': 'atlas_page_skipped', 'page': address.id, **skip}), flush=True)
            continue
        # A page with full-quality tiles is rebuilt at full quality: an LQ pass would replace them. Decided by
        # detail.json alone: a resumed rebuild finds the ledger 'active', not 'complete'.
        detailed = (read_json(dataset, f'{page_root(address)}/{DETAIL}') or {}).get('state') in ('active', 'complete')
        record_page(ledger, address, {'state': 'active', 'tiles': len(plan['tiles'])})
        restore_journal(address, control, plan, dataset=dataset, log=log)
        if detailed:  # without the survey catalog every tile comes out basic and is still recorded as detail
            survey_hook(plan, control, address, log)
        code = (run_generator(control, scratch, args, deadline, log=log, lane='base', extra=DETAIL_EXTRA)
                if detailed else run_generator(control, scratch, args, deadline, log=log))
        states = open_stages(control)
        unfinished = sum(n for state, n in states.items() if state not in ('complete', 'failed', 'blocked'))
        foreign = foreign_evidence(control, page_root(address))
        if states and unfinished == 0 and foreign:
            record_page(ledger, address, {'state': 'active', 'tiles': len(plan['tiles']), 'stages': states,
                                          'foreign_evidence_stages': foreign})
            save_ledger(ledger, repo=args.repo, scratch=scratch, python=python)
            log(json.dumps({'event': 'atlas_page_suspect', 'page': address.id, 'foreign_evidence_stages': foreign,
                            'action': 'left active; stages were completed by evidence outside the page'}), flush=True)
            break
        if states and unfinished == 0:
            failed = states.get('failed', 0)
            entry = {'state': 'complete', 'tiles': len(plan['tiles']), 'failed_stages': failed,
                     'water': plan.get('water'), 'terrain': plan.get('terrain'),
                     **{key: plan.get(key) for key in PAGE_LAYERS}}
            if layout == 'v4':
                archive = write_page_archive(address, plan, dataset=dataset, repo=args.repo, scratch=scratch,
                                             python=python, log=log)
                if archive:
                    entry['archive'] = {key: archive[key] for key in ('path', 'sha256', 'tiles', 'bytes', 'parts')
                                        if key in archive}
            record_page(ledger, address, entry)
            if detailed:
                publish_detail(address, {'state': 'complete', 'plan_sha256': plan_sha(plan), 'tiles': len(plan['tiles']),
                                         'stages': detail_stages(control)}, repo=args.repo, scratch=scratch,
                               python=python)
            log(json.dumps({'event': 'atlas_page_complete', 'page': address.id, 'failed_stages': failed,
                            'detail': detailed}), flush=True)
            save_ledger(ledger, repo=args.repo, scratch=scratch, python=python)
            shutil.rmtree(control, ignore_errors=True)
            continue
        record_page(ledger, address, {'state': 'active', 'tiles': len(plan['tiles']), 'stages': states})
        save_ledger(ledger, repo=args.repo, scratch=scratch, python=python)
        log(json.dumps({'event': 'atlas_page_paused', 'page': address.id, 'supervisor_exit': code,
                        'stages': states}), flush=True)
        # The supervisor stops whenever its lane runs dry, not only at the budget: keep going on this
        # page while it moves, and stop only when a round changes nothing or the budget is nearly spent.
        if states and states != progress.get(address.id) and time.time() < deadline - args.min_page_minutes * 60:
            progress[address.id] = states
            continue
        save_journal(address, control, repo=args.repo, scratch=scratch, python=python, log=log)
        break
    log(json.dumps({'event': 'atlas_run_done', 'pages': pages_seen,
                    'minutes': round((time.time() - started) / 60, 1)}), flush=True)
    return 0


# --------------------------------------------------------------------------
# Detail: finished pages again at full quality where USGS 3DEP LiDAR covers them

DETAIL_VERSION = 'detail-v3'  # 3DEP surfaces, points and trees; NAIP roofs and ground; facades from street photos; filled steps
DETAIL = 'detail.json'        # beside plan.json: {version, plan_sha256, state, ...}; the ledger is the base lane's
DETAIL_FLAGS = ('--trees', '--facades', '--street-photos', '--ground')
DETAIL_EXTRA = (*DETAIL_FLAGS, '--tile-cap', '2GiB')  # a LiDAR tile peaks near 1 GiB of scratch


def publish_detail(address, record, *, repo, scratch, python):
    """Publish the page's detail record ({version, updated_utc} added) beside its plan."""
    staging = Path(scratch) / 'detail-record'
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    record = {'version': DETAIL_VERSION, 'updated_utc': utc_now(), **record}
    (staging / DETAIL).write_text(json.dumps(record, indent=1, sort_keys=True))
    publish(staging, page_root(address), repo=repo, scratch=Path(scratch) / 'hf', python=python)
    shutil.rmtree(staging, ignore_errors=True)


def plan_sha(plan):
    return _sha256(json.dumps(plan, sort_keys=True).encode())


def detail_due(entry, record, plan_sha256):
    """A page whose base build is current and whose detail is missing or made from another plan."""
    if entry.get('state') != 'complete' or not done(entry):
        return False  # the base lane rebuilds it first; detail made now would be overwritten
    return (not record or record.get('state') not in ('complete', 'no-lidar') or record.get('version') != DETAIL_VERSION
            or record.get('plan_sha256') != plan_sha256)


def detail_pages(ledger, dataset):
    """Finished pages in ledger order, most recently finished first, with their published detail record."""
    pages = sorted(((pid, e) for pid, e in ledger.get('pages', {}).items() if e.get('state') == 'complete'),
                   key=lambda item: str(item[1].get('updated_utc')), reverse=True)
    for pid, entry in pages:
        address = parse_page(pid)
        yield address, entry, read_json(dataset, f'{page_root(address)}/{DETAIL}')


def detail(args, log=print):
    """Upgrade finished pages to full quality until the budget is spent. Never writes the ledger."""
    started = time.time()
    deadline = started + args.budget_minutes * 60
    dataset = reader(args.repo)
    work = Path(args.work).resolve()
    scratch, cache = work / 'scratch', work / 'terrain-sample-cache'
    python = args.hf_python or sys.executable
    ledger = read_json(dataset, LEDGER) or {'pages': {}}
    pages = [parse_page(p) for p in args.page] if args.page else None
    visited = 0
    for address, entry, record in detail_pages(ledger, dataset):
        if time.time() >= deadline - args.min_page_minutes * 60 or visited >= args.max_pages:
            break
        if pages is not None and address not in pages:
            continue
        control = work / 'detail' / address.id.replace('/', '-')
        plan, skip = prepare_page(address, control, cache, dataset=dataset, repo=args.repo, scratch=scratch,
                                  python=python, log=log)
        if skip is not None or not detail_due(entry, record, plan_sha(plan)):
            continue
        visited += 1
        result = {'version': DETAIL_VERSION, 'plan_sha256': plan_sha(plan), 'updated_utc': utc_now()}
        summary = survey_hook(plan, control, address, log)
        if not summary or not summary.get('surveys'):
            result['state'] = 'no-lidar'
        else:
            # Recorded before the first tile is replaced, so a base-lane rebuild of this page keeps full quality.
            publish_detail(address, {'state': 'active', 'plan_sha256': plan_sha(plan)}, repo=args.repo,
                           scratch=scratch, python=python)
            # A finished page keeps no journal: the base lane rebuilds each tile's LQ (~4 s) with its
            # appearance in one job, and keeps the LQ under lq/ as the baseline.
            restore_journal(address, control, plan, dataset=dataset, log=log)
            code = run_generator(control, scratch, args, deadline, log=log, lane='base', extra=DETAIL_FLAGS)
            states = detail_stages(control)
            open_ = sum(n for state, n in states.items() if state not in ('complete', 'failed', 'blocked'))
            if open_:
                log(json.dumps({'event': 'atlas_detail_paused', 'page': address.id, 'supervisor_exit': code,
                                'stages': states}), flush=True)
                break
            result.update(state='complete', tiles=len(plan['tiles']), stages=states,
                          lidar_tiles=summary.get('lidar_candidate_tiles'))
        publish_detail(address, result, repo=args.repo, scratch=scratch, python=python)
        log(json.dumps({'event': 'atlas_detail_done', 'page': address.id, 'state': result['state']}), flush=True)
        shutil.rmtree(control, ignore_errors=True)
    log(json.dumps({'event': 'atlas_detail_run_done', 'pages': visited,
                    'minutes': round((time.time() - started) / 60, 1)}), flush=True)
    return 0


def full_tiles(args, log=print):
    """Chosen tiles of a planned page at full quality (the detail lane's generator, limited to those tiles).

    For pages the runner has not reached, such as one a visitor planned. Publishes nothing where no LiDAR
    survey reaches the page. Never writes the ledger or detail.json: the page's other tiles stay as they are."""
    address = parse_page(args.page)
    tiles = sorted({t.strip() for t in args.tiles.split(',') if t.strip()})
    dataset = reader(args.repo)
    work = Path(args.work).resolve()
    scratch, control = work / 'scratch', work / 'control'
    plan, skip = prepare_page(address, control, work / 'terrain-sample-cache', dataset=dataset, repo=args.repo,
                              scratch=scratch, python=sys.executable, log=log)
    if skip is not None:
        log(json.dumps({'event': 'atlas_full_skipped', 'page': address.id, **skip}), flush=True)
        return 0
    unknown = sorted(set(tiles) - {tile['id'] for tile in plan['tiles']})
    if unknown:
        raise SystemExit(f'Not tiles of {address.id}: {", ".join(unknown)}')
    summary = survey_hook(plan, control, address, log)
    if not summary or not summary.get('surveys'):
        log(json.dumps({'event': 'atlas_full_no_lidar', 'page': address.id}), flush=True)
        return 0
    # The public, cleaned world templates (the browser lane's); the generator reads control/templates.
    if not (control / 'templates' / 'manifest.json').exists():
        import clean_templates
        clean_templates.fetch(control / 'templates')
    env = dict(os.environ, PYTHONPATH=str(ROOT / 'scripts'))
    if not env.get('EARTHCRAFT_CLIENT_JAR'):
        env.setdefault('EARTHCRAFT_TEXTURE_PALETTE', str(ROOT / 'dashboard/py/texture-palette.json'))
    command = [sys.executable, '-u', str(ROOT / 'scripts' / 'regional_generate.py'),
               '--control', str(control), '--frame', str(control / 'frame.json'), '--scratch', str(scratch),
               '--lane', 'base', '--hf-python', sys.executable, '--tiles', ','.join(tiles), '--index-dir', str(control / 'indexes'),
               '--cache-cap', args.cache_cap, '--footprint-cap', args.footprint_cap, '--min-free', args.min_free,
               '--tile-cap', args.tile_cap, '--batch-tiles', str(min(len(tiles), 6)), '--no-wait', '--nice', '0',
               *DETAIL_FLAGS]
    code = subprocess.call(command, env=env)
    states = detail_stages(control) if (control / 'jobs.sqlite').exists() else {}
    log(json.dumps({'event': 'atlas_full_done', 'page': address.id, 'tiles': len(tiles), 'exit': code,
                    'appearance': states}), flush=True)
    return 0 if code == 0 and states.get('complete', 0) == len(tiles) else 1


def breadth_done(entry):
    """A breadth record that needs no more work: sea, empty or deferred, or every tile built with the current layers.
    A page whose last passes built nothing and failed on its own tiles counts too, until a layer version changes."""
    if entry.get('state') == 'complete' or entry.get('stuck', 0) >= BREADTH_STUCK:
        return not stale_parts(entry)
    return entry.get('state') in ('empty', 'sea', 'deferred')


def parse_share(text):
    """'i/N': the pages whose id hashes to i mod N, so builders that share nothing never pick the same page."""
    index, count = (int(part) for part in str(text).split('/'))
    if not 0 <= index < count:
        raise ValueError('A share is i/N with 0 <= i < N')
    return index, count


def in_share(page, share):
    return zlib.crc32(page.encode()) % share[1] == share[0]


def breadth_pick(args, log=print):
    """Pages for breadth jobs, in the runner's order: past its working front (--skip pages it has not finished), in
    this builder's --share, neither done on the ledger nor built by an earlier breadth job. Pages an earlier job left
    partly built come first, so every page gets finished. Prints a JSON list of page ids."""
    dataset = reader(args.repo)
    ledger = (read_json(dataset, LEDGER) or {}).get('pages', {})
    breadth = (read_json(dataset, BREADTH_LEDGER) or {}).get('pages', {})
    order = (a.id for a in work_order({'pages': ledger}, load_seeds(args.seeds)))
    front = set(itertools.islice(order, args.skip))
    started = [pid for pid, entry in breadth.items() if entry.get('state') == 'partial' and pid not in front
               and not breadth_done(entry) and not done(ledger.get(pid, {})) and in_share(pid, args.share)]
    fresh = (pid for pid in order if pid not in breadth and in_share(pid, args.share))
    stale = (pid for pid, entry in breadth.items() if entry.get('state') != 'partial' and not breadth_done(entry)
             and pid not in front and not done(ledger.get(pid, {})) and in_share(pid, args.share))
    print(json.dumps(list(itertools.islice(itertools.chain(sorted(started), fresh, stale), args.pages))))
    return 0


def front_silence(hub, now=None, limit=FRONT_SILENCE):
    """Seconds since the atlas runner last published tiles, counted up to `limit`."""
    now = time.time() if now is None else now
    for number in range(50):
        raw = hub.get(f'https://huggingface.co/api/datasets/{hub.repos[0]}/commits/main?limit=100&p={number}')
        commits = json.loads(raw or b'[]')
        for commit in commits:
            age = now - datetime.fromisoformat(commit['date'].replace('Z', '+00:00')).timestamp()
            if age >= limit:
                return limit
            if commit['title'].startswith(f'Generate {ATLAS_ROOT}/'):
                return age
        if not commits:
            return limit
    return 0  # too busy a shard to tell: leave the front alone


def lane(args, log=print):
    """'front' when nobody has built the front for FRONT_SILENCE, else 'past'. Unreadable history means 'past':
    pages past the front are always safe to build."""
    import browser_build
    try:
        print('front' if front_silence(browser_build.HubReader()) >= FRONT_SILENCE else 'past')
    except Exception as error:  # noqa: BLE001 - any doubt has the same safe answer
        print(f'lane: {error}', file=sys.stderr)
        print('past')
    return 0


def write_record(path, record):
    """Write a breadth record, creating its folder first."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, sort_keys=True))


def patiently(fn, what, *, tries=3, wait=60, sleep=time.sleep, log=print):
    """fn(), tried again after a growing wait: planning reads half a dozen public servers, and each has bad minutes."""
    for attempt in range(tries):
        try:
            return fn()
        except Exception as error:  # noqa: BLE001 - the last one is raised
            if attempt == tries - 1:
                raise
            log(json.dumps({'event': 'atlas_retry', 'what': what, 'attempt': attempt + 1, 'error': str(error)[-300:]}),
                flush=True)
            sleep(wait * 3 ** attempt)


def breadth_page(args, log=print):
    """Plan one page and build every tile with the visitors' generator (LQ), BREADTH_CHUNK tiles a commit, until the budget
    is spent. Never replaces a full-quality tile. Publishes breadth.json beside the plan and writes it to --record.

    Tiles already published are skipped, so a page is finished over as many passes as it takes. A failed tile or commit
    leaves the page 'partial' for the next pass; only a pass that achieved nothing exits nonzero."""
    import contribution_build
    deadline = time.time() + args.budget_minutes * 60 - BREADTH_RESERVE
    address = parse_page(args.page)
    dataset = reader(args.repo)
    work = Path(args.work).resolve()
    scratch = work / 'scratch'
    plan, skip = patiently(lambda: prepare_page(
        address, work / 'control', work / 'terrain-sample-cache', dataset=dataset, repo=args.repo, scratch=scratch,
        python=sys.executable, log=log), 'plan', log=log)
    record = {'page': address.id, 'updated_utc': utc_now(), **versions()}
    counts = {'built': 0, 'skipped': 0, 'failed': 0}
    if skip is not None:
        record.update({key: value for key, value in skip.items() if key in ('state', 'reason')})
    else:
        ids = [tile['id'] for tile in plan['tiles']]
        blameless = lost = 0
        for start in range(0, len(ids), BREADTH_CHUNK):
            if time.time() >= deadline or lost >= 3:
                break
            chunk = ids[start:start + BREADTH_CHUNK]
            try:
                summary = contribution_build.build(address.id, chunk, work / 'contribution', repo=args.repo,
                                                   revision='breadth', log=log, deadline=deadline)
                lost = 0
            except Exception as error:  # noqa: BLE001 - one commit the Hub refused is not the page
                lost += 1
                summary = {'built': 0, 'skipped': 0, 'failed': len(chunk), 'transient': len(chunk)}
                log(json.dumps({'event': 'atlas_breadth_commit_lost', 'page': address.id, 'tiles': len(chunk),
                                'error': str(error)[-600:]}), flush=True)
            for key in counts:
                counts[key] += summary[key]
            blameless += summary.get('transient', 0)
        finished = counts['built'] + counts['skipped'] == len(ids)
        before = read_json(dataset, f'{page_root(address)}/{BREADTH}') or {}
        stuck = before.get('stuck', 0) if not stale_parts(before) else 0
        if counts['built'] or finished:
            stuck = 0
        elif counts['failed'] > blameless:
            stuck += 1
        record.update(state='complete' if finished else 'partial', tiles=len(ids), plan_sha256=plan_sha(plan),
                      stuck=stuck, **counts)
    if args.record:  # before publishing it, so the index still learns of the page if that fails
        write_record(Path(args.record), record)
    staging = scratch / 'breadth-record'
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    if skip is not None:
        (staging / PAGE_SKIP).write_text(json.dumps({'page': address.id, **skip, 'updated_utc': utc_now()}, sort_keys=True))
    (staging / BREADTH).write_text(json.dumps(record, indent=1, sort_keys=True))
    publish(staging, page_root(address), repo=args.repo, scratch=scratch / 'hf', python=sys.executable)
    log(json.dumps({'event': 'atlas_breadth_page', **record}), flush=True)
    return 1 if counts['failed'] and not counts['built'] + counts['skipped'] else 0


def breadth_index(args, log=print):
    """Merge breadth records (--records DIR, one JSON each) into the breadth ledger the map reads."""
    dataset = reader(args.repo)
    ledger = read_json(dataset, BREADTH_LEDGER) or {'schema': 'earthcraft-atlas-breadth-v1', 'pages': {}}
    added = 0
    for path in sorted(Path(args.records).rglob('*.json')):
        record = json.loads(path.read_text())
        parse_page(record['page'])
        pages = ledger.setdefault('pages', {})
        pages[record['page']] = with_first_built({k: v for k, v in record.items() if k != 'page'},
                                                 pages.get(record['page'], {}))
        added += 1
    if added:
        ledger['updated_utc'] = utc_now()
        staging = Path(args.work) / 'breadth-ledger'
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        (staging / Path(BREADTH_LEDGER).name).write_text(json.dumps(ledger, indent=1, sort_keys=True))
        publish(staging, str(Path(BREADTH_LEDGER).parent), repo=args.repo, scratch=Path(args.work) / 'hf',
                python=sys.executable)
    log(json.dumps({'event': 'atlas_breadth_index', 'records': added, 'pages': len(ledger['pages'])}), flush=True)
    return 0


def detail_stages(control):
    """{state: count} of the page's appearance stage (stage 2)."""
    with closing(sqlite3.connect(f'file:{Path(control) / "jobs.sqlite"}?mode=ro', uri=True)) as db:
        return dict(db.execute('SELECT state, count(*) FROM jobs WHERE stage = 2 GROUP BY state'))


WORKER_BATCH_HF = 2 * 2**30     # regional_generate's per-worker batch_cap + hf_cap defaults (1 GiB each)
CONTROL_ALLOWANCE = 512 * 2**20  # regional_generate.CONTROL_ALLOWANCE


def effective_tile_cap(args, extra=()):
    """The per-tile scratch the supervisor receives: a lane's --tile-cap in extra overrides the run's (last one wins)."""
    cap = args.tile_cap
    for flag, value in zip(extra, extra[1:]):
        if flag == '--tile-cap':
            cap = value
    return cap


def footprint_for(args, extra=()):
    """The footprint cap regional_generate.Worker.budget needs for these caps and workers, lane extras included."""
    from hf_store import parse_size
    tile = parse_size(effective_tile_cap(args, extra))
    need = parse_size(args.cache_cap) + args.workers * (tile + WORKER_BATCH_HF) + CONTROL_ALLOWANCE
    return f'{math.ceil(need / 2**30)}GiB'


def default_workers():
    return max(1, min(6, os.cpu_count() or 1))


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--repo', default='EricSpencer00/earthcraft')
    parser.add_argument('--seeds', type=Path, default=SEEDS)
    sub = parser.add_subparsers(dest='command', required=True)
    page = sub.add_parser('page', help='the atlas page at a point, with its placement')
    page.add_argument('--lonlat', nargs=2, type=float, required=True)
    nxt = sub.add_parser('next', help='the next pages the ledger has not finished')
    nxt.add_argument('--count', type=int, default=5)
    sub.add_parser('versions', help='the current version of each page part, as JSON (dashboard/atlas-versions.json)')
    plan = sub.add_parser('plan', help='plan one page into a local folder (no upload)')
    plan.add_argument('--page', required=True)
    plan.add_argument('--out', type=Path, required=True)
    plan.add_argument('--cache', type=Path, default=ROOT / 'runs/scratch/atlas/terrain-sample-cache')
    prep = sub.add_parser('prepare', help='plan and index one page and publish them, for visitors who build its tiles')
    prep.add_argument('--page', required=True)
    prep.add_argument('--work', type=Path, default=ROOT / 'runs/scratch/atlas-prepare')
    prep.add_argument('--lonlat', nargs=2, type=float, help='the point a visitor asked for (orders the tiles)')
    prep.add_argument('--dry-run', type=Path, metavar='OUT',
                      help='plan and index into OUT/control without reading the ledger or publishing')
    prep.add_argument('--point-surveys', action='store_true',
                      help='with --dry-run: also write point-surveys/catalog.json and coverage.json into OUT/control '
                           '(control plane only; the publishing path never runs it)')
    deep = sub.add_parser('detail', help='rebuild finished pages at full quality where 3DEP LiDAR covers them')
    deep.add_argument('--page', action='append', help='only this page (repeatable)')
    pick = sub.add_parser('breadth-pick', help="pages for breadth jobs, past the runner's working front")
    pick.add_argument('--skip', type=int, default=30, help='unfinished pages left to the runner (default 30)')
    pick.add_argument('--pages', type=int, default=20)
    pick.add_argument('--share', type=parse_share, default=(0, 1), metavar='i/N',
                      help="this builder's share of the pages (docs/HOSTS.md lists who has which)")
    sub.add_parser('lane', help="'front' if the atlas runner has gone silent, else 'past'")
    wide = sub.add_parser('breadth', help='plan one page and build all its tiles (LQ) off the runner')
    wide.add_argument('--page', required=True)
    wide.add_argument('--work', type=Path, default=ROOT / 'runs/scratch/atlas-breadth')
    wide.add_argument('--budget-minutes', type=float, default=320)
    wide.add_argument('--record', type=Path, default=None, help='also write the page record here')
    index = sub.add_parser('breadth-index', help='merge breadth records into the breadth ledger')
    index.add_argument('--records', type=Path, required=True)
    index.add_argument('--work', type=Path, default=ROOT / 'runs/scratch/atlas-breadth-index')
    arch = sub.add_parser('archive', help="publish one finished page's v4 parts and index (no build)")
    arch.add_argument('--page', required=True)
    arch.add_argument('--work', type=Path, default=ROOT / 'runs/scratch/atlas-archive')
    full = sub.add_parser('full', help="rebuild chosen tiles of a planned page at full quality (LiDAR, NAIP)")
    full.add_argument('--page', required=True)
    full.add_argument('--tiles', required=True, help='comma-separated tile ids on that page')
    full.add_argument('--work', type=Path, default=ROOT / 'runs/scratch/atlas-full')
    full.add_argument('--cache-cap', default='6GiB')
    full.add_argument('--footprint-cap', default='14GiB')
    full.add_argument('--min-free', default='3GiB')
    full.add_argument('--tile-cap', default='4GiB')
    run_parser = sub.add_parser('run', help='build pages until the time budget is spent')
    for go in (run_parser, deep):
        go.add_argument('--work', type=Path, default=ROOT / 'runs/scratch/atlas')
        go.add_argument('--budget-minutes', type=float, default=50)
        go.add_argument('--min-page-minutes', type=float, default=10,
                        help='do not start another page with less time than this left')
        go.add_argument('--max-pages', type=int, default=50, help='pages visited per run, skipped pages included')
        go.add_argument('--workers', type=int, default=default_workers(),
                        help='tile workers (default: one per CPU, at most 6)')
        go.add_argument('--hf-python', type=Path, default=None)
        go.add_argument('--cache-cap', default='6GiB')
        go.add_argument('--footprint-cap', default=None,
                        help='scratch footprint (default: exactly what the caps need for --workers)')
        go.add_argument('--min-free', default='8GiB')
        go.add_argument('--tile-cap', default='1GiB', help='scratch per tile in flight (an atlas tile is ~1 MB)')
        go.add_argument('--batch-tiles', type=int, default=24,
                        help='tiles per Hugging Face commit: commits, not tile builds, were the bottleneck')
        go.add_argument('--stop-grace', type=float, default=600, help='seconds workers get to finish a tile and commit')
    deep.set_defaults(tile_cap='2GiB')  # a LiDAR tile peaks near 1 GiB of scratch
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == 'versions':
        print(json.dumps(versions(), indent=1, sort_keys=True))
        return 0
    if args.command == 'page':
        address = atlas.address_for(*args.lonlat)
        manifest = atlas.page_manifest(address)
        print(json.dumps({'page': address.id, 'root': page_root(address), 'save_offset_blocks': save_offset(address),
                          'geographic_bounds': manifest['geographic_bounds'],
                          'envelope': manifest['generation']['envelope']}, indent=1))
        return 0
    if args.command == 'next':
        dataset = reader(args.repo)
        ledger = read_json(dataset, LEDGER) or {'pages': {}}
        for address in next_pages(ledger, load_seeds(args.seeds), args.count, read_json(dataset, BREADTH_LEDGER)):
            print(address.id)
        return 0
    if args.command == 'plan':
        address = parse_page(args.page)
        plan, skip = plan_page(address, args.cache)
        args.out.mkdir(parents=True, exist_ok=True)
        if skip is not None:
            print(json.dumps({'page': address.id, **skip}))
            return 0
        (args.out / 'plan.json').write_text(json.dumps(plan, indent=1))
        (args.out / 'frame.json').write_text(json.dumps(plan['frame']))
        print(json.dumps({'page': address.id, 'tiles': len(plan['tiles']),
                          'vertical_offset_m': plan['frame']['vertical_offset_m'],
                          'terrain': plan['atlas']['terrain_sample']}))
        return 0
    if args.command == 'prepare':
        return prepare(args)
    if args.command == 'detail':
        return detail(args)
    if args.command == 'full':
        return full_tiles(args)
    if args.command == 'archive':
        return archive_page(args)
    if args.command == 'breadth-pick':
        return breadth_pick(args)
    if args.command == 'lane':
        return lane(args)
    if args.command == 'breadth':
        return breadth_page(args)
    if args.command == 'breadth-index':
        return breadth_index(args)
    return run(args)


def survey_hook(plan, control, address, log=print):
    """Point-survey catalog and LiDAR coverage for an atlas page, in its control dir (never published)."""
    import regional_point_catalog  # lazy: it needs laspy, which the publishing path does not
    summary = regional_point_catalog.survey_control(plan, control, atlas.page_geographic_bounds(address))
    log(json.dumps({'event': 'atlas_point_surveys', 'page': address.id,
                    **(summary or {'skipped': 'no listed state reaches this page'})}), flush=True)
    return summary


def prepare(args, log=print):
    """Publish one page's plan and way index (or skip.json) so visitors' browsers can build its tiles.

    The runner reuses a published plan and index when it reaches the page, exactly as it reuses its own."""
    address = parse_page(args.page)
    root = page_root(address)
    seed = tuple(args.lonlat) if args.lonlat else None
    if args.dry_run:
        control = Path(args.dry_run) / 'control'
        started = time.time()
        plan, skip = plan_page(address, Path(args.dry_run) / 'terrain-sample-cache', seed=seed)
        if skip is not None:
            print(json.dumps({'page': address.id, **skip}))
            return 0
        (control / 'indexes').mkdir(parents=True, exist_ok=True)
        (control / 'plan.json').write_text(json.dumps(plan, sort_keys=True))
        planned = time.time() - started
        import overture_ways
        receipt = overture_ways.build_index(way_window(plan), control / 'indexes' / f'{WAY_INDEX}.sqlite',
                                            plan['frame']['crs'], log=log)
        for layer in PAGE_LAYERS.values():
            (control / 'indexes' / layer.NAME).write_bytes(layer.build(plan))
        print(json.dumps({'page': address.id, 'tiles': len(plan['tiles']), 'first_tile': plan['tiles'][0]['id'],
                          'ways': receipt['metadata']['ways'], 'plan_seconds': round(planned, 1),
                          'index_seconds': round(time.time() - started - planned, 1)}))
        if args.point_surveys:
            survey_hook(plan, control, address, log)
        return 0
    dataset = reader(args.repo)
    entry = (read_json(dataset, LEDGER) or {}).get('pages', {}).get(address.id)
    if entry is not None and done(entry):
        log(json.dumps({'event': 'atlas_page_known', 'page': address.id, 'state': entry.get('state')}), flush=True)
        return 0
    for known in ('plan.json', PAGE_SKIP):
        if dataset.info([f'{root}/{known}']):
            if known == PAGE_SKIP and not done(read_json(dataset, f'{root}/{known}') or {}):
                continue
            # A plan from before the current layers is upgraded below, so the visitor's page gets them.
            if known == 'plan.json' and stale_parts(read_json(dataset, f'{root}/{known}') or {}):
                continue
            log(json.dumps({'event': 'atlas_page_known', 'page': address.id, 'file': known}), flush=True)
            return 0
    work = Path(args.work).resolve()
    scratch = work / 'scratch'
    plan, skip = prepare_page(address, work / 'control', work / 'terrain-sample-cache', dataset=dataset,
                              repo=args.repo, scratch=scratch, python=sys.executable, seed=seed, log=log)
    if skip is not None:
        staging = scratch / 'page-skip'
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        (staging / PAGE_SKIP).write_text(json.dumps({'page': address.id, **skip, 'updated_utc': utc_now()},
                                                    sort_keys=True))
        publish(staging, root, repo=args.repo, scratch=scratch / 'hf', python=sys.executable)
        shutil.rmtree(staging, ignore_errors=True)
        log(json.dumps({'event': 'atlas_page_skipped', 'page': address.id, **skip}), flush=True)
    shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
