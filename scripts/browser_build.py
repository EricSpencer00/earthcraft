"""Plan an atlas page and build one of its tiles inside a browser (Pyodide), or natively for comparison.

The site's tile worker (dashboard/tile-worker.mjs) runs this module under Pyodide. It uses the same
code the runner uses (atlas_page.plan_page, regional_generate.make_source, metric_world.build,
verify_metric_world.verify, regional_tiles.package_tile), so a tile built in a browser can be
checked by rebuilding it natively and comparing chunks. Network reads go through install_fetch:
the browser passes a synchronous fetch, and nothing here holds a token or writes to the dataset.

  python scripts/browser_build.py plan --page ec1/b0940/c0817 --cache DIR --out plan.json
  python scripts/browser_build.py build --page ec1/b0940/c0817 --tile 3_5 --work DIR --cache DIR
  python scripts/browser_build.py published --page ec1/b0940/c0817 --tile 3_5 --out DIR
  python scripts/browser_build.py chunks REGION.mcp ...
  python scripts/browser_build.py palette --out palette.json   (needs EARTHCRAFT_CLIENT_JAR)
  python scripts/browser_build.py bundle --out site/py/earthcraft-py.zip

Only pages the runner has planned are built: Pyodide's PROJ rounds a page plan's areas differently
in the last digit, so a plan made in a browser would never match the runner's plan_sha256.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import time
import types
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))


def digest(value):
    """tile_jobs.digest: the sha256 the runner records as plan_sha256."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


class _Response(io.BytesIO):
    def __init__(self, status, headers, body):
        super().__init__(body)
        self.status, self.headers = status, headers

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def install_fetch(fetch_sync):
    """Route urllib.request.urlopen through fetch_sync(url) -> [status, {header: value}, bytes].

    Pyodide has no sockets. Only plain GETs of public URLs are made by the code this module runs
    (Terrarium and WorldCover tiles), so a synchronous fetch is all that is needed."""
    import urllib.error
    import urllib.request

    def urlopen(url, timeout=None, **_):
        target = url.full_url if hasattr(url, 'full_url') else str(url)
        status, headers, body = fetch_sync(target)
        status, headers = int(status), {str(k): str(v) for k, v in dict(headers).items()}
        body = bytes(body) if body is not None else b''
        if status >= 400:
            raise urllib.error.HTTPError(target, status, f'HTTP {status}', headers, io.BytesIO(body))
        return _Response(status, _Headers(headers), body)
    urllib.request.urlopen = urlopen


class _Headers(dict):
    def get(self, key, default=None):
        lowered = {k.lower(): v for k, v in self.items()}
        return lowered.get(key.lower(), default)


HUB = 'https://huggingface.co'
BASE_REPO = 'EricSpencer00/earthcraft'
WAY_INDEX = 'overture-ways'
TILE_FILES = ('tile.json', 'earthcraft.json', 'receipts/sources.json', 'receipts/geometry.json')


TRANSIENT = {408, 425, 429, 500, 502, 503, 504}


def transient(error):
    """True for a failure that is not the tile's own: a busy or failing server, a dropped connection, a timeout, or
    this machine's full disk."""
    import errno
    import http.client
    import urllib.error
    if isinstance(error, urllib.error.HTTPError):
        return error.code in TRANSIENT
    if type(error).__name__ in ('NoSpace', 'DiskGuardError', 'CacheCapacityError') or getattr(error, 'errno', None) == errno.ENOSPC:
        return True
    return isinstance(error, (urllib.error.URLError, http.client.HTTPException, ConnectionError, TimeoutError))


