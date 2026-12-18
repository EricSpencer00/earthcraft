"""v4 page archive in atlas_page.py (issue #157): off by default, and it round-trips the v3 tiles."""
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import atlas_pack  # noqa: E402
import atlas_page  # noqa: E402
import global_projection as atlas  # noqa: E402

SF = (-122.4194, 37.7749)
QUIET = lambda *_, **__: None  # noqa: E731


def sha(data):
    return hashlib.sha256(data).hexdigest()


class FakeDataset:
    """Published v3 tiles of one page, read the way DatasetReader.read does."""

    def __init__(self, address, tiles):
        self.files = {}
        root = atlas_page.page_root(address)
        for tile, files in tiles.items():
            base = f'{root}/{tile}'
            listing = [{'path': f'{base}/{name}', 'bytes': len(data), 'sha256': sha(data), 'role': 'x'}
                       for name, data in sorted(files.items())]
            for name, data in files.items():
                self.files[f'{base}/{name}'] = data
            self.files[f'{base}/tile.json'] = json.dumps({'tile': tile, 'files': listing}, sort_keys=True).encode()

    def read(self, path, *, limit=64 * 2**20):
        if path not in self.files:
            raise FileNotFoundError(path)
        if len(self.files[path]) > limit:
            raise ValueError('over the read bound')
        return self.files[path]


def fixture_tiles():
    return {
        '3_4': {'region/r.3.4.mcp': b'\x00region' * 64, 'earthcraft.json': b'{"w": 1}',
                'receipts/sources.json': b'{"s": 1}', 'receipts/geometry.json': b'{"g": 1}'},
        '12_4': {'region/r.12.4.mcp': b'\x01other' * 9, 'earthcraft.json': b'{}',
                 'receipts/sources.json': b'{}', 'receipts/geometry.json': b'{}'},
    }


class LayoutSwitchTests(unittest.TestCase):
    def test_v3_is_the_default_and_v4_must_be_asked_for(self):
        self.assertEqual(atlas_page.atlas_layout({}), 'v3')
        self.assertEqual(atlas_page.atlas_layout({atlas_page.LAYOUT_ENV: ''}), 'v3')
        self.assertEqual(atlas_page.atlas_layout({atlas_page.LAYOUT_ENV: 'v3'}), 'v3')
        self.assertEqual(atlas_page.atlas_layout({atlas_page.LAYOUT_ENV: ' V4 '}), 'v4')
        with self.assertRaises(ValueError):
            atlas_page.atlas_layout({atlas_page.LAYOUT_ENV: 'v5'})

    def test_v3_roots_are_unchanged_and_v4_sits_beside_them(self):
        address = atlas.address_for(*SF)
        self.assertEqual(atlas_page.ATLAS_ROOT, 'tiles/atlas/v3/ec1')
        self.assertEqual(atlas_page.LEDGER, 'tiles/atlas/v3/ec1/ledger.json')
        self.assertEqual(atlas_page.page_root(address), 'tiles/atlas/v3/ec1/b0865/c0309')
        self.assertEqual(atlas_page.page_archive_path(address), 'tiles/atlas/v4/ec1/b0865/c0309/page.zip')


class PageArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.address = atlas.address_for(*SF)
        self.tiles = fixture_tiles()
        self.dataset = FakeDataset(self.address, self.tiles)
        # 9_9 is in the plan but has no published tile (all sea, or failed): it is left out.
        self.plan = {'tiles': [{'id': '12_4'}, {'id': '9_9'}, {'id': '3_4'}]}

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, name='page.zip', **kwargs):
        return atlas_page.build_page_archive(self.address, self.plan, self.dataset, self.root / name,
                                             min_free=0, **kwargs)

    def test_every_tile_round_trips_byte_for_byte_through_atlas_pack(self):
        summary = self.build()
        self.assertEqual(summary['tiles'], 2)
        self.assertEqual(summary['members'], 10)
        target = self.root / 'page.zip'
        root = atlas_page.page_root(self.address)
        for tile, files in self.tiles.items():
            got = atlas_pack.read_tile(target, tile)
            self.assertEqual(got, {**files, 'tile.json': self.dataset.files[f'{root}/{tile}/tile.json']})
        self.assertEqual(atlas_pack.read_tile(target, '9_9'), {})
        self.assertEqual(atlas_pack.read_tile(target, '2_4'), {})
        with zipfile.ZipFile(target) as archive:
            self.assertTrue(all(i.compress_type == zipfile.ZIP_STORED for i in archive.infolist()))
        self.assertEqual(summary['sha256'], sha(target.read_bytes()))

    def test_the_archive_matches_pack_tiles_and_is_deterministic(self):
        first, second = self.build('a.zip'), self.build('b.zip')
        self.assertEqual(first['sha256'], second['sha256'])
        root = atlas_page.page_root(self.address)
        whole = {tile: {**files, 'tile.json': self.dataset.files[f'{root}/{tile}/tile.json']}
                 for tile, files in self.tiles.items()}
        self.assertEqual((self.root / 'a.zip').read_bytes(), atlas_pack.pack_tiles(whole))

    def test_a_file_that_differs_from_its_tile_json_is_refused(self):
        root = atlas_page.page_root(self.address)
        self.dataset.files[f'{root}/3_4/earthcraft.json'] = b'{"w": 2}'
        with self.assertRaises(ValueError):
            self.build()
        self.assertFalse((self.root / 'page.zip').exists())

    def test_the_byte_cap_is_checked_before_reading(self):
        with self.assertRaises(ValueError):
            self.build(cap=100)
        self.assertFalse((self.root / 'page.zip').exists())

    def test_streamed_tiles_must_come_in_order(self):
        with self.assertRaises(ValueError):
            atlas_pack.write_archive(io.BytesIO(), [('3_4', {}), ('12_4', {})])


class WritePageArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.address = atlas.address_for(*SF)
        self.dataset = FakeDataset(self.address, fixture_tiles())
        self.plan = {'tiles': [{'id': '3_4'}, {'id': '12_4'}]}

    def tearDown(self):
        self.tmp.cleanup()

    def test_it_publishes_one_page_zip_under_v4_and_cleans_its_staging(self):
        published = {}

        def publish(src, dest, **_):
            published[dest] = sorted(p.name for p in Path(src).iterdir())
            published['bytes'] = (Path(src) / 'page.zip').read_bytes()
        with mock.patch.object(atlas_page, 'publish', side_effect=publish), \
                mock.patch.object(atlas_page, 'PAGE_ARCHIVE_MIN_FREE', 0):
            summary = atlas_page.write_page_archive(self.address, self.plan, dataset=self.dataset, repo='test/repo',
                                                    scratch=self.root, python=sys.executable, log=QUIET)
        self.assertEqual(published['tiles/atlas/v4/ec1/b0865/c0309'], ['page.zip'])
        self.assertEqual(summary['path'], 'tiles/atlas/v4/ec1/b0865/c0309/page.zip')
        self.assertEqual(summary['sha256'], sha(published['bytes']))
        self.assertFalse((self.root / 'page-archive').exists())

    def test_a_failed_upload_does_not_stop_the_run(self):
        events = []
        with mock.patch.object(atlas_page, 'publish', side_effect=RuntimeError('hub said no')), \
                mock.patch.object(atlas_page, 'PAGE_ARCHIVE_MIN_FREE', 0):
            summary = atlas_page.write_page_archive(self.address, self.plan, dataset=self.dataset, repo='test/repo',
                                                    scratch=self.root, python=sys.executable,
                                                    log=lambda line, **_: events.append(line))
        self.assertIsNone(summary)
        self.assertIn('atlas_archive_failed', events[-1])
        self.assertFalse((self.root / 'page-archive').exists())


class RunLoopLayoutTests(unittest.TestCase):
    """A page that finishes: v3 by default exactly as before; v4 also writes its archive."""

    def run_one_page(self, environ):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        args = SimpleNamespace(budget_minutes=600, min_page_minutes=10, max_pages=1, seeds=atlas_page.SEEDS,
                               repo='test/repo', work=work.name, hf_python=None)
        plan = {'tiles': [{'id': '1_1'}], 'frame': {'vertical_offset_m': 0}, 'water': 'w', 'terrain': 't', 'cover': 'c', 'canopy': 'k', 'colour': 's'}
        ledgers = []
        archive = {'path': 'tiles/atlas/v4/ec1/x/page.zip', 'sha256': 'f' * 64, 'tiles': 1, 'bytes': 9,
                   'members': 5}
        with mock.patch.dict('os.environ', environ, clear=False), \
                mock.patch.object(atlas_page, 'reader', return_value=None), \
                mock.patch.object(atlas_page, 'read_json', return_value=None), \
                mock.patch.object(atlas_page, 'prepare_page', return_value=(plan, None)), \
                mock.patch.object(atlas_page, 'run_generator', return_value=0), \
                mock.patch.object(atlas_page, 'open_stages', return_value={'complete': 2}), \
                mock.patch.object(atlas_page, 'foreign_evidence', return_value=0), \
                mock.patch.object(atlas_page, 'restore_journal'), \
                mock.patch.object(atlas_page, 'save_ledger',
                                  side_effect=lambda ledger, **_: ledgers.append(json.loads(json.dumps(ledger)))), \
                mock.patch.object(atlas_page, 'publish') as publish, \
                mock.patch.object(atlas_page, 'write_page_archive', return_value=archive) as write:
            atlas_page.run(args, log=QUIET)
        entry = next(iter(ledgers[-1]['pages'].values()))
        return entry, write, publish

    def test_default_run_writes_no_archive_and_the_ledger_entry_is_unchanged(self):
        environ = {k: v for k, v in os.environ.items() if k != atlas_page.LAYOUT_ENV}
        with mock.patch.dict('os.environ', environ, clear=True):
            entry, write, publish = self.run_one_page({})
        write.assert_not_called()
        publish.assert_not_called()
        self.assertEqual(entry['state'], 'complete')
        self.assertEqual(set(entry), {'state', 'tiles', 'failed_stages', 'water', 'terrain', 'cover', 'canopy', 'colour', 'updated_utc'})

    def test_v4_run_writes_the_archive_and_records_it(self):
        entry, write, _ = self.run_one_page({atlas_page.LAYOUT_ENV: 'v4'})
        write.assert_called_once()
        self.assertEqual(entry['state'], 'complete')
        self.assertEqual(entry['archive'], {'path': 'tiles/atlas/v4/ec1/x/page.zip', 'sha256': 'f' * 64,
                                            'tiles': 1, 'bytes': 9})
        self.assertEqual(entry['terrain'], 't')  # no terrain-version change: finished pages are not made stale

    def test_a_bad_layout_stops_the_run_before_any_page(self):
        with self.assertRaises(ValueError):
            self.run_one_page({atlas_page.LAYOUT_ENV: 'v9'})


if __name__ == '__main__':
    unittest.main()
