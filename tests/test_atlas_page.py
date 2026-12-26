"""Atlas pages: addressing, placement, page order, planning and Overture tag mapping (offline)."""
import json
import os
from pathlib import Path
import sys
import sqlite3
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import atlas_page  # noqa: E402
import atlas_canopy  # noqa: E402
import atlas_colour  # noqa: E402
import atlas_cover  # noqa: E402
import atlas_water  # noqa: E402
import global_projection as atlas  # noqa: E402
import overture_ways  # noqa: E402
import regional_tiles  # noqa: E402

SF = (-122.4194, 37.7749)


class AtlasPageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_one_version_contract(self):
        # The site reads the same versions the runner builds with; tile manifests declare the same keys.
        module = (Path(__file__).resolve().parents[1] / 'dashboard/atlas-versions.mjs').read_text()
        site = json.loads(module.split('VERSIONS=Object.freeze(', 1)[1].split(');', 1)[0])
        boxes = json.loads(module.split('LIDAR_BOXES=Object.freeze(', 1)[1].split(');', 1)[0])
        import regional_point_catalog
        self.assertEqual({k: tuple(v) for k, v in boxes.items()}, regional_point_catalog.STATE_BOXES,
                         'copy regional_point_catalog.STATE_BOXES into dashboard/atlas-versions.mjs')
        self.assertEqual(site, atlas_page.versions(), 'copy atlas_page.py versions into dashboard/atlas-versions.mjs')
        self.assertEqual(sorted(atlas_page.versions()), sorted(regional_tiles.LAYER_KEYS))
        self.assertEqual(atlas_page.stale_parts(atlas_page.versions()), [])
        self.assertEqual(atlas_page.stale_parts({**atlas_page.versions(), 'canopy': None, 'terrain': 'bilinear-v1'}),
                         ['canopy', 'terrain'])

    def test_parse_page_forms_agree(self):
        address = atlas.address_for(*SF)
        self.assertEqual(atlas_page.parse_page(address.id), address)
        self.assertEqual(atlas_page.parse_page(address.id.removeprefix('ec2/')), address)
        with self.assertRaises(ValueError):
            atlas_page.parse_page('ec2/x9999/z0')

    def test_page_root_is_an_accepted_tile_root(self):
        root = atlas_page.page_root(atlas.address_for(*SF))
        self.assertEqual(root, 'tiles/atlas/v3/ec2/x-1133/z-605')
        try:
            self.assertEqual(regional_tiles.set_prefix(root), root)
            self.assertEqual(regional_tiles.tile_prefix('3_4'), root + '/3_4')
            with self.assertRaises(ValueError):
                regional_tiles.set_prefix('tiles/other')
        finally:
            regional_tiles.set_prefix('tiles/v2')
        self.assertEqual(regional_tiles.tile_prefix('3_4'), 'tiles/v2/3_4')

    def test_page_order_starts_at_the_first_seed_and_never_repeats(self):
        seeds = [('sf', *SF), ('nyc', -74.0060, 40.7128)]
        pages = list(atlas_page.page_order(seeds, max_ring=2))
        self.assertEqual(pages[0], atlas.address_for(*SF))
        self.assertEqual(pages[1], atlas.address_for(-74.0060, 40.7128))
        self.assertEqual(len(pages), len(set(pages)))
        self.assertEqual(len(pages), 2 * 25)

    def test_next_pages_skip_finished_ones(self):
        seeds = [('sf', *SF)]
        first = atlas.address_for(*SF)
        ledger = {'pages': {first.id: {'state': 'complete', 'water': atlas_water.VERSION, 'terrain': atlas_page.TERRAIN_VERSION, 'cover': atlas_cover.VERSION, 'canopy': atlas_canopy.VERSION, 'colour': atlas_colour.VERSION}}}
        self.assertNotEqual(atlas_page.next_pages(ledger, seeds, 1)[0], first)
        ledger['pages'][first.id]['state'] = 'active'
        self.assertEqual(atlas_page.next_pages(ledger, seeds, 1)[0], first)

    def test_new_ground_comes_before_rebuilding_old_pages(self):
        seeds, first = [('sf', *SF)], atlas.address_for(*SF)
        ledger = {'pages': {first.id: {'state': 'complete', 'terrain': 'old'}}}
        fresh = atlas_page.next_pages(ledger, seeds, 1)[0]
        self.assertNotEqual(fresh, first)
        breadth = {'pages': {fresh.id: {'state': 'complete'}}}  # built by the other lane: not new either
        self.assertNotIn(atlas_page.next_pages(ledger, seeds, 1, breadth)[0], (first, fresh))
        with mock.patch.object(atlas_page, 'page_order', return_value=[first, fresh]):
            self.assertEqual(atlas_page.next_pages(ledger, seeds, 5), [fresh, first])

    def test_the_generator_waits_for_a_page_the_adapter_failed(self):
        seeds, first = [('sf', *SF)], atlas.address_for(*SF)
        ledger = {'pages': {first.id: {'state': 'failed', 'reason': 'ValueError: bad source'}}}
        self.assertNotEqual(atlas_page.next_pages(ledger, seeds, 1)[0], first)
        # A visitor's plan request must not publish a plan to build it from either.
        args = mock.Mock(page=first.id, repo='r', dry_run=None, lonlat=None, work=str(self.cache))
        with mock.patch.object(atlas_page, 'reader'), mock.patch.object(atlas_page, 'read_json', return_value=ledger), \
                mock.patch.object(atlas_page, 'prepare_page', return_value=({'tiles': []}, None)) as planned:
            atlas_page.prepare(args, log=lambda *a, **k: None)
        planned.assert_not_called()

    def test_first_built_survives_a_rebuild(self):
        page, ledger = atlas.address_for(*SF), {}
        atlas_page.record_page(ledger, page, {'state': 'active'})
        self.assertNotIn('first_built_utc', ledger['pages'][page.id])
        atlas_page.record_page(ledger, page, {'state': 'complete'})
        built = ledger['pages'][page.id]['first_built_utc']
        with mock.patch.object(atlas_page, 'utc_now', return_value='later'):
            atlas_page.record_page(ledger, page, {'state': 'active'})
            atlas_page.record_page(ledger, page, {'state': 'complete'})
        self.assertEqual(ledger['pages'][page.id]['first_built_utc'], built)
        old = {'pages': {page.id: {'state': 'complete'}}}  # finished before the field existed: not new ground
        atlas_page.record_page(old, page, {'state': 'complete'})
        self.assertIsNone(old['pages'][page.id]['first_built_utc'])

    def test_pages_built_before_the_terrain_model_are_reselected_for_rebuild(self):
        seeds = [('sf', *SF)]
        first = atlas.address_for(*SF)
        for entry in ({'state': 'complete', 'water': atlas_water.VERSION},
                      {'state': 'complete', 'water': 'sea-level-v1', 'terrain': 'old'}):
            self.assertFalse(atlas_page.done(entry))
        entry = {'state': 'complete', 'water': atlas_water.VERSION, 'terrain': atlas_page.TERRAIN_VERSION, 'cover': atlas_cover.VERSION, 'canopy': atlas_canopy.VERSION, 'colour': atlas_colour.VERSION}
        self.assertNotEqual(atlas_page.next_pages({'pages': {first.id: entry}}, seeds, 1)[0], first)

    def test_pages_built_before_land_cover_are_reselected_for_rebuild(self):
        entry = {'state': 'complete', 'water': atlas_water.VERSION, 'terrain': atlas_page.TERRAIN_VERSION}
        self.assertFalse(atlas_page.done(entry))

    def test_pages_built_before_canopy_trees_are_reselected_for_rebuild(self):
        entry = {'state': 'complete', 'water': atlas_water.VERSION, 'terrain': atlas_page.TERRAIN_VERSION,
                 'cover': atlas_cover.VERSION}
        self.assertFalse(atlas_page.done(entry))
        self.assertTrue(atlas_page.done({**entry, 'canopy': atlas_canopy.VERSION, 'colour': atlas_colour.VERSION}))

    def test_finished_pages_are_not_reselected_for_a_newer_water_model(self):
        seeds = [('sf', *SF)]
        first = atlas.address_for(*SF)
        ledger = {'pages': {first.id: {'state': 'complete', 'water': 'sea-level-v1', 'terrain': atlas_page.TERRAIN_VERSION, 'cover': atlas_cover.VERSION, 'canopy': atlas_canopy.VERSION, 'colour': atlas_colour.VERSION}}}
        self.assertNotEqual(atlas_page.next_pages(ledger, seeds, 1)[0], first)
        ledger['pages'][first.id]['state'] = 'active'                     # an unfinished page is still taken
        self.assertEqual(atlas_page.next_pages(ledger, seeds, 1)[0], first)

    def test_plan_page_builds_land_tiles_on_the_sea_level_datum(self):
        def fake_samples(lon, lat, candidates, cache):
            # west half land (0..120 m), east half sea
            return {t['id']: ((0.0, 120.0) if t['tx'] < middle else (-40.0, -5.0)) for t in candidates}
        address = atlas.address_for(*SF)
        middle = address.x * 32 + 17
        with mock.patch.object(atlas_page, 'sample_tiles', fake_samples):
            plan, skip = atlas_page.plan_page(address, self.cache, seed=SF)
        self.assertIsNone(skip)
        self.assertEqual(plan['tile_prefix'], atlas_page.page_root(address))
        self.assertEqual(plan['indexes'], {'ways': ['overture-ways'], 'footprints': None})
        self.assertTrue(all(tile['tx'] < middle for tile in plan['tiles']))   # sea tiles: Minecraft generates them
        self.assertEqual(plan['water'], atlas_water.VERSION)
        frame = plan['frame']
        self.assertEqual(frame['vertical_offset_m'], 0)                    # y = metres above sea level
        self.assertEqual((frame['dimension_min_y'], frame['dimension_height']), (-2032, 4064))
        self.assertEqual(frame['unbuilt_fill'], 'ocean-v1')
        self.assertEqual(plan['sea_level_y'], 0)
        self.assertGreater(plan['atlas']['terrain_sample']['sea_tiles_generated_by_minecraft'], 0)
        self.assertEqual((frame['west'], frame['north']), (0, 0))           # the grid itself: a page has no frame
        tile = plan['tiles'][0]
        self.assertEqual(tile['west'], frame['west'] + tile['tx'] * 512)
        self.assertEqual(tile['north'], frame['north'] - tile['tz'] * 512)
        self.assertEqual(plan['tiles'], sorted(plan['tiles'], key=lambda t: (t['priority'], t['id'])))

    def test_every_page_shares_one_datum(self):
        address = atlas.address_for(*SF)
        for low, high in ((0.0, 80.0), (1500.0, 1700.0), (-3000.0, 300.0)):
            fake = lambda lon, lat, c, cache: {t['id']: (low, high) for t in c}
            with mock.patch.object(atlas_page, 'sample_tiles', fake):
                plan, skip = atlas_page.plan_page(address, self.cache)
            self.assertIsNone(skip)
            self.assertEqual(plan['frame']['vertical_offset_m'], 0)

    def test_plan_page_skips_open_water_and_defers_high_relief(self):
        address = atlas.address_for(*SF)
        with mock.patch.object(atlas_page, 'sample_tiles', lambda lon, lat, c, cache: {t['id']: (-900.0, -50.0) for t in c}):
            plan, skip = atlas_page.plan_page(address, self.cache)
        self.assertIsNone(plan)
        self.assertEqual(skip['state'], 'sea')
        self.assertIn('sea', atlas_page.DONE_STATES)
        with mock.patch.object(atlas_page, 'sample_tiles', lambda lon, lat, c, cache: {t['id']: (100.0, 4500.0) for t in c}):
            plan, skip = atlas_page.plan_page(address, self.cache)
        self.assertIsNone(plan)
        self.assertEqual(skip['state'], 'deferred')
        self.assertIn('more than one layer', skip['reason'])

    def test_high_pages_are_appended_upward_in_a_raised_layer(self):
        address = atlas.address_for(*SF)
        cases = {(0.0, 1700.0): 0, (2202.0, 2446.0): 1, (2243.0, 3925.0): 2, (7000.0, 8849.0): 4}
        for (low, high), layer in cases.items():
            fake = lambda lon, lat, c, cache: {t['id']: (low, high) for t in c}
            with mock.patch.object(atlas_page, 'sample_tiles', fake):
                plan, skip = atlas_page.plan_page(address, self.cache)
            self.assertIsNone(skip, (low, high))
            frame = plan['frame']
            self.assertEqual(frame['layer'], layer)
            self.assertEqual(frame['vertical_offset_m'], -2048 * layer)   # 1 block = 1 m, one datum per layer
            self.assertEqual((frame['dimension_min_y'], frame['dimension_height']), (-2032, 4064))
            top = frame['dimension_min_y'] + frame['dimension_height'] - 2
            self.assertLess(high + frame['vertical_offset_m'] + atlas_page.BUILDING_HEADROOM_M, top)
            if layer:
                self.assertGreater(low + frame['vertical_offset_m'], frame['dimension_min_y'])
                self.assertIsNone(frame['unbuilt_fill'])                  # no sea above sea level
                self.assertEqual(frame['dimension'], f'earthcraft:layer_{layer}')
                self.assertEqual(plan['layer']['save_dir'], f'dimensions/earthcraft/layer_{layer}')
            else:
                self.assertEqual(frame['unbuilt_fill'], 'ocean-v1')
                self.assertEqual(plan['layer']['save_dir'], '.')

    def test_pages_deferred_for_height_are_retried(self):
        old = {'state': 'deferred', 'reason': 'ground up to 3203 m does not fit under y 2030 at '
                                              '1 block = 1 m with 200 m building headroom'}
        self.assertFalse(atlas_page.done(old))
        self.assertTrue(atlas_page.done({'state': 'deferred', 'reason': 'polar page: the terrain source stops'}))
        self.assertTrue(atlas_page.done({'state': 'complete', 'terrain': atlas_page.TERRAIN_VERSION, 'cover': atlas_cover.VERSION, 'canopy': atlas_canopy.VERSION, 'colour': atlas_colour.VERSION}))
        first = atlas_page.next_pages({}, atlas_page.load_seeds(atlas_page.SEEDS), 1)[0]
        self.assertEqual(atlas_page.next_pages({'pages': {first.id: old}}, atlas_page.load_seeds(atlas_page.SEEDS), 1),
                         [first])

    def test_polar_pages_are_deferred(self):
        plan, skip = atlas_page.plan_page(atlas.address_for(10.0, 88.0), self.cache)
        self.assertIsNone(plan)
        self.assertEqual(skip['state'], 'deferred')