def _get(url, *, tries=None, sleep=None):
    """Bytes at a public URL, or None for 401/404 (a missing file or a shard that does not exist).

    Transient failures wait and try again, at least as long as Retry-After asks: about ten minutes in all on
    a runner (the Hub's rate window is five), under a minute in a visitor's browser."""
    import random
    import time
    import urllib.error
    import urllib.request
    browser = sys.platform == 'emscripten'
    tries, cap, sleep = tries or (4 if browser else 8), 15 if browser else 300, sleep or time.sleep
    request = urllib.request.Request(url, headers={'User-Agent': 'earthcraft-browser-build/1'})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return response.read()
        except Exception as error:  # noqa: BLE001 - classified here
            if isinstance(error, urllib.error.HTTPError) and error.code in (401, 404):
                return None
            if not transient(error) or attempt == tries - 1:
                raise
            asked = str((getattr(error, 'headers', None) or {}).get('Retry-After') or '')
            wait = max(3 * 2 ** attempt, int(asked) if asked.isdigit() else 0)
            sleep(min(cap, wait) + random.random() * 3)


class HubReader:
    """Read-only, anonymous view of the dataset and its shards, newest shard first (as readers do)."""

    def __init__(self, repos=None, get=None):
        self.get = get or _get
        self.repos = list(repos) if repos else self.discover()

    def discover(self):
        repos, number = [BASE_REPO], 2
        while number < 1000 and self.get(f'{HUB}/api/datasets/{BASE_REPO}-shard-{number}') is not None:
            repos.append(f'{BASE_REPO}-shard-{number}')
            number += 1
        return repos[::-1]

    def fetch(self, repo, path):
        from urllib.parse import quote
        return self.get(f'{HUB}/datasets/{repo}/resolve/main/{quote(path)}')

    def find(self, path):
        """(repo, bytes) from the newest repo that has path, or (None, None)."""
        for repo in self.repos:
            raw = self.fetch(repo, path)
            if raw is not None:
                return repo, raw
        return None, None

    def read(self, path, limit=None, expected=None):
        """hf_store.DatasetReader.read, as clean_templates.fetch uses it."""
        _, raw = self.find(path)
        if raw is None:
            raise FileNotFoundError(path)
        if limit is not None and len(raw) > limit:
            raise ValueError(f'{path} is larger than {limit} bytes')
        return raw


def _stub_osmium():
    """metric_way_index imports osmium at module level for the OSM extract
    path, which atlas pages never take. Pyodide has no osmium build, so give them an empty module."""
    try:
        import osmium  # noqa: F401
    except ImportError:
        stub = types.ModuleType('osmium')

        class SimpleHandler:
            def __init__(self, *args, **kwargs):
                raise RuntimeError('osmium is not available in this build')
        stub.SimpleHandler = SimpleHandler
        sys.modules['osmium'] = stub


def use_palette(path):
    """Mean texture colours from a JSON file instead of the Minecraft client jar (a browser has no jar).

    Every reader of the palette (material_router's texture, swatch and facade colours) then takes them from it."""
    import material_router
    colours = material_router.read_palette(path)
    material_router._palette = lambda: dict(colours)


def palette():
    """material_router.palette_colors() (every block a build reads the colour of) as JSON-ready lists, read from
    EARTHCRAFT_CLIENT_JAR."""
    from material_router import palette_colors
    return {block: [float(v) for v in value] for block, value in sorted(palette_colors().items())}


class StalePlan(ValueError):
    """The page was planned before the current terrain, water, land cover, trees or colour (atlas_page.versions)."""


def index_names(plan):
    """The page index files a plan's tiles read: the way index, and its land cover, trees and colour when the plan has them."""
    names = [f'{WAY_INDEX}.sqlite', f'{WAY_INDEX}.json']
    if plan.get('cover'):
        import atlas_cover
        names.append(atlas_cover.NAME)
    if plan.get('canopy'):
        import atlas_canopy
        names.append(atlas_canopy.NAME)
    if plan.get('colour'):
        import atlas_colour
        names.append(atlas_colour.NAME)
    return names


