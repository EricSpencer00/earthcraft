"""Moving published per-page tiles into the grid: every column lands on its own ground, with no step at a page edge."""
import errno
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import urllib.error
import weakref
import zlib

import nbtlib as n
import numpy as np
from pyproj import Transformer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import atlas_adapt  # noqa: E402
import atlas_page  # noqa: E402
import global_projection as grid  # noqa: E402
import regional_tiles  # noqa: E402
from detail_anvil import decode_states, encode_region, encode_states  # noqa: E402
from hf_store import VerificationError  # noqa: E402
from region_pack import pack, unpack  # noqa: E402
from region_records import records  # noqa: E402

LON, LAT = -99.04679376083189, 19.42   # a page edge of the archive, in Mexico City
BLOCKS = ('white', 'gray', 'red', 'blue')


def ground(lon, lat):
    """A pattern fixed to the Earth: (height, block) at a place. 40 m squares and a slope."""
    x, z = (np.asarray(lon) - LON) * 105000, (np.asarray(lat) - LAT) * 110700
    return (30 + np.floor(x / 25) + np.floor(z / 40)).astype(int), (np.floor(x / 40) + 2 * np.floor(z / 40)).astype(int) % 4


class Archive:
    """Two neighbouring per-page frames whose tiles show ground()."""

    def __init__(self, layers=(0, 0), leave_out=()):
        self.files, self.pages = {}, []
        for index, (west, east) in enumerate(((LON - 0.156, LON), (LON, LON + 0.156))):
            crs = f'+proj=tmerc +lat_0=19.4023 +lon_0={(west + east) / 2} +datum=WGS84 +units=m +no_defs'
            root = f'tiles/atlas/v3/ec1/b0741/c{518 + index:04d}'
            to_page = Transformer.from_crs(4326, crs, always_xy=True)
            x, y = to_page.transform(LON, LAT)
            tx, tz = int((x + 8960) // 512), int((8960 - y) // 512)
            ids = [f'{a}_{b}' for a in range(tx - 2, tx + 3) for b in range(tz - 2, tz + 3)]
            plan = {'frame': {'crs': crs, 'west': -8960, 'north': 8960, 'layer': layers[index]},
                    'tiles': [{'id': t} for t in ids],
                    'atlas': {'geographic_bounds': {'west': west, 'east': east, 'south': 19.328, 'north': 19.4763,
                                                    'center_latitude': 19.4023},
                              'envelope': {'west': -8960, 'east': 8960, 'south': -8704, 'north': 8960}}}
            published = [t for t in ids if (index, t) not in leave_out]
            self.pages.append(atlas_adapt.SourcePage(root, plan, lambda published=published: published))
            self.plans = getattr(self, 'plans', []) + [(root, plan, layers[index])]

    def read(self, path):
        if path not in self.files:
            root, plan, layer = next(p for p in self.plans if path.startswith(p[0] + '/'))
            self.build(root, plan, layer, path[len(root) + 1:].split('/')[0])
        return self.files[path]

    def build(self, root, plan, layer, tile):
        tx, tz = map(int, tile.split('_'))
        inverse = Transformer.from_crs(plan['frame']['crs'], 4326, always_xy=True)
        x, z = np.meshgrid(tx * 512 + np.arange(512) + 0.5, tz * 512 + np.arange(512) + 0.5)
        height, colour = ground(*inverse.transform(x - 8960, 8960 - z))
        height = height - 2048 * layer
        chunks = {}
        for cz in range(32):
            for cx in range(32):
                top, block = (a[cz * 16:cz * 16 + 16, cx * 16:cx * 16 + 16] for a in (height, colour))
                low = int(top.min() - 3) >> 4
                volume = np.full((((int(top.max()) >> 4) - low + 1) * 16, 16, 16), 'minecraft:air', object)
                y = np.arange(len(volume))[:, None, None] + low * 16
                volume[(y <= top) & (y > top - 3)] = 'minecraft:stone'
                zz, xx = np.mgrid[:16, :16]
                volume[top - low * 16, zz, xx] = np.array([f'minecraft:{b}_concrete' for b in BLOCKS], object)[block]
                sections = [n.Compound({'Y': n.Byte(low + i), 'block_states': encode_states(volume[i * 16:i * 16 + 16]),
                                        'biomes': n.Compound({'palette': n.List[n.String](['minecraft:plains'])})})
                            for i in range(len(volume) // 16)]
                at = (tx * 32 + cx, tz * 32 + cz)
                chunks[at] = {'timestamp': 0, 'tag': n.File({
                    'DataVersion': n.Int(4556), 'Status': n.String('minecraft:full'), 'xPos': n.Int(at[0]),
                    'zPos': n.Int(at[1]), 'yPos': n.Int(-127), 'sections': n.List[n.Compound](sections)})}
        raw = pack(encode_region(chunks))
        path = f'{root}/{tile}/region/r.{tx}.{tz}.mcp'
        self.files[path] = raw
        self.files[f'{root}/{tile}/tile.json'] = json.dumps({
            'quality': 'LQ', 'layers': atlas_page.versions(), 'attribution': [{'source': 'OpenStreetMap contributors'}],
            'files': [{'path': path, 'role': 'region', 'sha256': regional_tiles.sha_bytes(raw)}]}).encode()


def surface(region):
    """(top y, top block) of a region, 512 x 512."""
    top, block = np.full((512, 512), -9999), np.full((512, 512), '', object)
    for slot, (record, _) in records(region).items():
        tag = n.File.parse(io.BytesIO(zlib.decompress(record[5:])))
        rows, cols = slice(slot // 32 * 16, slot // 32 * 16 + 16), slice(slot % 32 * 16, slot % 32 * 16 + 16)
        for section in sorted(tag['sections'], key=lambda s: int(s['Y'])):
            keys, values = decode_states(section['block_states'])
            cells = np.array(keys, object)[values].reshape(16, 16, 16)
            for y in range(16):
                solid = cells[y] != 'minecraft:air'
                top[rows, cols][solid] = int(section['Y']) * 16 + y
                block[rows, cols][solid] = cells[y][solid]
    return top, block


class AdaptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        x, z = grid.block_at(LON, LAT)
        cls.tile = int(x // 512), int(z // 512)
        cls.archive = Archive()
        cls.region, cls.report = cls.adapt(cls, cls.archive)

    def adapt(self, archive, layer=0, tile=None):
        return atlas_adapt.adapt_tile(*(tile or self.tile), layer, atlas_adapt.Sources(archive.pages, archive.read))

    def expected(self):
        tx, tz = self.tile
        x, z = np.meshgrid(tx * 512 + np.arange(512) + 0.5, tz * 512 + np.arange(512) + 0.5)
        return ground(*grid.place_at(x, z)[:2])

    def test_a_tile_across_a_page_edge_shows_the_same_ground_without_a_step(self):
        region, report = self.region, self.report
        self.assertEqual({page for page, _ in report['used']}, {0, 1})
        self.assertEqual(regional_tiles.audit_region(region, *self.tile), 1024)
        top, block = surface(region)
        height, colour = self.expected()
        # A column is the nearest built one, at most 0.71 m off: only cells beside a line of the pattern can differ.
        names = np.array([f'minecraft:{b}_concrete' for b in BLOCKS], object)[colour]
        self.assertLess((top != height).mean(), 0.05)
        self.assertLess((block != names).mean(), 0.05)
        self.assertLessEqual(np.abs(top - height).max(), 2)

    def test_the_slab_reaches_down_to_every_neighbour(self):
        region = self.region
        top, _ = surface(region)
        chunk = n.File.parse(io.BytesIO(zlib.decompress(records(region)[33][0][5:])))
        sections = {int(s['Y']): np.array(decode_states(s['block_states'])[0], object)[
            decode_states(s['block_states'])[1]].reshape(16, 16, 16) for s in chunk['sections']}
        for z in range(1, 15):
            for x in range(1, 15):
                around = top[16 + z - 1:16 + z + 2, 16 + x - 1:16 + x + 2]
                for y in range(int(min(around[0, 1], around[1, 0], around[1, 2], around[2, 1])), int(around[1, 1]) + 1):
                    self.assertNotEqual(sections[y >> 4][y & 15, z, x], 'minecraft:air')

    def test_pages_in_different_layers_meet_at_one_height(self):
        region, _ = self.adapt(Archive(layers=(0, 1)))
        top, _ = surface(region)
        self.assertLess((top != self.expected()[0]).mean(), 0.05)

    def test_missing_ground_leaves_the_tile_to_the_generator(self):
        region, report = self.adapt(Archive(leave_out=self.report['used']))
        self.assertIsNone(region)
        self.assertGreater(report['missing_columns'], 0)
        self.assertIsNone(self.adapt(self.archive, tile=(self.tile[0] + 500, self.tile[1]))[0])

    def test_the_same_tile_is_the_same_bytes(self):
        self.assertTrue(self.adapt(self.archive)[0] == self.region)

    def test_a_page_is_published_whole_and_left_active_for_the_generator(self):
        archive, (tx, tz) = self.archive, self.tile
        address = grid.PageAddress(tx // 32, tz // 32)
        crs = grid.lobe_crs('north-america')
        tiles = [{'id': f'{x}_{tz}', 'tx': x, 'tz': tz, 'west': x * 512, 'north': -tz * 512, 'size': 512,
                  'world_offset_xz': [x * 512, tz * 512]} for x in (tx, tx + 8)]
        plan = {'tiles': tiles, 'tile_prefix': atlas_page.page_root(address), 'frame': {'crs': crs, 'layer': 0},
                **atlas_page.versions()}
        sources = atlas_adapt.Sources(archive.pages, archive.read)
        with tempfile.TemporaryDirectory() as scratch:
            try:
                done = atlas_adapt.adapt_page(address, sources, plan, scratch, log=lambda *a, **k: None)
            finally:
                regional_tiles.set_prefix('tiles/v2')
            self.assertEqual(done, [f'{tx}_{tz}'])   # the other one stands on ground nobody published
            folder = Path(scratch) / done[0]
            manifest = json.loads((folder / 'tile.json').read_text())
            region = unpack((folder / 'region' / f'r.{tx}.{tz}.mcp').read_bytes())
        self.assertEqual(manifest['layers'], atlas_page.versions())
        self.assertEqual(manifest['region'], {'x': tx, 'z': tz, 'file': f'r.{tx}.{tz}.mca'})
        self.assertEqual(manifest['attribution'], [{'source': 'OpenStreetMap contributors'}])
        self.assertEqual(sorted(manifest['stages']), ['geometry', 'sources'])
        self.assertEqual(manifest['plan_sha256'], atlas_adapt.digest(plan))   # so the generator adopts it
        self.assertEqual(regional_tiles.audit_region(region, tx, tz), 1024)

    def hub(self):
        """read_json and a reader over the two archive pages, one in each ledger."""
        ledgers = {name: {'pages': {page.root.removeprefix('tiles/atlas/v3/'): {'state': 'complete'}}}
                   for name, page in zip(('ledger', 'breadth-ledger'), self.archive.pages)}
        plans = {root: plan for root, plan, _ in self.archive.plans}

        def read_json(dataset, path):
            folder, name = path.rsplit('/', 1)
            return plans.get(folder) if name == 'plan.json' else \
                ledgers.get(name[:-5]) if folder == 'tiles/atlas/v3/ec1' else None
        return mock.patch.object(atlas_page, 'read_json', read_json), SimpleNamespace(
            read=lambda path, limit=None, expected=None: self.archive.read(path), info=lambda paths: {p: p for p in paths})

    def test_pages_come_from_both_ledgers(self):
        read_json, reader = self.hub()
        seen = []
        with read_json:
            atlas_adapt.run(SimpleNamespace(command='pages', page=None), dataset=reader, log=seen.append)
        reached = set().union(*(atlas_adapt.reached_pages(page) for page in self.archive.pages))
        self.assertEqual(sorted(seen), sorted(address.id for address in reached))

    def test_run_writes_the_page_and_its_ledger_to_disk_and_does_not_make_it_twice(self):
        read_json, reader = self.hub()
        tx, tz = self.tile
        address = grid.PageAddress(tx // 32, tz // 32)
        prefix = atlas_page.page_root(address)
        plan = {'tiles': [{'id': f'{tx}_{tz}', 'tx': tx, 'tz': tz, 'west': tx * 512, 'north': -tz * 512,
                           'size': 512, 'world_offset_xz': [tx * 512, tz * 512]}],
                'tile_prefix': prefix, 'frame': {'crs': grid.lobe_crs('north-america'), 'layer': 0}}
        planned = mock.Mock(return_value=(plan, None))
        with tempfile.TemporaryDirectory() as out, read_json, mock.patch.object(atlas_page, 'publish') as publish:
            args = SimpleNamespace(command='run', page=[address.id], out=out)
            try:
                for _ in range(2):
                    atlas_adapt.run(args, dataset=reader, plan_page=planned, log=lambda *a, **k: None)
            finally:
                regional_tiles.set_prefix('tiles/v2')
            self.assertTrue((Path(out) / prefix / f'{tx}_{tz}' / 'region' / f'r.{tx}.{tz}.mcp').exists())
            entry = json.loads((Path(out) / 'tiles/atlas/v3/ec2/ledger.json').read_text())['pages'][address.id]
        self.assertEqual((entry['state'], entry['adapted'], entry['first_built_utc']), ('active', 1, None))
        self.assertEqual((planned.call_count, publish.call_count), (1, 0))

    def test_metadata_is_looked_up_once_for_each_source_page(self):
        read_json, _ = self.hub()
        lookups = []

        class Client:  # as hf_store.DatasetReader: a read with nothing known about the file asks for it first
            def info(_, paths):
                lookups.append(list(paths))
                return {path: path for path in paths}

            def read(client, path, limit=None, expected=None):
                if expected is None:
                    client.info([path])
                else:
                    self.assertEqual(expected, path)
                return self.archive.read(path)
        tx, tz = self.tile
        address = grid.PageAddress(tx // 32, tz // 32)
        plan = {'tiles': [{'id': f'{tx}_{tz}', 'tx': tx, 'tz': tz, 'west': tx * 512, 'north': -tz * 512,
                           'size': 512, 'world_offset_xz': [tx * 512, tz * 512]}],
                'tile_prefix': atlas_page.page_root(address), 'frame': {'crs': grid.lobe_crs('north-america'), 'layer': 0}}
        with tempfile.TemporaryDirectory() as out, read_json:
            args = SimpleNamespace(command='run', page=[address.id], out=out)
            try:
                code = atlas_adapt.run(args, dataset=Client(), plan_page=lambda a, c: (plan, None),
                                       log=lambda *a, **k: None)
            finally:
                regional_tiles.set_prefix('tiles/v2')
        self.assertEqual(code, 0)
        self.assertEqual(len(lookups), len(self.archive.pages))   # tile.json and region files together, none after

    def test_manifests_are_freed_with_their_sources(self):
        sources = atlas_adapt.Sources(self.archive.pages, self.archive.read)
        page, tile = self.report['used'][0]
        self.assertIs(sources.manifest(page, tile), sources.manifest(page, tile))
        held = weakref.ref(sources)
        del sources
        self.assertIsNone(held())   # a cache shared by the class kept every page's chunks for the whole run

    def run_pages(self, out, addresses, plan_page):
        read_json, reader = self.hub()
        args = SimpleNamespace(command='run', page=[a.id for a in addresses], out=str(out))
        with read_json:
            return atlas_adapt.run(args, dataset=reader, plan_page=plan_page, log=lambda *a, **k: None)

    def two_pages(self):
        tx, tz = self.tile
        return [grid.PageAddress(tx // 32 + i, tz // 32) for i in (0, 1)]

    def test_a_failing_page_is_recorded_and_retried_while_the_others_go_on(self):
        bad, good = self.two_pages()
        broken, seen = {bad}, []

        def plan_page(address, cache):
            seen.append(address)
            if address in broken:
                raise ValueError('bad source')
            return None, {'state': 'sea', 'reason': 'open ocean'}
        with tempfile.TemporaryDirectory() as out:
            book = Path(out) / 'tiles/atlas/v3/ec2/ledger.json'
            self.assertEqual(self.run_pages(out, [bad, good], plan_page), 1)
            pages = json.loads(book.read_text())['pages']
            self.assertEqual((pages[bad.id]['state'], pages[bad.id]['reason']), ('failed', 'ValueError: bad source'))
            self.assertEqual(pages[good.id]['state'], 'sea')
            broken.clear()
            seen.clear()
            self.assertEqual(self.run_pages(out, [bad], plan_page), 0)
            self.assertEqual(seen, [bad])
            self.assertEqual(json.loads(book.read_text())['pages'][bad.id]['state'], 'sea')

    def test_a_full_disk_stops_the_run_and_fails_no_page(self):
        planned = mock.Mock()
        with tempfile.TemporaryDirectory() as out, \
                mock.patch.object(atlas_adapt.shutil, 'disk_usage', return_value=SimpleNamespace(free=0)):
            with self.assertRaisesRegex(RuntimeError, 'free space'):
                self.run_pages(out, self.two_pages(), planned)
        planned.assert_not_called()

    def test_an_interrupted_ledger_write_leaves_the_last_ledger(self):
        first, second = self.two_pages()
        sea = lambda address, cache: (None, {'state': 'sea', 'reason': 'open ocean'})
        with tempfile.TemporaryDirectory() as out:
            book = Path(out) / 'tiles/atlas/v3/ec2/ledger.json'
            self.run_pages(out, [first], sea)
            before = book.read_bytes()
            with mock.patch('os.replace', side_effect=OSError('killed')):
                with self.assertRaises(OSError):
                    self.run_pages(out, [second], sea)
            self.assertEqual(book.read_bytes(), before)

    # ---- what stops a run, what fails a page, and what a page may hold

    SEA = staticmethod(lambda address, cache: (None, {'state': 'sea', 'reason': 'open ocean'}))

    def book(self, out):
        path = Path(out) / 'tiles/atlas/v3/ec2/ledger.json'
        return json.loads(path.read_text())['pages'] if path.exists() else {}

    def many_pages(self, count):
        return [grid.PageAddress(self.tile[0] // 32 + i, self.tile[1] // 32) for i in range(count)]

    def tile_plan(self, address):
        tx, tz = self.tile
        return {'tiles': [{'id': f'{tx}_{tz}', 'tx': tx, 'tz': tz, 'west': tx * 512, 'north': -tz * 512,
                           'size': 512, 'world_offset_xz': [tx * 512, tz * 512]}],
                'tile_prefix': atlas_page.page_root(address),
                'frame': {'crs': grid.lobe_crs('north-america'), 'layer': 0}}

    def test_too_little_space_for_the_page_itself_stops_the_run_and_fails_no_page(self):
        first, second = self.two_pages()
        plan = lambda address, cache: self.SEA(address, cache) if address == first else ({'tiles': [{}] * 1024}, None)
        with tempfile.TemporaryDirectory() as out, mock.patch.object(atlas_adapt, 'adapt_page') as adapt, \
                mock.patch.object(atlas_adapt.shutil, 'disk_usage', return_value=SimpleNamespace(free=5 * 2**30)):
            with self.assertRaisesRegex(RuntimeError, 'free space'):
                self.run_pages(out, [first, second], plan)
            self.assertEqual({page: entry['state'] for page, entry in self.book(out).items()}, {first.id: 'sea'})
        adapt.assert_not_called()

    def test_no_space_left_anywhere_in_a_page_stops_the_run_and_fails_no_page(self):
        full = OSError(errno.ENOSPC, 'No space left on device')

        def wrapped(*args, **kwargs):
            try:
                raise full
            except OSError as error:
                raise ValueError('cannot write the tile') from error
        pages = self.two_pages()
        for where in ('plan', 'adapt', 'wrapped'):
            plan = mock.Mock(side_effect=full if where == 'plan' else None, return_value=({'tiles': []}, None))
            adapt = wrapped if where == 'wrapped' else mock.Mock(side_effect=full)
            with self.subTest(where), tempfile.TemporaryDirectory() as out, \
                    mock.patch.object(atlas_adapt, 'adapt_page', adapt):
                with self.assertRaises(RuntimeError):
                    self.run_pages(out, pages, plan)
                self.assertEqual((self.book(out), plan.call_count), ({}, 1))

    def changing_hub(self, rebuilds, change='content'):
        """The archive behind DatasetReader's contract. rebuilds: how often a tile is replaced just after its tile.json
        was read. Every replacement gives the tile a new quality mark, so a mix of versions shows."""
        test, ledger = self, self.hub()[0]

        class Hub:
            versions, lookups, served = {}, [], []

            def info(hub, paths):
                hub.lookups.append(list(paths))
                return {path: hub.versions.get('/'.join(path.split('/')[:7]), 0) for path in paths}

            def read(hub, path, limit=None, expected=None):
                nonlocal rebuilds
                tile = '/'.join(path.split('/')[:7])
                version = hub.versions.get(tile, 0)
                if expected is not None and expected != version:
                    if change == 'gone':
                        raise urllib.error.HTTPError('https://hub/' + path, 404, 'Not Found', {}, None)
                    raise VerificationError(f'Downloaded {path} differs from the Hub listing')
                raw = test.archive.read(path)
                hub.served.append((path, version))
                if path.endswith('/tile.json'):
                    raw = json.dumps({**json.loads(raw), 'attribution': [{'source': f'version {version}'}]}).encode()
                    if rebuilds:
                        rebuilds -= 1
                        hub.versions[tile] = version + 1
                return raw
        return ledger, Hub()

    def adapt_one(self, out, read_json, hub, log=lambda *a, **k: None):
        address = self.two_pages()[0]
        args = SimpleNamespace(command='run', page=[address.id], out=out)
        try:
            with read_json:
                code = atlas_adapt.run(args, dataset=hub, plan_page=lambda a, c: (self.tile_plan(a), None), log=log)
        finally:
            regional_tiles.set_prefix('tiles/v2')
        return code, self.book(out)[address.id], Path(out) / atlas_page.page_root(address)

    def test_a_source_tile_rebuilt_during_the_run_is_looked_up_again_and_never_mixed(self):
        for change in ('content', 'gone'):
            with self.subTest(change), tempfile.TemporaryDirectory() as out:
                read_json, hub = self.changing_hub(1, change)
                code, entry, page = self.adapt_one(out, read_json, hub)
                self.assertEqual((code, entry['state']), (0, 'active'))
                manifest = json.loads((page / self.report['tile'] / 'tile.json').read_text())
                changed, = hub.versions
                self.assertIn({'source': 'version 1'}, manifest['attribution'])
                last = {path: version for path, version in hub.served if '/'.join(path.split('/')[:7]) == changed}
                self.assertEqual(set(last.values()), {1})   # manifest and region of the same version
                roots = [lookup[0].rsplit('/', 2)[0] for lookup in hub.lookups]
                self.assertEqual(len(roots), 3)             # both source pages, then only the changed one again
                self.assertEqual(len(set(roots)), 2)

    def test_a_region_that_does_not_match_its_manifest_is_looked_up_again(self):
        read_json, hub = self.changing_hub(0)
        whole, broken = self.archive.read, []

        def read(path):
            if path.endswith('.mcp') and not broken:
                broken.append(path)
                return whole(path) + b'newer'
            return whole(path)
        with tempfile.TemporaryDirectory() as out, mock.patch.object(self.archive, 'read', read):
            code, entry, _ = self.adapt_one(out, read_json, hub)
        self.assertEqual((code, entry['state'], len(hub.lookups)), (0, 'active', 3))

    def test_a_source_page_that_keeps_changing_fails_after_one_retry(self):
        read_json, hub = self.changing_hub(99)
        with tempfile.TemporaryDirectory() as out:
            code, entry, page = self.adapt_one(out, read_json, hub)
            self.assertFalse(page.exists())
        self.assertEqual((code, entry['state'], len(hub.lookups)), (1, 'failed', 3))

    def test_every_rebuilt_source_page_is_looked_up_again(self):
        read_json, hub = self.changing_hub(0)
        listed, info = set(), hub.info

        def rebuilt_after_listing(paths):   # both source pages are replaced just after they were first listed
            found = info(paths)
            root = paths[0].rsplit('/', 2)[0]
            if root not in listed:
                listed.add(root)
                hub.versions.update({'/'.join(path.split('/')[:7]): 1 for path in paths})
            return found
        hub.info = rebuilt_after_listing
        with tempfile.TemporaryDirectory() as out:
            code, entry, _ = self.adapt_one(out, read_json, hub)
        self.assertEqual((code, entry['state'], len(hub.lookups)), (0, 'active', 4))

    def test_entries_published_meanwhile_are_merged_and_the_newer_one_wins(self):
        mine, theirs, during = self.many_pages(3)
        published = {'pages': {}}
        with tempfile.TemporaryDirectory() as out:
            book = Path(out) / 'tiles/atlas/v3/ec2/ledger.json'
            book.parent.mkdir(parents=True)
            old, new = '2026-12-01T00:00:00+00:00', '2099-01-01T00:00:00+00:00'
            book.write_text(json.dumps({'pages': {mine.id: {'state': 'failed', 'reason': 'x', 'updated_utc': old}}}))
            published['pages'][mine.id] = {'state': 'complete', 'updated_utc': new}
            read_json, reader = self.hub()
            planned = []

            def plan(address, cache):   # the generator finishes another page while this one is made
                planned.append(address)
                published['pages'][during.id] = {'state': 'complete', 'updated_utc': new}
                return self.SEA(address, cache)
            with read_json:
                ec1 = atlas_page.read_json
                with mock.patch.object(atlas_page, 'read_json', lambda ds, path: published
                                       if path == 'tiles/atlas/v3/ec2/ledger.json' else ec1(ds, path)):
                    args = SimpleNamespace(command='run', page=[mine.id, theirs.id, during.id], out=out)
                    code = atlas_adapt.run(args, dataset=reader, plan_page=plan, log=lambda *a, **k: None)
            self.assertEqual((code, planned), (0, [theirs]))
            self.assertEqual({page: entry['state'] for page, entry in self.book(out).items()},
                             {mine.id: 'complete', theirs.id: 'sea'})

    def test_a_rerun_gets_past_pages_that_keep_failing_outside_themselves(self):
        pages = self.many_pages(9)
        bad = set(pages[:6])

        def plan(address, cache):
            if address in bad:
                raise urllib.error.HTTPError('https://terrain/1', 500, 'no', {}, None)
            return self.SEA(address, cache)
        with tempfile.TemporaryDirectory() as out:
            for _ in range(3):
                self.logged(out, pages, plan)
            self.assertEqual(set(self.book(out)), {p.id for p in pages[6:]})   # the good ones; no bad one marked
            bad.clear()
            self.assertEqual(self.logged(out, pages, plan)[0], 0)
            self.assertEqual(len(self.book(out)), 9)

    def test_a_second_run_on_the_same_out_stops_at_once_and_a_killed_one_leaves_no_lock(self):
        holder = ('import sys; sys.path.insert(0, sys.argv[1]); import atlas_adapt, time\n'
                  'from types import SimpleNamespace as N\n'
                  'atlas_adapt.atlas_page.read_json = lambda *a: print("holding", flush=True) or time.sleep(600)\n'
                  'atlas_adapt.run(N(command="run", page=None, out=sys.argv[2]), dataset=object())\n')
        page, = self.many_pages(1)
        with tempfile.TemporaryDirectory() as out:
            child = subprocess.Popen([sys.executable, '-c', holder, str(Path(atlas_adapt.__file__).parent), out],
                                     stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(child.stdout.readline().strip(), 'holding')
                planned = mock.Mock(side_effect=self.SEA)
                with self.assertRaisesRegex(SystemExit, 'Another .* --out'):
                    self.run_pages(out, [page], planned)
                planned.assert_not_called()
                self.assertEqual(list(Path(out).iterdir()), [])   # and nothing to upload by accident
            finally:
                child.kill()
                child.wait()
                child.stdout.close()
            self.assertEqual(self.run_pages(out, [page], self.SEA), 0)

    def logged(self, out, addresses, plan_page):
        """(code or the error, what the run printed)."""
        read_json, reader = self.hub()
        lines = []
        args = SimpleNamespace(command='run', page=[a.id for a in addresses], out=str(out))
        with read_json:
            try:
                code = atlas_adapt.run(args, dataset=reader, plan_page=plan_page,
                                       log=lambda line, **k: lines.append(json.loads(line)))
            except RuntimeError as error:
                code = error
        return code, lines

    def test_the_run_ends_with_every_failed_page_and_its_reason(self):
        one, two, three = self.many_pages(3)

        def plan(address, cache):
            if address == three:
                return self.SEA(address, cache)
            raise ValueError(f'missing region of {address.id}')
        with tempfile.TemporaryDirectory() as out:
            code, lines = self.logged(out, [one, two, three], plan)
            self.assertEqual(code, 1)
            self.assertEqual([(line['page'], line['reason']) for line in lines[-2:]],
                             [(p.id, f'ValueError: missing region of {p.id}') for p in sorted((one, two), key=lambda p: p.id)])
            # A later run that does not reach them still says what is left.
            code, lines = self.logged(out, [three], plan)
            self.assertEqual({line['page'] for line in lines[-2:]}, {one.id, two.id})

    def test_an_outage_stops_the_run_and_fails_no_page(self):
        http = lambda code: urllib.error.HTTPError('https://terrain/1', code, 'no', {}, None)
        for error in (urllib.error.URLError('no route'), TimeoutError('slow'), http(429), http(503)):
            planned = mock.Mock(side_effect=error)
            with self.subTest(repr(error)), tempfile.TemporaryDirectory() as out:
                code, lines = self.logged(out, self.many_pages(8), planned)
                self.assertIsInstance(code, RuntimeError)
                self.assertEqual(planned.call_count, atlas_adapt.OUTAGE_PAGES)
                self.assertEqual(self.book(out), {})
                self.assertEqual(len([line for line in lines if line['event'] == 'page_left']), atlas_adapt.OUTAGE_PAGES)

    def test_only_failures_in_a_row_with_one_cause_outside_the_page_stop_the_run(self):
        http = lambda code: urllib.error.HTTPError('https://terrain/1', code, 'no', {}, None)
        pages = self.many_pages(9)
        results = [http(429), http(429), None, http(429), http(429), http(503), http(503), ValueError('bad source'), http(503)]

        def plan(address, cache):
            error = results[pages.index(address)]
            if error:
                raise error
            return self.SEA(address, cache)
        with tempfile.TemporaryDirectory() as out:
            code, _ = self.logged(out, pages, plan)
            self.assertEqual(code, 1)   # pages are left, so nobody merges yet
            self.assertEqual({page: entry['state'] for page, entry in self.book(out).items()},
                             {pages[2].id: 'sea', pages[7].id: 'failed'})
        # Failures of the pages' own never stop it, however many.
        with tempfile.TemporaryDirectory() as out:
            code, _ = self.logged(out, pages, mock.Mock(side_effect=http(404)))
            self.assertEqual((code, len(self.book(out))), (1, len(pages)))

    def test_a_failed_retry_leaves_no_older_folder_of_the_page(self):
        page, = self.many_pages(1)
        with tempfile.TemporaryDirectory() as out:
            old = Path(out) / atlas_page.page_root(page)   # a run killed between the rename and the ledger
            (old / '1_1').mkdir(parents=True)
            (old / 'plan.json').write_text('{}')
            self.assertEqual(self.run_pages(out, [page], mock.Mock(side_effect=ValueError('bad source'))), 1)
            self.assertFalse(old.exists())
            self.assertEqual(self.book(out)[page.id]['state'], 'failed')

    def test_the_published_reason_names_no_local_path(self):
        page, = self.many_pages(1)
        home = str(Path.home())
        with tempfile.TemporaryDirectory() as out:
            root = Path(out).resolve()
            for said, kept in (
                    (f"[Errno 2] No such file or directory: '{home}/some folder/x.png'", 'No such file or directory'),
                    (f'cannot open {home}/proj.db: locked', 'locked'),
                    ('cache:/Users/somebody/cache/1.png and file:///Volumes/disk/2.png', 'cache'),
                    (f'{root}/work/page is odd', '<out>/work/page is odd'),
                    ('tiles/atlas/v3/ec1/b0741/c0518/1_2/tile.json: 3/4 of https://host.example/a/b.png',
                     'tiles/atlas/v3/ec1/b0741/c0518/1_2/tile.json: 3/4 of https://host.example/a/b.png'),
                    (f'cannot open {home}/some folder/sub folder/x.png: locked', 'locked'),
                    ("cannot open /Volumes/My Disk/Eric's folder/disk 2: locked", 'locked'),
                    ('file:///Volumes/my disk/folder two/1.png; gone', 'gone')):
                with self.subTest(said):
                    self.run_pages(out, [page], mock.Mock(side_effect=ValueError(said)))
                    reason = self.book(out)[page.id]['reason']
                    self.assertIn(kept, reason)
                    for leak in (home, str(root), '/Users', '/Volumes', 'folder', 'somebody', 'disk/2', 'Disk', 'disk 2', 'two'):
                        self.assertNotIn(leak, reason)

    def test_no_unfinished_ledger_file_stays_in_the_upload(self):
        page, = self.many_pages(1)
        with tempfile.TemporaryDirectory() as out:
            folder = Path(out) / 'tiles/atlas/v3/ec2'
            seen = []

            def killed(stream):   # what a kill at this moment would leave among the files to upload
                seen.extend(p.name for p in folder.rglob('*.partial'))
                raise OSError('killed')
            with mock.patch('os.fsync', side_effect=killed), self.assertRaises(OSError):
                self.run_pages(out, [page], self.SEA)
            self.assertEqual((seen, list(Path(out).rglob('*.partial'))), ([], []))
            folder.mkdir(parents=True, exist_ok=True)
            (folder / 'ledger.json.123.partial').write_text('{')   # left by a killed run of an older version
            self.run_pages(out, [page], self.SEA)
            self.assertEqual(list(Path(out).rglob('*.partial')), [])


if __name__ == '__main__':
    unittest.main()
