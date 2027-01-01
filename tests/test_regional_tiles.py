"""tiles/v2 packaging and the one-pass tile lifecycle against a fake Hugging Face Hub."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from regional_fixtures import (PAGE, FRAME, FakeHub, REPO, fake_tile_pass, make_ctx, plan_for, reader_for, region,  # noqa: E402
                               write_templates)
import hf_store as hs  # noqa: E402
import regional_cache  # noqa: E402
import regional_tiles  # noqa: E402
import regional_generate as rg  # noqa: E402
import regional_tiles as rt  # noqa: E402
from tile_jobs import Journal  # noqa: E402
from hf_store import DiskGuardError  # noqa: E402
from region_pack import unpack  # noqa: E402

LOCAL = ('/Users/', '/private/', '/var/', '/tmp/', '/Volumes/')


def strings(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)
    elif isinstance(value, str):
        yield value


class PackagingTests(unittest.TestCase):
    def test_receipts_name_dataset_paths_and_published_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'gen' / '3_-4'
            cache = Path(directory) / 'cache'
            receipts, delivered, lq = fake_tile_pass('3_-4', root, cache)
            package = rt.package_tile({'id': '3_-4', 'size': 512}, root, receipts=receipts, delivered=delivered, lq=lq,
                                      plan_sha256='p' * 64, frame_sha256='f' * 64, generator={'revision': 'abc'},
                                      prefixes={cache: 'cache:'})
            paths = {item['path'] for item in package.items}
            base = 'tiles/v2/3_-4'
            self.assertEqual(paths, {f'{base}/tile.json', f'{base}/region/r.3.-4.mcp', f'{base}/earthcraft.json',
                                     f'{base}/lq/region/r.3.-4.mcp', f'{base}/lq/earthcraft.json',
                                     f'{base}/receipts/sources.json', f'{base}/receipts/geometry.json',
                                     f'{base}/receipts/appearance.json'})
            appearance = json.loads((package.directory / 'receipts/appearance.json').read_text())
            geometry = json.loads((package.directory / 'receipts/geometry.json').read_text())
            sources = json.loads((package.directory / 'receipts/sources.json').read_text())
            self.assertEqual(appearance['world'], base)
            self.assertEqual(geometry['world'], base + '/lq')
            self.assertEqual(sources['inputs'], 'gen:3_-4/sources')
            self.assertEqual(appearance['scan_source']['dtm']['cache'], 'cache:arcgrid/Lake/dtm')
            published = (package.directory / 'earthcraft.json').read_bytes()
            self.assertEqual(appearance['world_manifest_sha256'], hashlib.sha256(published).hexdigest())
            self.assertNotEqual(appearance['generated_world_manifest_sha256'], appearance['world_manifest_sha256'])
            world = json.loads(published)
            self.assertEqual(world['source']['elevation_assets'][0]['cache_path'], 'cache:terrain/15-1-2.png')
            self.assertEqual(world['dem_path'], 'gen:3_-4/sources/elevation.tif')
            manifest = json.loads((package.directory / 'tile.json').read_text())
            self.assertEqual(manifest['quality'], 'scan-roof')
            self.assertEqual(manifest['delivered_receipt'], 'appearance')
            for path in package.directory.rglob('*.json'):
                for text in strings(json.loads(path.read_text())):
                    self.assertFalse(any(marker in text for marker in LOCAL), (path.name, text))
            # Published packed; unpacking rebuilds the exact .mca the receipt hashes.
            region_file = package.directory / 'region/r.3.-4.mcp'
            rebuilt = unpack(region_file.read_bytes())
            self.assertEqual(hashlib.sha256(rebuilt).hexdigest(), appearance['regions']['r.3.-4.mca'])
            self.assertEqual(rebuilt, (delivered / 'region/r.3.-4.mca').read_bytes())
            entry = next(f for f in manifest['files'] if f['role'] == 'region')
            self.assertEqual(entry['decoded'], {'file': 'r.3.-4.mca', 'sha256': appearance['regions']['r.3.-4.mca'],
                                                'bytes': len(rebuilt), 'encoding': rt.REGION_ENCODING})
            self.assertLess(entry['bytes'], len(rebuilt))
            self.assertEqual(manifest['baselines'][-1]['region'], f'{base}/lq/region/r.3.-4.mcp')

    def test_failure_notes_carry_no_local_path(self):
        # An appearance failure message once named the client jar under the runner's home directory.
        message = ("[Errno 2] No such file or directory: "
                   "'/home/runner/Library/Application Support/minecraft/versions/1.21.10/1.21.10.jar'")
        for text in (message, message[:80], 'read /root/work/a b.las and "/tmp/x y/z.json" then /Users/u/'):
            for home in ('/home/runner', '/root'):
                redacted = rt.redact_local_paths(text, home=home)
                rt.assert_portable([redacted], 'notes', home=home)
        self.assertEqual(rt.redact_local_paths(message, home='/home/runner'),
                         "[Errno 2] No such file or directory: '<local>/1.21.10.jar'")
        self.assertEqual(rt.redact_local_paths('ok cache:terrain/x https://example.invalid/var/x'),
                         'ok cache:terrain/x https://example.invalid/var/x')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / '0_0'
            receipts, delivered, _ = fake_tile_pass('0_0', root, Path(directory) / 'cache', scan=False)
            note = f'appearance failed: FileNotFoundError: {message}'
            package = rt.package_tile({'id': '0_0'}, root, receipts=receipts, delivered=delivered, plan_sha256='p',
                                      frame_sha256='f', generator={}, prefixes={Path(directory) / 'cache': 'cache:'},
                                      notes=[note, f'at {Path.home()}/x.json'])
            self.assertEqual(package.manifest['notes'][0],
                             "appearance failed: FileNotFoundError: [Errno 2] No such file or directory: "
                             "'<local>/1.21.10.jar'")
            self.assertEqual(package.manifest['notes'][1], 'at <local>/x.json')

    def test_gate_refuses_unmapped_local_paths_and_foreign_regions(self):
        with self.assertRaisesRegex(ValueError, 'Local path left'):
            rt.assert_portable({'note': 'read from /Volumes/External/Earthcraft/x'}, 'receipt')
        rt.assert_portable({'url': 'https://example.invalid/var/tmp/x', 'wkt': 'PROJCRS["x"]'}, 'receipt')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / '0_0'
            receipts, delivered, _ = fake_tile_pass('0_0', root, Path(directory) / 'cache', scan=False)
            receipts['geometry']['note'] = '/Users/someone/elsewhere/file'
            with self.assertRaisesRegex(ValueError, 'Local path left'):
                rt.package_tile({'id': '0_0'}, root, receipts=receipts, delivered=delivered, plan_sha256='p',
                                frame_sha256='f', generator={})
            with self.assertRaisesRegex(ValueError, 'coordinates differ'):
                rt.audit_region(region(1, 0), 0, 0)


class LifecycleTests(unittest.TestCase):
    """claim -> one pass -> package -> verified commit -> journal with dataset evidence -> scratch deleted."""

    def setUp(self):
        self.addCleanup(regional_tiles.set_prefix, regional_tiles.PREFIX)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.control = self.root / 'control'
        self.control.mkdir()
        self.plan = plan_for(['0_0', '1_0'])
        (self.control / 'plan.json').write_text(json.dumps(self.plan))
        self.frame = self.root / 'frame.json'
        self.frame.write_text(json.dumps(FRAME))
        self.hub = FakeHub()
        self.hub.add_repo(REPO, {'README.md': b'card'})
        for number in range(2, hs.CURRENT_WRITE_SHARD):
            self.hub.add_repo(hs.shard_repo(REPO, number), {})
        self.hub.add_repo(hs.CURRENT_WRITE_REPO, {'README.md': b'current'})
        self.ctx = make_ctx(self.root / 'hf', self.hub)
        self.store = hs.StoreClient(ctx=self.ctx)
        write_templates(self.control / 'templates')
        jar = patch('material_router.texture_colors', return_value={})  # no Minecraft client JAR in CI
        jar.start()
        self.addCleanup(jar.stop)

    def tearDown(self):
        regional_cache.activate(None)
        os.environ.pop('EARTHCRAFT_WORLD_TEMPLATES', None)
        self.tmp.cleanup()

    def args(self, *extra):
        return rg.build_parser().parse_args(['--control', str(self.control), '--frame', str(self.frame), '--scratch',
                                             str(self.root / 'scratch'), '--min-free', '0', '--source-revision',
                                             'test-rev', '--batch-tiles', '2', *extra])

    def fake_generate(self, tile, job, root, ctx, phase=None):
        regional_cache.admit(ctx['cache_root'] / 'terrain' / '15-1-2.png', 10)
        (ctx['cache_root'] / 'terrain').mkdir(parents=True, exist_ok=True)
        (ctx['cache_root'] / 'terrain' / '15-1-2.png').write_bytes(b'png')
        receipts, delivered, lq = fake_tile_pass(tile['id'], root, ctx['cache_root'])
        return receipts, {}, delivered, lq

    def test_one_pass_publishes_verifies_records_dataset_evidence_and_cleans_scratch(self):
        with patch('regional_generate.generate_tile', self.fake_generate):
            code = rg.Worker(self.args(), reader=reader_for(self.hub), store=self.store).run()
        self.assertEqual(code, 0)
        files = self.hub.repos[hs.CURRENT_WRITE_REPO]['files']
        for tile in ('0_0', '1_0'):
            rx = tile.split('_')[0]
            self.assertIn(f'{PAGE}/{tile}/region/r.{rx}.0.mcp', files)
            self.assertIn(f'{PAGE}/{tile}/lq/region/r.{rx}.0.mcp', files)
            self.assertIn(f'{PAGE}/{tile}/tile.json', files)
        self.assertEqual(len(self.hub.commits), 1, 'two tiles share one commit')
        with sqlite3.connect(self.control / 'jobs.sqlite') as db:
            rows = db.execute('SELECT tile,stage,state,evidence,evidence_sha256,evidence_commit FROM jobs '
                              'WHERE stage<3 ORDER BY tile,stage').fetchall()
        for tile, stage, state, evidence, digest, commit in rows:
            name = ('sources', 'geometry', 'appearance')[stage]
            self.assertEqual(state, 'complete')
            self.assertEqual(evidence, f'{PAGE}/{tile}/receipts/{name}.json')
            self.assertEqual(digest, hashlib.sha256(files[evidence]).hexdigest())
            self.assertEqual(commit, self.hub.commits[0]['oid'])
        gen = self.root / 'scratch' / 'gen'
        self.assertEqual(sorted(p.name for p in gen.iterdir()), [], 'per-tile and hf scratch are deleted')
        for path, data in files.items():
            if path.endswith('.json'):
                text = data.decode()
                self.assertFalse(any(marker in text for marker in LOCAL), path)
        manifest = json.loads(files[f'{PAGE}/0_0/tile.json'])
        self.assertEqual(manifest['generator']['revision'], 'test-rev')
        self.assertEqual(manifest['plan_sha256'], rg.digest(self.plan))

    def test_a_tile_already_on_the_hub_is_adopted_not_regenerated(self):
        with patch('regional_generate.generate_tile', self.fake_generate):
            rg.Worker(self.args('--tiles', '0_0'), reader=reader_for(self.hub), store=self.store).run()
        journal = Journal(self.control / 'jobs.sqlite', self.plan)
        journal.db.execute("UPDATE jobs SET state='pending',evidence=NULL,evidence_sha256=NULL WHERE tile='0_0'")
        journal.close()
        commits = len(self.hub.commits)
        with patch('regional_generate.generate_tile', side_effect=AssertionError('regenerated')):
            rg.Worker(self.args('--tiles', '0_0'), reader=reader_for(self.hub), store=self.store).run()
        self.assertEqual(len(self.hub.commits), commits)
        with sqlite3.connect(self.control / 'jobs.sqlite') as db:
            states = db.execute("SELECT state,evidence_commit FROM jobs WHERE tile='0_0' AND stage<3").fetchall()
        self.assertTrue(all(state == 'complete' and commit.startswith('adopted@') for state, commit in states))

    def test_a_tile_reopened_to_rebuild_is_regenerated_not_adopted(self):
        with patch('regional_generate.generate_tile', self.fake_generate):
            rg.Worker(self.args('--tiles', '0_0'), reader=reader_for(self.hub), store=self.store).run()
        journal = Journal(self.control / 'jobs.sqlite', self.plan)
        self.assertEqual(journal.reopen_stage(2, tiles=['0_0']), 1)
        journal.close()
        calls = []
        with patch('regional_generate.generate_tile', lambda tile, *a, **k: calls.append(tile['id']) or self.fake_generate(tile, *a, **k)):
            rg.Worker(self.args('--tiles', '0_0', '--lane', 'quality'), reader=reader_for(self.hub), store=self.store).run()
        self.assertEqual(calls, ['0_0'])
        with sqlite3.connect(self.control / 'jobs.sqlite') as db:
            row = db.execute("SELECT state,evidence_commit,rebuild FROM jobs WHERE tile='0_0' AND stage=2").fetchone()
        self.assertEqual((row[0], row[1].startswith('adopted@'), row[2]), ('complete', False, 0))

    def test_disk_guard_pauses_a_tile_instead_of_failing_it(self):
        def floor(*_args):
            raise DiskGuardError('Free-space floor refuses cache x: 1 B free')
        with patch('regional_generate.generate_tile', floor):
            code = rg.Worker(self.args('--no-wait', '--tiles', '0_0'), reader=reader_for(self.hub),
                             store=self.store).run()
        self.assertEqual(code, 0)
        with sqlite3.connect(self.control / 'jobs.sqlite') as db:
            rows = db.execute("SELECT state,not_before,defer_reason FROM jobs WHERE tile='0_0' AND stage<3").fetchall()
        self.assertTrue(all(state == 'pending' and not_before > 0 and 'floor' in reason for state, not_before, reason in rows))
        self.assertFalse((self.control / 'failures').exists())
        self.assertEqual(self.hub.commits, [])

    def test_a_tile_that_outgrows_the_cache_fails_explicitly_and_the_queue_moves_on(self):
        calls = []

        def generate(tile, job, root, ctx, phase=None):
            calls.append(tile['id'])
            if tile['id'] == '0_0':
                raise regional_cache.CacheCapacityError('Cache cap refuses: pinned + x > cap')
            return self.fake_generate(tile, job, root, ctx)
        with patch('regional_generate.generate_tile', generate):
            rg.Worker(self.args(), reader=reader_for(self.hub), store=self.store).run()
        self.assertEqual(calls, ['0_0', '1_0'])
        with sqlite3.connect(self.control / 'jobs.sqlite') as db:
            states = dict(db.execute("SELECT stage,state FROM jobs WHERE tile='0_0'").fetchall())
        self.assertEqual((states[0], states[1], states[2]), ('failed', 'pending', 'pending'))
        receipt = json.loads(next((self.control / 'failures').iterdir()).read_text())
        self.assertEqual(receipt['error_type'], 'CacheCapacityError')
        self.assertIn(f'{PAGE}/1_0/tile.json', self.hub.repos[hs.CURRENT_WRITE_REPO]['files'])


class JournalTileClaimTests(unittest.TestCase):
    def test_lq_lane_defers_appearance_and_auto_lane_is_base_first(self):
        from regional_generate import claim_next
        with tempfile.TemporaryDirectory() as directory:
            journal = Journal(Path(directory) / 'jobs.sqlite', plan_for(['0_0', '1_0']))
            journal.db.execute("UPDATE jobs SET state='complete',evidence='tiles/v2/1_0/r.json',evidence_sha256='x' "
                               "WHERE tile='1_0' AND stage IN (0,1)")
            first = claim_next(journal, 'w', 'auto', shard=None)
            self.assertEqual((first['tile'], first['lane'], first['stages']), ('0_0', 'lq', ['sources', 'geometry']))
            state = journal.db.execute("SELECT state FROM jobs WHERE tile='0_0' AND stage=2").fetchone()[0]
            self.assertEqual(state, 'pending')
            second = claim_next(journal, 'w', 'auto', shard=None)
            self.assertEqual((second['tile'], second['lane'], second['stages']), ('1_0', 'scans', ['appearance']))
            self.assertIsNone(claim_next(journal, 'w', 'auto', shard=None))
            journal.close()

    def test_lanes_lease_whole_tiles_and_accept_lost_legacy_receipts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan = plan_for(['0_0', '1_0'])
            journal = Journal(root / 'jobs.sqlite', plan)
            journal.db.execute("UPDATE jobs SET state='complete',evidence=?,evidence_sha256='x' WHERE tile='1_0' "
                               "AND stage IN (0,1)", ('/Volumes/Gone/tiles/1_0/receipt.json',))
            base = journal.claim_tile('w', 'base', now=100)
            self.assertEqual((base['tile'], base['stages']), ('0_0', ['sources', 'geometry', 'appearance']))
            self.assertIsNone(journal.claim_tile('w', 'base', now=100))
            scans = journal.claim_tile('w', 'scans', now=100)
            self.assertEqual((scans['tile'], scans['stages']), ('1_0', ['appearance']))
            self.assertEqual(scans['prior'], {'sources': 'legacy', 'geometry': 'legacy'})
            raw = json.dumps({'tile': '1_0', 'stage': 'appearance', 'result': 'pass'}).encode()
            with self.assertRaisesRegex(ValueError, 'Dataset evidence'):
                journal.finish_remote(scans, 'appearance', str(root / 'local.json'), raw, 'c', now=101)
            journal.finish_remote(scans, 'appearance', 'tiles/v2/1_0/receipts/appearance.json', raw, 'c1', now=101)
            row = journal.db.execute("SELECT state,evidence,evidence_commit FROM jobs WHERE tile='1_0' AND stage=2").fetchone()
            self.assertEqual(tuple(row), ('complete', 'tiles/v2/1_0/receipts/appearance.json', 'c1'))
            with self.assertRaisesRegex(ValueError, 'Stale or expired'):
                journal.finish_remote(base, 'sources', 'tiles/v2/0_0/receipts/sources.json',
                                      json.dumps({'tile': '0_0', 'stage': 'sources', 'result': 'pass'}).encode(), 'c',
                                      now=100 + 7200)
            journal.close()


if __name__ == '__main__':
    unittest.main()


class AttributionTests(unittest.TestCase):
    """Earth tiles credit only the sources their receipts name; Chicago keeps its full list."""

    def sources(self, prefix, text):
        import regional_tiles
        old = regional_tiles.PREFIX
        regional_tiles.set_prefix(prefix)
        try:
            return [entry['source'] for entry in regional_tiles.attribution(text)]
        finally:
            regional_tiles.set_prefix(old)

    def test_earth_tile_without_scans(self):
        names = self.sources('tiles/atlas/v3/ec1/b0865/c0309', '"cover_source": "ESA WorldCover 2021 v200 (10 m)"')
        self.assertIn('ESA WorldCover 2021 v200 (land cover)', names)
        self.assertFalse(any(n.startswith(('USGS 3D', 'Illinois', 'USDA NAIP')) for n in names))
        self.assertIn('OpenStreetMap contributors', names)

    def test_earth_tile_with_3dep_and_naip(self):
        names = self.sources('tiles/atlas/v3/ec1/b0865/c0309', 'USGS 3DEP CA_SanFrancisco_1_B23; USDA NAIP via USGS')
        self.assertTrue(any(n.startswith('USGS 3D') for n in names))
        self.assertTrue(any(n.startswith('USDA NAIP') for n in names))
        self.assertFalse(any(n.startswith('Illinois') for n in names))

    def test_chicago_keeps_illinois(self):
        self.assertTrue(any(n.startswith('Illinois') for n in self.sources('tiles/v2', '')))