class VisitorPlanTests(unittest.TestCase):
    """plan-page.yml: a visitor's page is planned once, and planned again when its plan predates the layers."""

    def run_prepare(self, plan):
        address = atlas_page.parse_page('ec2/x-931/z-621')
        files = {f'{atlas_page.page_root(address)}/plan.json': json.dumps(plan)} if plan else {}

        class Dataset:
            def info(self, paths):
                return [p for p in paths if p in files]

            def read(self, path, limit=None):
                if path not in files:
                    raise FileNotFoundError(path)
                return files[path]

        args = mock.Mock(page=address.id, lonlat=None, dry_run=None, repo='r', work=tempfile.mkdtemp())
        with mock.patch.object(atlas_page, 'reader', return_value=Dataset()), \
                mock.patch.object(atlas_page, 'prepare_page', return_value=({}, None)) as prepare_page:
            atlas_page.prepare(args, log=lambda *a, **k: None)
        return prepare_page.called

    def test_a_current_plan_is_kept_and_a_stale_one_upgraded(self):
        current = {**atlas_page.versions(), 'tiles': []}
        self.assertFalse(self.run_prepare(current))
        self.assertTrue(self.run_prepare({**current, 'canopy': None, 'colour': None, 'terrain': 'bilinear-v1'}))
        self.assertTrue(self.run_prepare(None))