def fetch_way_index(hub, page, root, indexes, plan=None):
    """Write the page's way index files into indexes/, each from the newest repo that has it.

    The plan and the index need not share a repo: a plan written later goes to the newest shard, while
    the index stays where it was first published (ec1/b0619/c1928 in Dec 2026: plan on shard-3, index
    on the base dataset). Looking only where the plan was found missed the index."""
    indexes.mkdir(parents=True, exist_ok=True)
    for name in index_names(plan or {}):
        target = indexes / name
        if target.exists():
            continue
        _, data = hub.find(f'{root}/indexes/{name}')
        if data is None:
            raise LookupError(f'{page} has no published way index yet')
        target.write_bytes(data)


CELL = 2  # metres per cell of the live view's grids
MAJOR_ROADS = {'motorway', 'trunk', 'primary', 'secondary', 'tertiary'}
MINOR_ROADS = {'footway', 'path', 'pedestrian', 'cycleway', 'steps', 'track', 'bridleway', 'corridor'}


def road_class(highway):
    """3 a main road, 2 a street, 1 a path: how brightly the live view draws it."""
    return 3 if highway.removesuffix('_link') in MAJOR_ROADS else 1 if highway in MINOR_ROADS else 2


def watcher(send, cell=CELL):
    """metric_world.observe for a browser: each stage as send(name, meta, bytes), on a cell-metre grid.

    ground: int16 top y, int16 water y (-32768 dry), uint8 surface block; roads: uint8 road_class (0 none);
    buildings: int16 roof y (0 none), uint8 wall block; trees: int16 crown top y (0 none), uint8 leaf block;
    chunks: counts only. It only reads what it is given, so a watched build writes the same bytes."""
    import numpy as np
    import metric_world

    def grid(a, reduce):
        n = a.shape[0] // cell
        return reduce(a[:n * cell, :n * cell].reshape(n, cell, n, cell), axis=(1, 3))

    def observe(stage, **v):
        if stage == 'ground':
            ground = v['ground']
            water = v['water'] if v['water'] is not None else np.full(ground.shape, np.nan)
            wet = np.isfinite(water)
            water = np.where(wet, np.floor(np.where(wet, water, 0)), -32768)
            top = grid(ground, np.max).astype(np.int16)
            send('ground', {'size': top.shape[0], 'cell': cell, 'palette': metric_world.PALETTE},
                 top.tobytes() + grid(water, np.max).astype(np.int16).tobytes()
                 + v['surface'][::cell, ::cell][:top.shape[0], :top.shape[0]].astype(np.uint8).tobytes())
        elif stage == 'roads' and v['kinds']:
            classes = np.array([0, *map(road_class, v['kinds'])], np.uint8)
            roads = grid(classes[v['cells']], np.max)
            if roads.any():
                send('roads', {'size': roads.shape[0], 'count': len(np.unique(v['cells'][v['cells'] > 0]))},
                     roads.tobytes())
        elif stage == 'buildings':
            n = None
            for b in v['buildings']:
                mask = grid(b['mask'], np.any)
                if n is None:
                    n = mask.shape[0]
                    roof, block = np.zeros((n, n), np.int16), np.zeros((n, n), np.uint8)
                higher = mask & (roof < b['high'])
                roof[higher], block[higher] = b['high'], b['block']
            if n is not None:
                send('buildings', {'size': n, 'count': len(v['buildings'])}, roof.tobytes() + block.tobytes())
        elif stage == 'trees' and len(v['cells']):
            cells, codes = v['cells'], v['codes']
            leaves = np.isin(codes, metric_world.LEAF_CODES)
            if leaves.any():
                cells, codes = cells[leaves], codes[leaves]
            n = int(cells[:, [0, 2]].max()) // cell + 1
            top, block = np.zeros((n, n), np.int16), np.zeros((n, n), np.uint8)
            x, z = cells[:, 0] // cell, cells[:, 2] // cell
            np.maximum.at(top, (z, x), cells[:, 1].astype(np.int16))
            block[z, x] = codes
            send('trees', {'size': n, 'count': v['count']}, top.tobytes() + block.tobytes())
        elif stage == 'chunks':
            send('chunks', {'done': v['done'], 'total': v['total']}, b'')
    return observe


