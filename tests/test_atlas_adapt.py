"""Moving published per-page tiles into the grid: every column lands on its own ground, with no step at a page edge."""
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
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

if __name__ == '__main__':
    unittest.main()