class FullTilesTests(unittest.TestCase):
    """atlas_page.py full: chosen tiles of a planned page through the detail lane's generator."""

    def run_full(self, tiles, surveys=3, ledger=None):
        plan = {'tiles': [{'id': '1_12'}, {'id': '2_5'}]}
        args = mock.Mock(page='ec2/x-931/z-621', tiles=tiles, repo='r', work=tempfile.mkdtemp(), cache_cap='6GiB',
                         footprint_cap='14GiB', min_free='3GiB', tile_cap='4GiB')
        with mock.patch.object(atlas_page, 'reader'), mock.patch.object(atlas_page, 'read_json', return_value=ledger), \
                mock.patch.object(atlas_page, 'prepare_page', return_value=(plan, None)), \
                mock.patch.object(atlas_page, 'survey_hook', return_value={'surveys': surveys}), \
                mock.patch('clean_templates.fetch'), \
                mock.patch.object(atlas_page.subprocess, 'call', return_value=0) as call:
            code = atlas_page.full_tiles(args, log=lambda *a, **k: None)
        return code, call.call_args[0][0] if call.called else None

    def test_runs_the_detail_generator_on_the_chosen_tiles_only(self):
        _, command = self.run_full('2_5,1_12')
        self.assertIn('--tiles=1_12,2_5', command)   # one word: an id can start with a minus
        self.assertEqual(command[command.index('--lane') + 1], 'base')
        for flag in atlas_page.DETAIL_FLAGS:
            self.assertIn(flag, command)

    def test_a_page_the_adapter_failed_is_not_built(self):
        ledger = {'pages': {'ec2/x-931/z-621': {'state': 'failed'}}}
        self.assertEqual(self.run_full('1_12', ledger=ledger), (0, None))

    def test_no_lidar_publishes_nothing_and_unknown_tiles_are_refused(self):
        self.assertEqual(self.run_full('1_12', surveys=0), (0, None))
        with self.assertRaises(SystemExit):
            self.run_full('9_9')