def build_tile(page, tile_id, work, cache, *, hub=None, revision='browser', palette_path=None, log=print, watch=None):
    """Build one tile of a planned atlas page exactly as the runner's LQ lane does; returns the Package.

    Inputs come from the dataset (plan.json and the page's way index), Terrarium and the published
    world templates. The package is written to work/tile/package."""
    started = time.monotonic()
    _stub_osmium()
    import atlas_page
    hub = hub or HubReader()
    address = atlas_page.parse_page(page)
    root = atlas_page.page_root(address)
    work, cache = Path(work), Path(cache)
    control, indexes = work / 'control', work / 'control' / 'indexes'
    indexes.mkdir(parents=True, exist_ok=True)
    local = [control / 'plan.json'] + [indexes / f'{WAY_INDEX}.{ext}' for ext in ('sqlite', 'json')]
    if all(path.exists() for path in local):
        # A page planned here (atlas_page.py prepare --dry-run --out WORK), not yet published.
        plan = json.loads(local[0].read_text())
        if plan['tile_prefix'] != root:
            raise ValueError(f'{local[0]} plans {plan["tile_prefix"]}, not {root}')
    else:
        _, raw = hub.find(f'{root}/plan.json')
        if raw is None:
            raise LookupError(f'{page} is not planned yet')
        plan = json.loads(raw)
        fetch_way_index(hub, page, root, indexes, plan)
        (control / 'plan.json').write_text(json.dumps(plan))
    # A stale plan builds a tile without trees or colour; refuse it so the page is planned again (prepare upgrades it).
    stale = atlas_page.stale_parts(plan)
    if stale:
        raise StalePlan(f'{page} was planned before the current {", ".join(stale)}; it needs a fresh plan')
    tile = next((entry for entry in plan['tiles'] if entry['id'] == tile_id), None)
    if tile is None:
        raise LookupError(f'{tile_id} is not a land tile of {page}')
    log(json.dumps({'event': 'inputs_ready', 'seconds': round(time.monotonic() - started, 1)}), flush=True)
    templates = work / 'templates'
    if not (templates / 'manifest.json').exists():
        import clean_templates
        clean_templates.fetch(templates, hub)
    os.environ['EARTHCRAFT_WORLD_TEMPLATES'] = str(templates)
    if palette_path:
        use_palette(palette_path)
    import regional_generate as rg
    import metric_world
    metric_world.observe = watch
    if sys.platform == 'emscripten':
        # The free-space guards protect a runner's disk. A browser builds in memory, where
        # shutil.disk_usage reports nothing free; running out of memory fails the build on its own.
        import regional_cache
        regional_cache.require_free = lambda *args, **kwargs: None
    from metric_way_index import MetricWayIndex
    from regional_tiles import package_tile, set_prefix
    set_prefix(plan['tile_prefix'])
    frame = plan['frame']
    reader = MetricWayIndex(indexes / f'{WAY_INDEX}.sqlite', None, frame['crs'],
                            dataset_path=f'{rg.INDEX_PREFIX}/{WAY_INDEX}.sqlite')
    tile_root = work / 'tile'
    shutil.rmtree(tile_root, ignore_errors=True)
    tile_root.mkdir(parents=True)
    phases = {}
    lap = time.monotonic()

    def phase(name):
        nonlocal lap
        now = time.monotonic()
        phases[name] = round(now - lap, 1)
        lap = now
        log(json.dumps({'event': 'phase', 'name': name, 'seconds': phases[name]}), flush=True)
    cover_index = None
    if plan.get('cover'):
        import atlas_cover
        if plan['cover'] != atlas_cover.VERSION:
            raise ValueError(f"Plan land cover {plan['cover']} is not {atlas_cover.VERSION}")
        cover_index = indexes / atlas_cover.NAME
    canopy_index = None
    if plan.get('canopy'):
        import atlas_canopy
        if plan['canopy'] != atlas_canopy.VERSION:
            raise ValueError(f"Plan canopy {plan['canopy']} is not {atlas_canopy.VERSION}")
        canopy_index = indexes / atlas_canopy.NAME
    colour_index = None
    if plan.get('colour'):
        import atlas_colour
        if plan['colour'] != atlas_colour.VERSION:
            raise ValueError(f"Plan colour {plan['colour']} is not {atlas_colour.VERSION}")
        colour_index = indexes / atlas_colour.NAME
    rg.make_source(tile, frame, tile_root, [reader], cache / 'terrain', water=plan.get('water'),
                   cover_index=cover_index, canopy_index=canopy_index, colour_index=colour_index,
                   terrain_source=plan.get('terrain_source'))
    rg.validate_sources(tile_root, tile)
    receipts = {'sources': json.loads((tile_root / 'sources-receipt.json').read_text())}
    phase('sources')
    world, staging = tile_root / 'world', tile_root / 'world.building'
    rg.build(tile_root / 'sources', staging, world_frame=frame)
    phase('lq_build')
    checks = rg.verify(staging)
    staging.rename(world)
    phase('verify')
    receipts['geometry'] = {'tile': tile['id'], 'stage': 'geometry', 'result': 'pass', 'world': str(world.resolve()),
                            'quality': 'LQ', 'installed': False, 'world_manifest_sha256': rg.sha(world / 'earthcraft.json'),
                            'regions': rg.region_hashes(world), 'checks': checks}
    generator = {'revision': revision, 'lane': 'lq', 'worker': 'browser', 'generated_utc': rg.utc_now(),
                 'journal_stages': ['sources', 'geometry'], 'prior_evidence': {},
                 'seconds': round(time.monotonic() - started, 1), 'phase_seconds': phases}
    package = package_tile(tile, tile_root, receipts=receipts, delivered=world, lq=None,
                           plan_sha256=digest(plan), frame_sha256=digest(frame), generator=generator, plan=plan,
                           prefixes={cache: 'cache:', control: 'control:', rg.ROOT: 'repo:'}, notes=[])
    phase('package')
    reader.close()
    metric_world.observe = None
    return package


