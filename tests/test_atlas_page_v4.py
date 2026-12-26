"""v4 batch archives in atlas_page.py (issue #157): off by default, and they round-trip the v3 tiles."""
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
        self.assertEqual(atlas_page.ATLAS_ROOT, 'tiles/atlas/v3/ec2')
        self.assertEqual(atlas_page.LEDGER, 'tiles/atlas/v3/ec2/ledger.json')
        self.assertEqual(atlas_page.page_root(address), 'tiles/atlas/v3/ec2/x-1133/z-605')
        self.assertEqual(atlas_page.page_archive_root(address), 'tiles/atlas/v4/ec2/x-1133/z-605')
        self.assertEqual(atlas_page.page_archive_path(address), 'tiles/atlas/v4/ec2/x-1133/z-605/index.json')


class BatchArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.address = atlas.address_for(*SF)
        self.tiles = fixture_tiles()
        self.dataset = FakeDataset(self.address, self.tiles)
        # 9_9 is in the plan but has no published tile (all sea, or failed): it is left out.
        self.plan = {'tiles': [{'id': '12_4'}, {'id': '9_9'}, {'id': '3_4'}]}
        self.published_root = atlas_page.page_root(self.address)

    def tearDown(self):
        self.tmp.cleanup()

    def whole(self, tile):
        return {**self.tiles[tile], 'tile.json': self.dataset.files[f'{self.published_root}/{tile}/tile.json']}

    def one_batch(self):
        batches = list(atlas_page.page_batches(self.address, self.plan, self.dataset))
        self.assertEqual(len(batches), 1)
        return batches[0]

    def build(self, batch, name='part-00000.zip', **kwargs):
        return atlas_page.build_batch_archive(batch, self.root / name, min_free=0, **kwargs)

    def test_every_tile_round_trips_byte_for_byte_through_atlas_pack(self):
        part = self.build(self.one_batch())
        self.assertEqual(part['name'], 'part-00000.zip')
        self.assertEqual(part['tiles'], ['12_4', '3_4'])
        self.assertEqual(part['members'], 10)
        target = self.root / 'part-00000.zip'
        for tile in self.tiles:
            self.assertEqual(atlas_pack.read_tile(target, tile), self.whole(tile))
        self.assertEqual(atlas_pack.read_tile(target, '9_9'), {})
        self.assertEqual(atlas_pack.read_tile(target, '2_4'), {})
        with zipfile.ZipFile(target) as archive:
            self.assertTrue(all(i.compress_type == zipfile.ZIP_STORED for i in archive.infolist()))
        self.assertEqual(part['sha256'], sha(target.read_bytes()))
        self.assertEqual(part['bytes'], target.stat().st_size)

    def test_the_batch_matches_pack_tiles_and_is_deterministic(self):
        first, second = self.build(self.one_batch(), 'a.zip'), self.build(self.one_batch(), 'b.zip')
        self.assertEqual(first['sha256'], second['sha256'])
        self.assertEqual((self.root / 'a.zip').read_bytes(),
                         atlas_pack.pack_tiles({tile: self.whole(tile) for tile in self.tiles}))

    def test_the_page_splits_into_batches_of_the_set_size(self):
        batches = list(atlas_page.page_batches(self.address, self.plan, self.dataset, tiles=1))
        self.assertEqual([[tile for tile, _ in batch] for batch in batches], [['12_4'], ['3_4']])

    def test_a_file_that_differs_from_its_tile_json_is_refused(self):
        self.dataset.files[f'{self.published_root}/3_4/earthcraft.json'] = b'{"w": 2}'
        with self.assertRaises(ValueError):
            self.one_batch()

    def test_the_byte_cap_is_checked_before_writing(self):
        with self.assertRaises(ValueError):
            self.build(self.one_batch(), cap=100)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_the_free_space_floor_is_checked_before_writing(self):
        with self.assertRaises(RuntimeError):
            atlas_page.build_batch_archive(self.one_batch(), self.root / 'part-00000.zip', min_free=2**62)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_a_staged_file_is_written_once(self):
        self.build(self.one_batch())
        with self.assertRaises(FileExistsError):
            self.build(self.one_batch())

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

    def write(self, publish, **patches):
        with mock.patch.object(atlas_page, 'publish', side_effect=publish), \
                mock.patch.multiple(atlas_page, BATCH_ARCHIVE_MIN_FREE=0, **patches):
            return atlas_page.write_page_archive(self.address, self.plan, dataset=self.dataset, repo='test/repo',
                                                 scratch=self.root, python=sys.executable, log=QUIET)

    def test_one_batch_at_a_time_is_staged_published_and_deleted_then_the_index(self):
        commits = []

        def publish(src, dest, **_):
            staged = {p.name: p.read_bytes() for p in Path(src).iterdir()}
            commits.append((dest, staged))
        summary = self.write(publish, BATCH_ARCHIVE_TILES=1)
        root = 'tiles/atlas/v4/ec2/x-1133/z-605'
        self.assertEqual([(dest, sorted(staged)) for dest, staged in commits],
                         [(root, ['part-00000.zip']), (root, ['part-00001.zip']), (root, ['index.json'])])
        index = json.loads(commits[-1][1]['index.json'])
        self.assertEqual(index['schema'], atlas_pack.INDEX_SCHEMA)
        self.assertEqual(index['page'], self.address.id)
        self.assertEqual([(p['name'], p['tiles']) for p in index['parts']],
                         [('part-00000.zip', ['12_4']), ('part-00001.zip', ['3_4'])])
        for (_, staged), part in zip(commits, index['parts']):
            self.assertEqual(part['sha256'], sha(staged[part['name']]))
            tile = part['tiles'][0]
            self.assertEqual(atlas_pack.find_part(index, tile), part['name'])
            self.assertIn('tile.json', atlas_pack.read_tile(io.BytesIO(staged[part['name']]), tile))
        self.assertEqual(summary, {'path': f'{root}/index.json', 'sha256': sha(commits[-1][1]['index.json']),
                                   'tiles': 2, 'bytes': index['bytes'], 'parts': 2})
        self.assertFalse((self.root / 'page-archive').exists())

    def test_the_index_and_parts_are_the_same_on_a_second_run(self):
        runs = []
        for _ in range(2):
            commits = {}
            self.write(lambda src, dest, **_: commits.update({p.name: p.read_bytes() for p in Path(src).iterdir()}))
            runs.append(commits)
        self.assertEqual(runs[0], runs[1])
        self.assertEqual(sorted(runs[0]), ['index.json', 'part-00000.zip'])

    def test_a_rerun_keeps_parts_the_hub_already_has_and_resends_any_that_differ(self):
        first = []
        self.write(lambda src, dest, **_: first.append({p.name: p.read_bytes() for p in Path(src).iterdir()}),
                   BATCH_ARCHIVE_TILES=1)
        digests = {name: sha(data) for commit in first for name, data in commit.items() if name.startswith('part-')}
        self.assertEqual(sorted(digests), ['part-00000.zip', 'part-00001.zip'])
        root = 'tiles/atlas/v4/ec2/x-1133/z-605'
        self.dataset.info = lambda paths: {p: SimpleNamespace(sha256=digests[p[len(root) + 1:]])
                                           for p in paths if p[len(root) + 1:] in digests}
        sent = []
        summary = self.write(lambda src, dest, **_: sent.append(sorted(p.name for p in Path(src).iterdir())),
                             BATCH_ARCHIVE_TILES=1)
        self.assertEqual(sent, [['index.json']])
        self.assertEqual(summary['parts'], 2)
        self.dataset.info = lambda paths: {p: SimpleNamespace(sha256='0' * 64) for p in paths}
        sent = []
        self.write(lambda src, dest, **_: sent.append(sorted(p.name for p in Path(src).iterdir())),
                   BATCH_ARCHIVE_TILES=1)
        self.assertEqual(sent, [['part-00000.zip'], ['part-00001.zip'], ['index.json']])

    def test_a_dataset_that_cannot_look_up_parts_publishes_them_all(self):
        sent = []
        self.write(lambda src, dest, **_: sent.append(sorted(p.name for p in Path(src).iterdir())),
                   BATCH_ARCHIVE_TILES=1)
        self.assertEqual(sent, [['part-00000.zip'], ['part-00001.zip'], ['index.json']])

    def test_a_failed_upload_does_not_stop_the_run_and_publishes_no_index(self):
        events, sent = [], []

        def publish(src, dest, **_):
            sent.append(sorted(p.name for p in Path(src).iterdir()))
            raise RuntimeError('hub said no')
        with mock.patch.object(atlas_page, 'publish', side_effect=publish), \
                mock.patch.object(atlas_page, 'BATCH_ARCHIVE_MIN_FREE', 0):
            summary = atlas_page.write_page_archive(self.address, self.plan, dataset=self.dataset, repo='test/repo',
                                                    scratch=self.root, python=sys.executable,
                                                    log=lambda line, **_: events.append(line))
        self.assertIsNone(summary)
        self.assertEqual(sent, [['part-00000.zip']])
        self.assertIn('atlas_archive_failed', events[-1])
        self.assertFalse((self.root / 'page-archive').exists())

    def test_a_page_with_no_published_tiles_publishes_nothing(self):
        self.plan = {'tiles': [{'id': '9_9'}]}
        publish = mock.Mock()
        self.assertIsNone(self.write(publish))
        publish.assert_not_called()