class BreadthTests(unittest.TestCase):
    """Breadth jobs: pages past the runner's front, built off its ledger, recorded in the breadth ledger."""

    def dataset(self, files):
        class Dataset:
            def read(self, path, limit=None):
                if path not in files:
                    raise FileNotFoundError(path)
                return json.dumps(files[path])

            def info(self, paths):
                return {p: 1 for p in paths if p in files}
        return Dataset()

    def pick(self, ledger, breadth, skip, pages=3, share=(0, 1)):
        order = [atlas_page.parse_page(f'ec2/x101/z{1200 + i}') for i in range(10)]
        out = []
        with mock.patch.object(atlas_page, 'reader', return_value=self.dataset(
                {atlas_page.LEDGER: {'pages': ledger}, atlas_page.BREADTH_LEDGER: {'pages': breadth}})), \
                mock.patch.object(atlas_page, 'page_order', return_value=iter(order)), \
                mock.patch.object(atlas_page, 'load_seeds', return_value=[]), \
                mock.patch('builtins.print', side_effect=out.append):
            atlas_page.breadth_pick(mock.Mock(repo='r', seeds=None, skip=skip, pages=pages, share=share))
        return json.loads(out[0])

    def test_pick_leaves_the_runner_its_front_and_skips_pages_built_in_breadth(self):
        current = {'state': 'complete', **atlas_page.versions()}
        ledger = {'ec2/x101/z1200': current, 'ec2/x101/z1201': {'state': 'complete'}}  # z1201 is stale: rebuilt last
        breadth = {'ec2/x101/z1204': current, 'ec2/x101/z1205': {'state': 'partial', **atlas_page.versions()}}
        self.assertEqual(self.pick(ledger, breadth, skip=2),
                         ['ec2/x101/z1205', 'ec2/x101/z1206', 'ec2/x101/z1207'], 'the page left half built comes first')

    def test_pick_leaves_pages_the_adapter_failed(self):
        ledger = {'ec2/x101/z1200': {'state': 'failed'}, 'ec2/x101/z1201': {'state': 'failed'}}
        breadth = {'ec2/x101/z1201': {'state': 'partial', **atlas_page.versions()}}
        self.assertEqual(self.pick(ledger, breadth, skip=0, pages=2), ['ec2/x101/z1202', 'ec2/x101/z1203'])

    def test_builders_with_different_shares_never_pick_the_same_page(self):
        partial = {f'ec2/x101/z{1200 + i}': {'state': 'partial', **atlas_page.versions()} for i in range(2, 5)}
        picks = [self.pick({}, partial, skip=1, pages=10, share=atlas_page.parse_share(s)) for s in ('0/2', '1/4', '3/4')]
        everything = [page for pick in picks for page in pick]
        self.assertEqual(sorted(everything), [f'ec2/x101/z{1200 + i}' for i in range(1, 10)])
        for bad in ('2/2', '-1/2', '1'):
            with self.assertRaises(ValueError):
                atlas_page.parse_share(bad)

    def test_a_page_that_never_builds_stops_blocking_the_rest(self):
        stuck = {'state': 'partial', 'stuck': atlas_page.BREADTH_STUCK, **atlas_page.versions()}
        self.assertNotIn('ec2/x101/z1202', self.pick({}, {'ec2/x101/z1202': stuck}, skip=0))
        self.assertIn('ec2/x101/z1202', self.pick({}, {'ec2/x101/z1202': {**stuck, 'terrain': 'older'}}, skip=0))

    def run_page(self, build, tiles=400, before=None, minutes=60):
        plan = {'tiles': [{'id': f'{i}_0'} for i in range(tiles)]}
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        args = mock.Mock(page='ec2/x101/z1203', repo='r', work=work, budget_minutes=minutes, record=work / 'r.json')
        path = f"{atlas_page.page_root(atlas_page.parse_page(args.page))}/{atlas_page.BREADTH}"
        with mock.patch.object(atlas_page, 'reader', return_value=self.dataset({path: before} if before else {})), \
                mock.patch.object(atlas_page, 'prepare_page', return_value=(plan, None)), \
                mock.patch('contribution_build.build', build), mock.patch.object(atlas_page, 'publish'):
            code = atlas_page.breadth_page(args, log=lambda *a, **k: None)
        return code, json.loads(args.record.read_text())

    def test_one_lost_commit_leaves_a_partial_page_not_a_dead_job(self):
        calls = []

        def build(page, tiles, work, **kwargs):
            calls.append(tiles)
            if len(calls) == 2:
                raise RuntimeError('hf_store push-files failed: 429')
            return {'built': len(tiles), 'skipped': 0, 'failed': 0}
        code, record = self.run_page(build)
        self.assertEqual((code, len(calls)), (0, 5))
        self.assertEqual((record['state'], record['built'], record['failed'], record['stuck']), ('partial', 320, 80, 0))

    def test_an_outage_is_not_held_against_the_page_but_its_own_failures_are(self):
        outage = lambda page, tiles, work, **k: {'built': 0, 'skipped': 0, 'failed': len(tiles), 'transient': len(tiles)}
        code, record = self.run_page(outage, before={'stuck': 1, **atlas_page.versions()})
        self.assertEqual((code, record['stuck']), (1, 1))
        broken = lambda page, tiles, work, **k: {'built': 0, 'skipped': 0, 'failed': len(tiles), 'transient': 0}
        code, record = self.run_page(broken, before={'stuck': 1, **atlas_page.versions()})
        self.assertEqual((code, record['stuck']), (1, 2))

    def test_a_spent_budget_still_records_the_page(self):
        code, record = self.run_page(lambda *a, **k: self.fail('no time to build'), minutes=1)
        self.assertEqual((code, record['state'], record['built']), (0, 'partial', 0))

    def test_planning_survives_two_bad_minutes(self):
        tries, waits = [], []

        def flaky():
            tries.append(1)
            if len(tries) < 3:
                raise OSError('source down')
            return 'plan'
        self.assertEqual(atlas_page.patiently(flaky, 'plan', sleep=waits.append, log=lambda *a, **k: None), 'plan')
        self.assertEqual(waits, [60, 180])

    def test_the_front_is_taken_over_only_after_real_silence(self):
        now = 1_800_000_000

        def hub(*commits):
            rows = [{'title': t, 'date': atlas_page.datetime.fromtimestamp(now - age, atlas_page.timezone.utc).isoformat()}
                    for age, t in commits]
            return mock.Mock(repos=['r'], get=lambda url: json.dumps(rows if url.endswith('p=0') else []).encode())
        runner, other = f'Generate {atlas_page.ATLAS_ROOT}/x1/z1201: 24 tile(s) 1_1', 'Archive tiles/atlas/v3/x'
        limit = atlas_page.FRONT_SILENCE
        self.assertEqual(atlas_page.front_silence(hub((60, other), (1500, runner)), now), 1500)
        self.assertEqual(atlas_page.front_silence(hub((60, other), (limit + 5, runner)), now), limit)
        self.assertEqual(atlas_page.front_silence(hub((60, other)), now), limit)

    def test_a_page_is_built_in_chunks_and_recorded(self):
        plan = {'tiles': [{'id': f'{i}_0'} for i in range(atlas_page.BREADTH_CHUNK + 5)]}
        calls, published = [], []
        work = tempfile.mkdtemp()
        args = mock.Mock(page='ec2/x101/z1203', repo='r', work=work, budget_minutes=60, record=Path(work) / 'r.json')

        def build(page, tiles, work, **kwargs):
            calls.append(len(tiles))
            return {'built': len(tiles) - 1, 'skipped': 1, 'failed': 0}
        with mock.patch.object(atlas_page, 'reader', return_value=self.dataset({})), \
                mock.patch.object(atlas_page, 'prepare_page', return_value=(plan, None)), \
                mock.patch('contribution_build.build', build), \
                mock.patch.object(atlas_page, 'publish', lambda staging, *a, **k: published.extend(
                    p.name for p in Path(staging).iterdir())):
            atlas_page.breadth_page(args, log=lambda *a, **k: None)
        record = json.loads(args.record.read_text())
        self.assertEqual(calls, [atlas_page.BREADTH_CHUNK, 5])
        self.assertEqual((record['state'], record['built'], record['skipped']), ('complete', len(plan['tiles']) - 2, 2))
        self.assertEqual(atlas_page.stale_parts(record), [])
        self.assertEqual(published, [atlas_page.BREADTH])

    def test_breadth_does_not_build_a_page_the_adapter_failed(self):
        page = 'ec2/x101/z1203'
        ledger = {'pages': {}}
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        args = mock.Mock(page=page, repo='r', work=work, budget_minutes=60, record=work / 'r.json')
        plan = {'tiles': [{'id': f'{i}_0'} for i in range(3 * atlas_page.BREADTH_CHUNK)]}

        def build(*a, **k):   # the adapter fails the page while its first chunk is built
            ledger['pages'][page] = {'state': 'failed'}
            return {'built': atlas_page.BREADTH_CHUNK, 'skipped': 0, 'failed': 0}
        build = mock.Mock(side_effect=build)
        with mock.patch.object(atlas_page, 'reader', return_value=self.dataset({atlas_page.LEDGER: ledger})), \
                mock.patch.object(atlas_page, 'prepare_page', return_value=(plan, None)) as prepare, \
                mock.patch('contribution_build.build', build), mock.patch.object(atlas_page, 'publish') as publish:
            self.assertEqual(atlas_page.breadth_page(args, log=lambda *a, **k: None), 0)
            self.assertEqual((build.call_count, json.loads(args.record.read_text())['state']), (1, 'partial'))
            for called in (prepare, build, publish):
                called.reset_mock()
            args.record.unlink()
            self.assertEqual(atlas_page.breadth_page(args, log=lambda *a, **k: None), 0)   # failed since it was picked
            for called in (prepare, build, publish):
                called.assert_not_called()
            self.assertFalse(args.record.exists())