def package_files(package):
    """{name under the tile folder: bytes} for the files a contribution uploads (tile.json, region, receipts)."""
    base = next(item['path'] for item in package.items if item['path'].endswith('/tile.json'))[:-len('tile.json')]
    return {item['path'][len(base):]: Path(item['local']).read_bytes() for item in package.items}


def export(package, out):
    """Write package_files under out, laid out as the tile folder is in the dataset."""
    for name, data in package_files(package).items():
        target = Path(out) / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def chunk_digests(packed):
    """{chunk index: sha256 of its decompressed NBT} for a packed region (.mcp).

    Compressed bytes and timestamps vary with the zlib build and the clock; the decoded chunk does not."""
    from region_pack import HEADER, MAGIC
    packed = bytes(packed)
    if packed[:8] != MAGIC:
        raise ValueError('Not a packed Earthcraft region')
    result = {}
    for i in range(1024):
        at, length, _ = struct.unpack_from('>III', packed, 16 + i * 12)
        if not length:
            continue
        size, mode = struct.unpack_from('>IB', packed, at)
        if mode != 2:
            raise ValueError(f'Chunk {i} uses compression {mode}')
        result[i] = hashlib.sha256(zlib.decompress(packed[at + 5:at + 4 + size])).hexdigest()
    return result


def chunk_summary(packed):
    chunks = chunk_digests(packed)
    return {'chunks': len(chunks), 'chunks_sha256': digest({str(k): v for k, v in sorted(chunks.items())})}


def published(page, tile_id, out, hub=None):
    """Download a published tile's files into out (the region under region/), or None if unpublished."""
    import atlas_page
    from regional_tiles import packed_name
    hub = hub or HubReader()
    base = f'{atlas_page.page_root(atlas_page.parse_page(page))}/{tile_id}'
    repo, raw = hub.find(f'{base}/tile.json')
    if raw is None:
        return None
    out = Path(out)
    for name in (*TILE_FILES, f'region/{packed_name(tile_id)}'):
        data = raw if name == 'tile.json' else hub.fetch(repo, f'{base}/{name}')
        if data is None:
            raise LookupError(f'{repo} has {base}/tile.json but not {name}')
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        (out / name).write_bytes(data)
    return repo