class RunLoopLayoutTests(unittest.TestCase):
    """A page that finishes: v3 by default exactly as before; v4 also writes its archive."""

    def run_one_page(self, environ):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        args = SimpleNamespace(budget_minutes=600, min_page_minutes=10, max_pages=1, seeds=atlas_page.SEEDS,
                               repo='test/repo', work=work.name, hf_python=None)
        plan = {'tiles': [{'id': '1_1'}], 'frame': {'vertical_offset_m': 0}, 'water': 'w', 'terrain': 't', 'cover': 'c', 'canopy': 'k', 'colour': 's'}
        ledgers = []
        archive = {'path': 'tiles/atlas/v4/ec2/x/index.json', 'sha256': 'f' * 64, 'tiles': 1, 'bytes': 9,
                   'parts': 1}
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
        self.assertEqual(set(entry), {'state', 'tiles', 'failed_stages', 'water', 'terrain', 'cover', 'canopy', 'colour', 'updated_utc', 'first_built_utc'})

    def test_v4_run_writes_the_archive_and_records_it(self):
        entry, write, _ = self.run_one_page({atlas_page.LAYOUT_ENV: 'v4'})
        write.assert_called_once()
        self.assertEqual(entry['state'], 'complete')
        self.assertEqual(entry['archive'], {'path': 'tiles/atlas/v4/ec2/x/index.json', 'sha256': 'f' * 64,
                                            'tiles': 1, 'bytes': 9, 'parts': 1})
        self.assertEqual(entry['terrain'], 't')  # no terrain-version change: finished pages are not made stale

    def test_a_bad_layout_stops_the_run_before_any_page(self):
        with self.assertRaises(ValueError):
            self.run_one_page({atlas_page.LAYOUT_ENV: 'v9'})