class StopTests(unittest.TestCase):
    def test_a_terminated_run_takes_its_supervisor_session_with_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'scripts').mkdir()
            (root / 'scripts/regional_supervisor.py').write_text(
                f"import os, time\nopen({str(root / 'pid')!r}, 'w').write(str(os.getpid()))\ntime.sleep(600)\n")
            code = (f"import sys, pathlib, unittest.mock as m; sys.path.insert(0, {str(atlas_page.ROOT / 'scripts')!r})\n"
                    f"import atlas_page as a; a.ROOT = pathlib.Path({tmp!r})\n"
                    f"args = m.Mock(workers=1, cache_cap='1', footprint_cap='1', min_free='1', tile_cap='1', batch_tiles=1,"
                    f" hf_python=None)\na.run_generator({tmp!r}, {tmp!r}, args, 9e9)\n")
            process = subprocess.Popen([sys.executable, '-c', code])
            self.addCleanup(process.kill)
            for _ in range(300):
                if (root / 'pid').exists() and (root / 'pid').read_text():
                    break
                time.sleep(.1)
            process.terminate()
            self.assertEqual(process.wait(timeout=30), 143)
            with self.assertRaises(ProcessLookupError):
                os.kill(int((root / 'pid').read_text()), 0)


class RunCapsTests(unittest.TestCase):
    def test_default_caps_fit_the_worker_budget_for_any_worker_count(self):
        import regional_generate
        defaults = regional_generate.build_parser().parse_args(['--control', 'c', '--frame', 'f', '--scratch', 's'])
        self.assertEqual(atlas_page.WORKER_BATCH_HF, defaults.batch_cap + defaults.hf_cap)
        self.assertEqual(atlas_page.CONTROL_ALLOWANCE, regional_generate.CONTROL_ALLOWANCE)
        for workers in range(1, 7):
            args = atlas_page.build_parser().parse_args(['run', '--workers', str(workers)])
            footprint = regional_generate.parse_size(atlas_page.footprint_for(args))
            worker = mock.Mock(args=mock.Mock(
                cache_cap=regional_generate.parse_size(args.cache_cap), workers=workers,
                tile_cap=regional_generate.parse_size(args.tile_cap), batch_cap=defaults.batch_cap,
                hf_cap=defaults.hf_cap, footprint_cap=footprint))
            regional_generate.Worker.budget(worker)   # raises SystemExit if the caps do not fit

    def test_detail_lane_tile_cap_is_what_the_footprint_covers(self):
        # DETAIL_EXTRA passes --tile-cap 2GiB after the run's 1GiB; the footprint must cover the 2GiB tile.
        import regional_generate
        defaults = regional_generate.build_parser().parse_args(['--control', 'c', '--frame', 'f', '--scratch', 's'])
        for workers in range(1, 7):
            args = atlas_page.build_parser().parse_args(['run', '--workers', str(workers)])
            footprint = regional_generate.parse_size(atlas_page.footprint_for(args, atlas_page.DETAIL_EXTRA))
            self.assertEqual(atlas_page.effective_tile_cap(args, atlas_page.DETAIL_EXTRA), '2GiB')
            worker = mock.Mock(args=mock.Mock(
                cache_cap=regional_generate.parse_size(args.cache_cap), workers=workers,
                tile_cap=regional_generate.parse_size('2GiB'), batch_cap=defaults.batch_cap,
                hf_cap=defaults.hf_cap, footprint_cap=footprint))
            regional_generate.Worker.budget(worker)   # raises SystemExit if the caps do not fit
            self.assertEqual(atlas_page.effective_tile_cap(args, atlas_page.DETAIL_FLAGS), '1GiB')