def bundle_modules(entry='browser_build', root=Path(__file__).resolve().parent):
    """Every scripts/ module the entry can import, found by walking import statements (lazy ones too)."""
    import ast
    seen, todo = set(), [entry]
    while todo:
        name = todo.pop()
        if name in seen or not (root / f'{name}.py').exists():
            continue
        seen.add(name)
        for node in ast.walk(ast.parse((root / f'{name}.py').read_text())):
            if isinstance(node, ast.Import):
                todo += [alias.name.split('.')[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                todo.append(node.module.split('.')[0])
    return sorted(seen)


def bundle(out, root=Path(__file__).resolve().parent):
    """Zip the modules the site's tile worker unpacks into Pyodide; fixed timestamps keep it reproducible."""
    import zipfile
    names = bundle_modules(root=root)
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in names:
            info = zipfile.ZipInfo(f'{name}.py', date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, (root / f'{name}.py').read_bytes())
    return names


def plan(page, cache):
    """(plan, skip) exactly as atlas_page.plan_page returns them."""
    import atlas_page
    address = atlas_page.parse_page(page)
    return atlas_page.plan_page(address, Path(cache))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('plan')
    p.add_argument('--page', required=True)
    p.add_argument('--cache', type=Path, required=True)
    p.add_argument('--out', type=Path)
    b = sub.add_parser('build')
    b.add_argument('--page', required=True)
    b.add_argument('--tile', required=True)
    b.add_argument('--work', type=Path, required=True)
    b.add_argument('--cache', type=Path, required=True)
    b.add_argument('--palette', type=Path, help='mean texture colours JSON instead of the client jar')
    b.add_argument('--revision', default='browser')
    b.add_argument('--export', type=Path, help='also write the tile folder here, as it would be uploaded')
    g = sub.add_parser('published')
    g.add_argument('--page', required=True)
    g.add_argument('--tile', required=True)
    g.add_argument('--out', type=Path, required=True)
    c = sub.add_parser('chunks')
    c.add_argument('regions', type=Path, nargs='+')
    z = sub.add_parser('bundle', help='zip the scripts the site tile worker needs')
    z.add_argument('--out', type=Path, required=True)
    t = sub.add_parser('palette')
    t.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == 'build':
        package = build_tile(args.page, args.tile, args.work, args.cache, revision=args.revision,
                             palette_path=args.palette)
        region = next(item for item in package.items if item['path'].endswith('.mcp'))
        if args.export:
            export(package, args.export)
        print(json.dumps({'tile': args.tile, 'quality': package.manifest['quality'], 'bytes': package.bytes,
                          'files': [{k: item[k] for k in ('path', 'bytes', 'sha256')} for item in package.items],
                          **chunk_summary(Path(region['local']).read_bytes()),
                          'package': str(package.directory)}))
    elif args.command == 'published':
        print(json.dumps({'tile': args.tile, 'repo': published(args.page, args.tile, args.out)}))
    elif args.command == 'chunks':
        for path in args.regions:
            print(json.dumps({'region': str(path), **chunk_summary(path.read_bytes())}))
    elif args.command == 'bundle':
        args.out.parent.mkdir(parents=True, exist_ok=True)
        names = bundle(args.out)
        print(json.dumps({'bundle': str(args.out), 'modules': len(names), 'bytes': args.out.stat().st_size}))
    elif args.command == 'palette':
        args.out.write_text(json.dumps(palette(), sort_keys=True))
    if args.command == 'plan':
        result, skip = plan(args.page, args.cache)
        if args.out:
            args.out.write_text(json.dumps(result if result is not None else skip, sort_keys=True))
        print(json.dumps({'page': args.page, 'skip': skip, 'tiles': len(result['tiles']) if result else 0,
                          'plan_sha256': digest(result) if result else None}))


if __name__ == '__main__':
    main()