class ArchiveCommandTests(unittest.TestCase):
    """atlas_page.py archive: one finished page's v4 parts from its published v3 tiles, no build."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.address = atlas.address_for(*SF)
        self.dataset = FakeDataset(self.address, fixture_tiles())
        self.plan = {'tiles': [{'id': '3_4'}, {'id': '12_4'}]}
        self.work = (Path(self.tmp.name) / 'work').resolve()

    def archive(self, ledger_state, plan):
        root = atlas_page.page_root(self.address)
        ledger = {'pages': {self.address.id: {'state': ledger_state}}} if ledger_state else {'pages': {}}
        published = {atlas_page.LEDGER: ledger, f'{root}/plan.json': plan}
        commits, self.events = [], []

        def publish(src, dest, **_):
            self.assertTrue(Path(src).resolve().is_relative_to(self.work), src)
            commits.append((dest, sorted(p.name for p in Path(src).iterdir())))
        with mock.patch.object(atlas_page, 'reader', return_value=self.dataset), \
                mock.patch.object(atlas_page, 'read_json', side_effect=lambda _, path: published.get(path)), \
                mock.patch.object(atlas_page, 'publish', side_effect=publish), \
                mock.patch.object(atlas_page, 'save_ledger') as save_ledger, \
                mock.patch.object(atlas_page, 'BATCH_ARCHIVE_MIN_FREE', 0):
            code = atlas_page.archive_page(SimpleNamespace(page=self.address.id, repo='test/repo', work=self.work),
                                           log=lambda line, **_: self.events.append(line))
        save_ledger.assert_not_called()
        return code, commits

    def test_a_finished_page_publishes_its_parts_then_its_index_and_cleans_up(self):
        code, commits = self.archive('complete', self.plan)
        root = atlas_page.page_archive_root(self.address)
        self.assertEqual(code, 0, self.events)
        self.assertEqual(commits, [(root, ['part-00000.zip']), (root, ['index.json'])])
        self.assertFalse(self.work.exists())

    def test_an_unfinished_or_unknown_page_is_refused_before_anything_is_written(self):
        for state in ('active', None):
            code, commits = self.archive(state, self.plan)
            self.assertEqual(code, 2)
            self.assertEqual(commits, [])

    def test_a_page_without_a_published_plan_is_refused(self):
        code, commits = self.archive('complete', None)
        self.assertEqual((code, commits), (2, []))

    def test_the_command_is_on_the_parser(self):
        args = atlas_page.build_parser().parse_args(['archive', '--page', 'ec2/x-1133/z-605'])
        self.assertEqual((args.command, args.page), ('archive', 'ec2/x-1133/z-605'))


if __name__ == '__main__':
    unittest.main()
