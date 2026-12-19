"""The shared atlas terrain reader: default Terrarium path unchanged, plan field omitted when default (#158)."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import atlas_page  # noqa: E402
import atlas_terrain  # noqa: E402
import aws_terrain  # noqa: E402
import global_projection as atlas  # noqa: E402
import regional_generate as rg  # noqa: E402

SF = (-122.4194, 37.7749)


def height(px, py):
    """A synthetic surface in metres with whole-metre values, exact under Terrarium encoding."""
    return (px % 997) - (py % 389) + 50


def fake_fetch(directory):
    def fetch(cache, zoom, x, y):
        px = np.arange(256)[None, :] + x * 256
        py = np.arange(256)[:, None] + y * 256
        e = (height(px, py) + 32768).astype(np.int64)
        rgb = np.stack([e // 256, e % 256, np.zeros_like(e)], -1).astype(np.uint8)
        path = Path(directory) / f'{zoom}-{x}-{y}.png'
        Image.fromarray(rgb).save(path)
        return path, {'url': f'{zoom}/{x}/{y}'}
    return fetch


class AtlasTerrainTests(unittest.TestCase):
    def test_default_is_terrarium_and_unknown_sources_fail(self):
        self.assertEqual(atlas_terrain.DEFAULT, 'terrarium')
        self.assertEqual(atlas_terrain.source_of({}), 'terrarium')
        self.assertEqual(atlas_terrain.source_of(None), 'terrarium')
        self.assertEqual(atlas_terrain.source_of({'terrain_source': 'terrarium'}), 'terrarium')
        self.assertEqual(atlas_terrain.source_of({'terrain_source': 'glo30'}), 'glo30')
        for name in ('copernicus', 'Terrarium', ''):
            with self.assertRaises(ValueError):
                atlas_terrain.source_of({'terrain_source': name})

    def test_glo30_is_a_switch_that_no_planned_page_names(self):
        self.assertIn('glo30', atlas_terrain.SOURCES)
        self.assertEqual(atlas_terrain.DEFAULT, 'terrarium')
        self.assertEqual(atlas_page.atlas_terrain.DEFAULT, 'terrarium')
        plan = {'schema': 1, 'terrain': atlas_page.TERRAIN_VERSION}
        self.assertEqual(atlas_terrain.with_source(plan, 'glo30'), {**plan, 'terrain_source': 'glo30'})
        self.assertEqual(atlas_terrain.with_source({**plan, 'terrain_source': 'glo30'}, 'terrarium'), plan)

    def test_glo30_sample_and_prepare_go_to_atlas_glo30(self):
        import atlas_glo30
        lon, lat = np.array([-46.6]), np.array([-23.5])
        with mock.patch.object(atlas_glo30, 'sample', return_value=np.array([710.0])) as sample:
            self.assertEqual(atlas_terrain.sample(lon, lat, 15, None, source='glo30').tolist(), [710.0])
        sample.assert_called_once()
        with mock.patch.object(atlas_glo30, 'prepare', return_value=Path('x')) as prepare:
            atlas_terrain.prepare(-46.6, -23.5, 512, 'dest', cache=None, chart_meta={'size': 512},
                                  fallback_zooms=(14, 13, 12), source='glo30')
        self.assertEqual(prepare.call_args.args, (-46.6, -23.5, 512, 'dest'))
        self.assertEqual(prepare.call_args.kwargs, {'chart_meta': {'size': 512}, 'fallback_zooms': (14, 13, 12)})

    def test_make_source_with_glo30_and_water_asks_glo30_for_fallback_zooms(self):
        import atlas_glo30
        calls = []

        class Stop(Exception):
            pass

        def prepare(*args, **kwargs):
            calls.append(kwargs)
            raise Stop
        tile = {'id': '0_0', 'size': 512, 'west': 0.0, 'north': 512.0}
        frame = {'crs': 'EPSG:32610'}
        for kwargs, fallback in (({'water': 'sea-level-v2'}, (14, 13, 12)), ({}, ())):
            with tempfile.TemporaryDirectory() as d, mock.patch.object(atlas_glo30, 'prepare', prepare):
                with self.assertRaises(Stop):
                    rg.make_source(tile, frame, Path(d), [], Path(d) / 'cache', terrain_source='glo30', **kwargs)
            self.assertEqual(tuple(calls.pop().get('fallback_zooms', ())), fallback)

    def test_default_source_is_left_out_of_the_plan(self):
        plan = {'schema': 1, 'terrain': atlas_page.TERRAIN_VERSION}
        self.assertEqual(atlas_terrain.with_source(plan, 'terrarium'), plan)
        self.assertEqual(atlas_terrain.with_source({**plan, 'terrain_source': 'terrarium'}, 'terrarium'), plan)

    def test_planned_page_has_no_terrain_source_and_the_same_label(self):
        fake = lambda a, f, c, cache: {t['id']: (0.0, 120.0) for t in c}
        with mock.patch.object(atlas_page, 'sample_tiles', fake):
            plan, skip = atlas_page.plan_page(atlas.address_for(*SF), Path(tempfile.gettempdir()), seed=SF)
        self.assertIsNone(skip)
        self.assertNotIn('terrain_source', plan)
        self.assertEqual(plan['atlas']['terrain_sample']['source'], 'Mapzen Terrain Tiles on AWS (Terrarium)')
        self.assertEqual(plan['terrain'], atlas_page.TERRAIN_VERSION)   # no TERRAIN_VERSION bump in this change

    def test_sample_tiles_default_path_reads_the_same_terrarium_pixels(self):
        address = atlas.address_for(*SF)
        frame = {'crs': atlas.page_manifest(address)['projection']['wkt']}
        envelope = atlas.page_manifest(address)['generation']['envelope']
        candidates = [{'id': f'{tx}_0', 'tx': tx, 'west': envelope['west'] + tx * 512, 'north': envelope['north']}
                      for tx in range(3)]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(aws_terrain, 'fetch_tile', fake_fetch(d)):
            result = atlas_page.sample_tiles(address, frame, candidates, d)
            again = atlas_page.sample_tiles(address, frame, candidates, d, source='terrarium')
        self.assertEqual(result, again)
        # Expected from the pixel each sample falls in, independent of the reader's tile loop.
        from pyproj import Transformer
        inverse = Transformer.from_crs(frame['crs'], 4326, always_xy=True)
        offsets = (np.arange(atlas_page.SAMPLES_PER_TILE) + 0.5) * (atlas_page.TILE_M / atlas_page.SAMPLES_PER_TILE)
        for tile in candidates:
            gx, gy = np.meshgrid(tile['west'] + offsets, tile['north'] - offsets)
            lon, lat = inverse.transform(gx.ravel(), gy.ravel())
            px, py = aws_terrain.tile_pixels(np.asarray(lon), np.asarray(lat), atlas_page.TERRAIN_ZOOM)
            values = height(px, py).astype(float)
            self.assertEqual(result[tile['id']], (float(values.min()), float(values.max())))
        with self.assertRaises(ValueError):
            atlas_page.sample_tiles(address, frame, candidates, '.', source='copernicus')

    def test_make_source_default_calls_terrarium_prepare_unchanged(self):
        calls = []

        class Stop(Exception):
            pass

        def prepare(*args, **kwargs):
            calls.append((args, kwargs))
            raise Stop
        tile = {'id': '0_0', 'size': 512, 'west': 0.0, 'north': 512.0}
        frame = {'crs': 'EPSG:32610'}
        for kwargs, fallback in (({}, ()), ({'water': 'sea-level-v2'}, (14, 13, 12)),
                                 ({'water': 'sea-level-v2', 'terrain_source': 'terrarium'}, (14, 13, 12))):
            with tempfile.TemporaryDirectory() as d, mock.patch.object(aws_terrain, 'prepare', prepare):
                with self.assertRaises(Stop):
                    rg.make_source(tile, frame, Path(d), [], Path(d) / 'cache', **kwargs)
            args, passed = calls.pop()
            self.assertEqual(args[2:], (512, Path(d) / 'sources'))
            self.assertEqual(set(passed), {'cache', 'chart_meta', 'fallback_zooms'})
            self.assertEqual(passed['cache'], Path(d) / 'cache')
            self.assertEqual(tuple(passed['fallback_zooms']), fallback)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(aws_terrain, 'prepare', prepare):
            with self.assertRaises(ValueError):
                rg.make_source(tile, frame, Path(d), [], Path(d) / 'cache', terrain_source='copernicus')
        self.assertEqual(calls, [])


if __name__ == '__main__':
    unittest.main()