class CompletionEvidenceTests(unittest.TestCase):
    def test_only_tiles_published_under_the_page_count_as_done(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db = sqlite3.connect(Path(tmp) / 'jobs.sqlite')
            db.execute('CREATE TABLE jobs (tile TEXT, stage INTEGER, state TEXT, evidence TEXT)')
            root = 'tiles/atlas/ec2/x-1133/z-605'
            db.executemany('INSERT INTO jobs VALUES (?,?,?,?)', [
                ('1_1', 0, 'complete', root + '/1_1/receipts/sources.json'),
                ('1_1', 1, 'complete', root + '/1_1/receipts/geometry.json'),
                ('2_2', 1, 'complete', 'lake/v1/index.json'),
                ('3_3', 1, 'failed', '/tmp/x'),
                ('4_4', 2, 'complete', 'anything')])
            db.commit()
            db.close()
            self.assertEqual(atlas_page.foreign_evidence(tmp, root), 1)
            self.assertEqual(atlas_page.foreign_evidence(Path(tmp) / 'missing', root), 0)

    def test_stages_behind_a_failed_stage_are_blocked_not_open(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db = sqlite3.connect(Path(tmp) / 'jobs.sqlite')
            db.execute('CREATE TABLE jobs (tile TEXT, stage INTEGER, state TEXT, evidence TEXT)')
            db.executemany('INSERT INTO jobs VALUES (?,?,?,NULL)', [
                ('1_1', 0, 'complete'), ('1_1', 1, 'complete'),
                ('4_12', 0, 'failed'), ('4_12', 1, 'pending'),
                ('5_5', 0, 'complete'), ('5_5', 1, 'pending'),
                ('6_6', 2, 'pending')])
            db.commit()
            db.close()
            self.assertEqual(atlas_page.open_stages(tmp),
                             {'complete': 3, 'failed': 1, 'blocked': 1, 'pending': 1})
            self.assertEqual(atlas_page.open_stages(Path(tmp) / 'missing'), {})


class RunLoopTests(unittest.TestCase):
    def test_a_paused_page_is_resumed_while_it_moves_and_stops_when_it_does_not(self):
        from types import SimpleNamespace
        rounds = [{'pending': 5}, {'pending': 3}, {'pending': 3}, {'pending': 1}]
        args = SimpleNamespace(budget_minutes=600, min_page_minutes=10, max_pages=50, seeds=atlas_page.SEEDS,
                               repo='test/repo', work=tempfile.mkdtemp(), hf_python=None)
        plan = {'tiles': [{'id': '1_1'}], 'frame': {'vertical_offset_m': 0}}
        with mock.patch.object(atlas_page, 'reader', return_value=None), \
                mock.patch.object(atlas_page, 'read_json', return_value=None), \
                mock.patch.object(atlas_page, 'prepare_page', return_value=(plan, None)), \
                mock.patch.object(atlas_page, 'run_generator', return_value=0) as generator, \
                mock.patch.object(atlas_page, 'open_stages', side_effect=rounds), \
                mock.patch.object(atlas_page, 'foreign_evidence', return_value=0), \
                mock.patch.object(atlas_page, 'save_ledger'), \
                mock.patch.object(atlas_page, 'restore_journal') as restore, \
                mock.patch.object(atlas_page, 'save_journal') as save:
            atlas_page.run(args, log=lambda *_, **__: None)
        self.assertEqual(generator.call_count, 3)   # moved, moved, then unchanged: stop
        self.assertEqual(restore.call_count, 3)     # every round looks for a journal; only a new machine finds one
        self.assertEqual(save.call_count, 1)        # handed over once, when the run leaves the page paused

    def run_beside_another_writer(self, during, rounds, max_pages):
        """atlas_page.run against one published ledger; during(pages, address) writes to it while a page is built."""
        from types import SimpleNamespace
        seeds = atlas_page.load_seeds(atlas_page.SEEDS)
        published = {'pages': {}}
        built = []
        work = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, work, True)
        args = SimpleNamespace(budget_minutes=600, min_page_minutes=10, max_pages=max_pages, seeds=atlas_page.SEEDS,
                               repo='test/repo', work=work, hf_python=None)
        plan = {'tiles': [{'id': '1_1'}], 'frame': {'vertical_offset_m': 0}, **atlas_page.versions()}

        def prepare(address, *a, **k):
            built.append(address)
            return plan, None

        def generate(*a, **k):
            during(published['pages'], built)
            return 0

        def publish(folder, dest, **k):
            published.clear()
            published.update(json.loads((Path(folder) / 'ledger.json').read_text()))
        reads = lambda ds, path: json.loads(json.dumps(published)) if path == atlas_page.LEDGER else None
        with mock.patch.object(atlas_page, 'reader', return_value=None), \
                mock.patch.object(atlas_page, 'read_json', side_effect=reads), \
                mock.patch.object(atlas_page, 'prepare_page', side_effect=prepare), \
                mock.patch.object(atlas_page, 'run_generator', side_effect=generate), \
                mock.patch.object(atlas_page, 'open_stages', side_effect=rounds), \
                mock.patch.object(atlas_page, 'foreign_evidence', return_value=0), \
                mock.patch.object(atlas_page, 'publish', side_effect=publish), \
                mock.patch.object(atlas_page, 'restore_journal'), mock.patch.object(atlas_page, 'save_journal'):
            atlas_page.run(args, log=lambda *_, **__: None)
        return published['pages'], built, atlas_page.next_pages({'pages': {}}, seeds, 4)

    def test_a_running_generator_skips_pages_failed_since_it_started_and_keeps_others_entries(self):
        def adapter(pages, built):
            order = atlas_page.next_pages({'pages': {}}, atlas_page.load_seeds(atlas_page.SEEDS), 4)
            pages[order[1].id] = {'state': 'failed', 'reason': 'ValueError: bad source'}
            pages[order[3].id] = {'state': 'sea'}
        pages, built, order = self.run_beside_another_writer(adapter, [{'complete': 2}, {'complete': 2}], 2)
        self.assertEqual(built, [order[0], order[2]])
        self.assertEqual(pages[order[1].id], {'state': 'failed', 'reason': 'ValueError: bad source'})
        self.assertEqual(pages[order[3].id], {'state': 'sea'})
        self.assertEqual([pages[a.id]['state'] for a in built], ['complete', 'complete'])

    def test_a_page_failed_while_it_is_built_stays_failed(self):
        def adapter(pages, built):
            if len(built) == 1:
                pages[built[0].id] = {'state': 'failed', 'reason': 'ValueError: bad source'}
        pages, built, order = self.run_beside_another_writer(adapter, [{'pending': 3}, {'complete': 2}], 2)
        self.assertEqual(pages[order[0].id], {'state': 'failed', 'reason': 'ValueError: bad source'})
        self.assertEqual(built, order[:2])


class JournalHandoverTests(unittest.TestCase):
    """A paused page's journal goes to the dataset and the next run's machine resumes from it."""

    PLAN = {'tiles': [{'id': f'{i}_{i}', 'priority': float(i)} for i in range(4)], 'frame': {'crs': 'x'}}

    def setUp(self):
        import tile_jobs
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        from types import SimpleNamespace
        self.address = SimpleNamespace(id='ec2/x-1367/z-787', x=-1367, z=-787)
        self.remote = {}  # dataset path -> local file
        old = self.root / 'old-machine'
        old.mkdir()
        journal = tile_jobs.Journal(old / 'jobs.sqlite', self.PLAN)
        root = atlas_page.page_root(self.address)
        journal.db.execute("UPDATE jobs SET state='complete',evidence=? WHERE tile='0_0' AND stage IN (0,1)",
                           (root + '/0_0/receipts/geometry.json',))
        journal.db.execute("UPDATE jobs SET state='running',token='t',owner='base-1',expires=9e9 "
                           "WHERE tile='1_1' AND stage=0")
        journal.db.execute("UPDATE jobs SET state='failed',evidence='/tmp/gone.json' WHERE tile='2_2' AND stage=0")
        journal.close()
        self.old = old

    def tearDown(self):
        self.tmp.cleanup()

    def dataset(self):
        remote = self.remote

        class Dataset:
            def info(self, paths):
                return {path: object() for path in paths if path in remote}

            def download(self, path, target, *, expected=None):
                Path(target).write_bytes(Path(remote[path]).read_bytes())
                return expected
        return Dataset()

    def hand_over(self, plan=None):
        published = {}

        def publish(src, dest, **_):
            for path in Path(src).iterdir():
                kept = self.root / 'hub' / path.name
                kept.parent.mkdir(exist_ok=True)
                kept.write_bytes(path.read_bytes())
                published[f'{dest}/{path.name}'] = kept
        events = []
        with mock.patch.object(atlas_page, 'publish', side_effect=publish):
            saved = atlas_page.save_journal(self.address, self.old, repo='test/repo', scratch=self.root / 'scratch',
                                            python=sys.executable, log=lambda line, **_: events.append(line))
        self.remote.update(published)
        new = self.root / 'new-machine'
        new.mkdir(exist_ok=True)
        states = atlas_page.restore_journal(self.address, new, plan or self.PLAN, dataset=self.dataset(),
                                            log=lambda line, **_: events.append(line))
        return saved, new, states, events

    def test_the_next_machine_resumes_with_finished_tiles_kept_and_leases_returned(self):
        import tile_jobs
        import sqlite3
        saved, new, states, events = self.hand_over()
        self.assertTrue(saved)
        self.assertEqual(list(self.remote), [f'{atlas_page.page_root(self.address)}/{atlas_page.JOURNAL}'])
        self.assertEqual(states, {'complete': 2, 'pending': 6})
        with sqlite3.connect(new / 'jobs.sqlite') as db:
            rows = {(t, s): (state, owner, evidence) for t, s, state, owner, evidence in
                    db.execute('SELECT tile, stage, state, owner, evidence FROM jobs')}
        self.assertEqual(rows[('1_1', 0)], ('pending', None, None))   # the old machine's lease is gone
        self.assertEqual(rows[('2_2', 0)], ('pending', None, None))   # its local failure receipt is gone: retry
        self.assertEqual(rows[('0_0', 1)][0], 'complete')
        tile_jobs.Journal(new / 'jobs.sqlite', self.PLAN).close()  # workers open it as their own
        self.assertFalse((new / 'jobs.sqlite.restore').exists())
        self.assertIn('atlas_journal_restored', events[-1])
        with sqlite3.connect(self.old / 'jobs.sqlite') as db:   # the paused machine's own copy is untouched
            self.assertEqual(db.execute("SELECT state FROM jobs WHERE tile='1_1' AND stage=0").fetchone()[0],
                             'running')

    def test_a_journal_from_another_plan_is_discarded(self):
        other = {**self.PLAN, 'tiles': self.PLAN['tiles'][:3]}
        _, new, states, events = self.hand_over(plan=other)
        self.assertIsNone(states)
        self.assertFalse((new / 'jobs.sqlite').exists())
        self.assertFalse((new / 'jobs.sqlite.restore').exists())
        self.assertIn('atlas_journal_restore_failed', events[-1])

    def test_nothing_to_restore_and_a_local_journal_wins(self):
        empty = self.root / 'fresh'
        empty.mkdir()
        self.assertIsNone(atlas_page.restore_journal(self.address, empty, self.PLAN, dataset=self.dataset(),
                                                     log=lambda *_, **__: None))
        self.assertFalse((empty / 'jobs.sqlite').exists())
        self.assertIsNone(atlas_page.restore_journal(self.address, self.old, self.PLAN, dataset=None,
                                                     log=lambda *_, **__: None))

    def test_a_failed_upload_does_not_stop_the_run(self):
        events = []
        with mock.patch.object(atlas_page, 'publish', side_effect=RuntimeError('hub said no')):
            saved = atlas_page.save_journal(self.address, self.old, repo='test/repo', scratch=self.root / 'scratch',
                                            python=sys.executable, log=lambda line, **_: events.append(line))
        self.assertFalse(saved)
        self.assertIn('atlas_journal_save_failed', events[-1])
        self.assertFalse((self.root / 'scratch' / 'journal-publish').exists())


class OvertureTagTests(unittest.TestCase):
    def test_overture_tags_keep_osm_source_tags_and_map_classes(self):
        water = overture_ways.tags_for('base/type=water', {'source_tags': {'natural': 'water', 'water': 'lake'},
                                                           'class': 'lake'})
        self.assertEqual(water, {'natural': 'water', 'water': 'lake'})
        self.assertEqual(overture_ways.tags_for('base/type=water', {'class': 'river'}), {'waterway': 'river'})
        self.assertEqual(overture_ways.tags_for('base/type=land_use', {'class': 'park'}), {'leisure': 'park'})
        self.assertEqual(overture_ways.tags_for('base/type=land', {'class': 'land', 'subtype': 'land'}),
                         {'earthcraft:land': 'land'})
        self.assertEqual(overture_ways.tags_for('base/type=land', {'class': 'islet', 'subtype': 'land',
                                                                   'source_tags': {'place': 'islet'}}),
                         {'earthcraft:land': 'islet'})
        self.assertEqual(overture_ways.tags_for('base/type=land', {'class': 'forest', 'subtype': 'forest'}),
                         {'natural': 'wood'})
        road = overture_ways.tags_for('transportation/type=segment', {
            'subtype': 'road', 'class': 'primary', 'road_flags': [{'values': ['is_bridge'], 'between': None}]})
        self.assertEqual(road, {'highway': 'primary', 'bridge': 'yes'})
        self.assertIsNone(overture_ways.tags_for('transportation/type=segment', {'subtype': 'water', 'class': 'x'}))
        building = overture_ways.tags_for('buildings/type=building', {
            'class': None, 'height': 31.5, 'min_height': None, 'num_floors': 8, 'facade_material': 'brick',
            'is_underground': False})
        self.assertEqual(building, {'building': 'yes', 'height': '31.5', 'building:levels': '8',
                                    'building:material': 'brick'})
        self.assertIsNone(overture_ways.tags_for('buildings/type=building', {'is_underground': True}))

    def test_overture_roof_and_facade_attributes_are_off_by_default(self):
        row = {'class': 'house', 'height': 9.0, 'min_height': None, 'num_floors': None,
               'facade_material': None, 'is_underground': False, 'roof_color': '#AABBCC',
               'roof_material': 'tiles', 'roof_shape': 'gabled', 'roof_height': 2.5, 'facade_color': '#112233'}
        with mock.patch.dict(overture_ways.os.environ, {}, clear=False):
            overture_ways.os.environ.pop(overture_ways.ATTRIBUTE_ENV, None)
            self.assertEqual(overture_ways.tags_for('buildings/type=building', row),
                             {'building': 'house', 'height': '9'})
            self.assertEqual(overture_ways.columns_for('building'), overture_ways.COLUMNS['building'])
            self.assertEqual(overture_ways.columns_for('building_part'), overture_ways.COLUMNS['building_part'])

    def test_overture_roof_and_facade_attributes_map_to_osm_tags_when_switched_on(self):
        row = {'class': 'house', 'height': 9.0, 'min_height': None, 'num_floors': None,
               'facade_material': None, 'is_underground': False, 'roof_color': '#AABBCC',
               'roof_material': 'tiles', 'roof_shape': 'gabled', 'roof_height': 2.5, 'facade_color': '112233'}
        with mock.patch.dict(overture_ways.os.environ, {overture_ways.ATTRIBUTE_ENV: '1'}):
            self.assertEqual(overture_ways.tags_for('buildings/type=building', row), {
                'building': 'house', 'height': '9', 'roof:colour': '#aabbcc', 'building:colour': '#112233',
                'roof:material': 'tiles', 'roof:shape': 'gabled', 'roof:height': '2.5'})
            unknown = {**row, 'roof_color': 'blue', 'roof_shape': 'unknown', 'roof_height': 0,
                       'roof_material': None, 'facade_color': None}
            self.assertEqual(overture_ways.tags_for('buildings/type=building', unknown),
                             {'building': 'house', 'height': '9'})
            self.assertIn('roof_shape', overture_ways.columns_for('building'))
            self.assertEqual(overture_ways.columns_for('building_part'), overture_ways.COLUMNS['building_part'])

    def test_overture_parts_split_multi_geometries(self):
        from shapely.geometry import MultiPolygon, Polygon
        shape = MultiPolygon([Polygon([(0, 0), (1, 0), (1, 1)]), Polygon([(2, 2), (3, 2), (3, 3)])])
        parts = list(overture_ways.parts(shape))
        self.assertEqual([p[0] for p in parts], ['#0', '#1'])
        self.assertTrue(all(p[2] for p in parts))

    def test_overture_holes_keep_lake_islands(self):
        from shapely.geometry import Polygon
        lake = Polygon([(0, 0), (10, 0), (10, 10), (0, 10)], [[(4, 4), (6, 4), (6, 6), (4, 6)]])
        rings = list(overture_ways.holes(lake))
        self.assertEqual([r[0] for r in rings], ['~hole0'])
        self.assertEqual(len(rings[0][1]), 5)


if __name__ == '__main__':
    unittest.main()


class DetailLaneTests(unittest.TestCase):
    """The full-quality lane takes current finished pages only, and redoes them when the plan changes."""
    CURRENT = {'state': 'complete', 'terrain': atlas_page.TERRAIN_VERSION, 'cover': atlas_cover.VERSION, 'canopy': atlas_canopy.VERSION, 'colour': atlas_colour.VERSION}

    def test_due_without_a_record(self):
        self.assertTrue(atlas_page.detail_due(self.CURRENT, None, 'p1'))

    def test_not_due_when_recorded_for_this_plan(self):
        record = {'version': atlas_page.DETAIL_VERSION, 'plan_sha256': 'p1', 'state': 'complete'}
        self.assertFalse(atlas_page.detail_due(self.CURRENT, record, 'p1'))
        self.assertTrue(atlas_page.detail_due(self.CURRENT, record, 'p2'))
        self.assertTrue(atlas_page.detail_due(self.CURRENT, {**record, 'version': 'detail-v0'}, 'p1'))

    def test_an_interrupted_detail_run_is_still_due(self):
        record = {'version': atlas_page.DETAIL_VERSION, 'plan_sha256': 'p1', 'state': 'active'}
        self.assertTrue(atlas_page.detail_due(self.CURRENT, record, 'p1'))
        self.assertFalse(atlas_page.detail_due(self.CURRENT, {**record, 'state': 'no-lidar'}, 'p1'))

    def test_a_base_rebuild_keeps_full_quality(self):
        # Reselected for a new layer, a page with full-quality tiles is rebuilt at full quality, never LQ over them.
        from types import SimpleNamespace
        args = SimpleNamespace(budget_minutes=600, min_page_minutes=10, max_pages=1, seeds=atlas_page.SEEDS,
                               repo='test/repo', work=tempfile.mkdtemp(), hf_python=None)
        plan = {'tiles': [{'id': '1_1'}], 'frame': {'vertical_offset_m': 0}, 'terrain': atlas_page.TERRAIN_VERSION}
        page = atlas_page.next_pages({'pages': {}}, atlas_page.load_seeds(atlas_page.SEEDS), 1)[0]
        complete, resumed = {'state': 'complete', 'water': 'sea-level-v2'}, {'state': 'active', 'tiles': 1}
        for old, record, lane in ((complete, {'state': 'active'}, 'base'), (resumed, {'state': 'active'}, 'base'),
                                  (complete, {'state': 'no-lidar'}, 'lq'), (complete, None, 'lq')):
            ledger = {'pages': {page.id: dict(old)}}
            reads = lambda ds, path: ledger if path == atlas_page.LEDGER else record
            with mock.patch.object(atlas_page, 'reader', return_value=None), \
                    mock.patch.object(atlas_page, 'read_json', side_effect=reads), \
                    mock.patch.object(atlas_page, 'prepare_page', return_value=(plan, None)), \
                    mock.patch.object(atlas_page, 'run_generator', return_value=0) as generator, \
                    mock.patch.object(atlas_page, 'open_stages', return_value={'complete': 2}), \
                    mock.patch.object(atlas_page, 'detail_stages', return_value={'complete': 1}), \
                    mock.patch.object(atlas_page, 'foreign_evidence', return_value=0), \
                    mock.patch.object(atlas_page, 'save_ledger'), \
                    mock.patch.object(atlas_page, 'restore_journal'), \
                    mock.patch.object(atlas_page, 'survey_hook') as surveys, \
                    mock.patch.object(atlas_page, 'publish_detail') as detail:
                atlas_page.run(args, log=lambda *_, **__: None)
            self.assertEqual(generator.call_args.kwargs.get('lane', 'lq'), lane)
            self.assertEqual(surveys.called, lane == 'base')
            if lane == 'base':
                self.assertEqual(generator.call_args.kwargs['extra'], atlas_page.DETAIL_EXTRA)
                self.assertEqual(detail.call_args.args[1]['state'], 'complete')
            else:
                detail.assert_not_called()

    def test_waits_for_the_base_rebuild(self):
        self.assertFalse(atlas_page.detail_due({**self.CURRENT, 'cover': None}, None, 'p1'))
        self.assertFalse(atlas_page.detail_due({'state': 'active'}, None, 'p1'))

    def test_pages_newest_first_with_their_record(self):
        ledger = {'pages': {'ec2/x-1133/z-605': {**self.CURRENT, 'updated_utc': '2026-12-18T01:00:00Z'},
                            'ec2/x-887/z-619': {**self.CURRENT, 'updated_utc': '2026-12-18T02:00:00Z'},
                            'ec2/x-885/z-620': {'state': 'active', 'updated_utc': '2026-12-18T03:00:00Z'}}}
        with mock.patch.object(atlas_page, 'read_json', side_effect=lambda ds, path: {'path': path}):
            pages = list(atlas_page.detail_pages(ledger, object()))
        self.assertEqual([a.id for a, _, _ in pages], ['ec2/x-887/z-619', 'ec2/x-1133/z-605'])
        self.assertEqual(pages[0][2], {'path': 'tiles/atlas/v3/ec2/x-887/z-619/detail.json'})

    def test_detail_stages_counts_appearance(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = sqlite3.connect(Path(tmp) / 'jobs.sqlite')
            db.execute('CREATE TABLE jobs (tile TEXT, stage INT, state TEXT)')
            db.executemany('INSERT INTO jobs VALUES (?,?,?)', [('a', 1, 'complete'), ('a', 2, 'complete'),
                                                               ('b', 2, 'pending'), ('c', 2, 'complete')])
            db.commit()
            db.close()
            self.assertEqual(atlas_page.detail_stages(tmp), {'complete': 2, 'pending': 1})

    def test_breadth_record_creates_its_folder(self):
        # A breadth run whose records folder does not exist yet must still keep its record.
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'runs' / 'records' / 'record.json'
            atlas_page.write_record(target, {'page': 'ec2/x-107/z252', 'built': 256})
            self.assertEqual(json.loads(target.read_text()), {'built': 256, 'page': 'ec2/x-107/z252'})
